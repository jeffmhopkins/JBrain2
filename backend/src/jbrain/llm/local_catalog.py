"""Curated catalog of self-hostable local models.

The single source of truth for the OPT-IN local-hosting feature: it names the
models we support running on-box (through the `local-llm` compose profile's
llama-swap + llama.cpp Vulkan gateway), maps each to a `local:<model>` router
spec, and records the provisioning facts the setup script needs to download the
right GGUF weights. Tuned for an AMD Strix Halo class box (large unified memory,
~256 GB/s bandwidth) where MoE / small-dense models with a small active-param
set are the only ones that run at interactive speed.

Two consumers read this:
  - the app (jbrain.llm.providers) surfaces enabled models as settings choices;
  - scripts/local-llm-setup.sh reads `python -m jbrain.llm.local_catalog <ids>`
    for the JSON download manifest.

These are the only models there are (the cloud providers were removed, owner 2026-12-19).
A model is reachable only after an operator enables local hosting and selects it.
"""

import dataclasses
import json
import sys
import time
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Final

from jbrain.llm import engine as engines
from jbrain.llm import slot_roles
from jbrain.llm.types import Sampling

# The router spec for a local model is always "local:<served_model>": the local
# provider client posts <served_model> as the OpenAI `model`, and llama-swap
# routes/loads on that name. Keep served names matching the llama-swap config the
# setup script generates.
LOCAL_PROVIDER = "local"

# Providers this repo once routed and has since removed (owner, 2026-12-19: every model runs
# on the box). A spec naming one is DROPPED wherever it is read — the env pins in
# `/opt/jbrain2/.env`, the stored per-task picks, a chat's own model pick — never fatal: a
# raise in `build_router` is a box that comes back from Ops -> Update dead, and its owner has
# no terminal (CLAUDE.md #10).
RETIRED_PROVIDERS: frozenset[str] = frozenset({"anthropic", "xai"})


def retired_spec(spec: str) -> bool:
    """Whether a "provider:model" spec names a RETIRED_PROVIDERS provider."""
    return spec.partition(":")[0] in RETIRED_PROVIDERS


# Qwen3.8's chat template accepts a `reasoning_effort` level (low / medium / xhigh) ON TOP OF
# the `enable_thinking` toggle its predecessors had, and applies `xhigh` when given none. Our
# four settings levels map onto its three: "none" is the toggle (thinking off, so it never
# appears here) and the rest step up. Shared by the Qwen3.8 twins so they can't drift apart.
QWEN38_EFFORT_LEVELS: dict[str, str] = {"low": "low", "medium": "medium", "high": "xhigh"}
# The level that template applies when a call sends none (see above).
QWEN38_TEMPLATE_DEFAULT_EFFORT = "xhigh"

# Qwen4's template takes `reasoning_effort` in xhigh / high / low / off and applies `high` when a
# call sends none (model card, 2026-12-04). "none" is the hybrid toggle (`off`), so it never
# appears here; our medium is its default. Only two thinking levels are offered (owner,
# 2026-12-21): measured per level, xhigh averaged 77.9 against high's 75.3 for 27% more tokens,
# and tied high on reasoning Q&A, the work our high-bucket arbiters do (Bottlecap, Qwen4-35B-A3B,
# 7 benchmarks). Our "high" has no key, so a stored or per-call "high" sends the toggle alone and
# runs at the template's high, the same as medium.
QWEN4_EFFORT_LEVELS: dict[str, str] = {"low": "low", "medium": "high"}
QWEN4_TEMPLATE_DEFAULT_EFFORT = "high"

# Qwen3.8-27B is NOT a plain dense transformer: its config declares `full_attention_interval:
# 4`, so of 64 layers only 16 are full attention and the other 48 are Gated DeltaNet (linear
# attention), which carries a constant state rather than a growing KV cache. Only that quarter
# of the layers grows with context.
#
# DERIVED, not estimated. Per token, per attention layer, KV is
# `2 (K and V) x n_kv_heads x head_dim x bytes_per_element`; for this model that is
# 2 x 4 x 256 x 2 (f16) = 4 KiB, and x16 attention layers = 64 KiB/token -> 8.0 GiB per 128k.
#
# Now q8_0, and this number is MEASURED rather than derived — the two disagree, and the
# measurement wins because it is the one the box has to survive.
#
# The derivation (MODEL_PROMPTING.md) gives the cache alone: 2 (K+V) x 4 kv-heads x 256
# head-dim x 1.0625 bytes x 16 attention layers = 34 KiB/token = 4.25 GiB per 128k at q8_0,
# against 8.0 at the f16 default we used to inherit. That much halves.
#
# But a sweep of this model at four served windows (2026-08-21, 8k/32k/64k/128k, one model
# resident, device delta read per load) fits a slope of 9.53 GiB per 128k at f16 — 1.53 above
# the 8.0 the cache accounts for. So something ELSE grows with the window by that much, and it
# will not halve with the cache. The MTP draft context is the likely home: `MTP_OVERHEAD_GB`
# is booked flat at 1.0 while its own comment says it "scales with context and with n-max".
# That has not been isolated, so the residual rides here instead of hiding: under-reserving is
# the direction that takes the host down, and a term that is measured but unattributed is
# still better budgeted than dropped.
#
#   4.25 (q8_0 cache, derived) + 1.53 (window-scaling residual, measured) = 5.78
#
# MOVES WITH THE SERVING FLAG. The `-ctk`/`-ctv q8_0` on all three Qwen3.8 27B entries and
# this number are one decision in two places; changing either alone mis-budgets every load.
_QWEN38_KV_GB_PER_128K = 5.78

# Everything a load pins that is neither weights nor KV, for this model family:
#   ~0.14 GiB  Gated DeltaNet recurrent state across the 48 linear-attention layers (f32,
#              constant — it does not grow with context)
#   ~0.40 GiB  compute + output buffers at the served `-ub`
#   ~0.96 GiB  the MTP draft context, on speculative entries only (see MTP_OVERHEAD_GB)
# The first two apply to every entry and were simply missing: weights + KV alone predicted
# 16.4 GiB for the MTP entry against ~19.5 GiB measured on-box, and this is half of that gap.
RUNTIME_OVERHEAD_GB = 0.55

# `--spec-type draft-mtp` builds a SECOND llama_context against the same model — no duplicated
# weights. For `qwen35` that context takes the plain-KV branch with a filter selecting only the
# single nextn block, so it allocates ONE attention layer's KV (~128 MiB at f16/32k) and zero
# recurrent state, plus its own compute/output buffers and sampler chains. The hybrid shape
# makes MTP cheaper here, not dearer.
#
# ~1 GiB at our configuration (32k context, --spec-draft-n-max 3). It scales with context and
# with n-max, so a much larger window or draft depth needs this revisited rather than reused.
MTP_OVERHEAD_GB = 1.0

# llama.cpp's in-RAM prompt cache (`--cache-ram` / `-cram`), which defaults to 8192 MiB and
# is therefore paid by EVERY resident model whether or not we ever write the flag.
#
# It is HOST memory, not GTT, and that distinction is why it was missed: the note beside the
# flag on `EXTRA_ARG_FLAGS` reasons that it "does not touch the GTT budget" — true, and
# irrelevant to `jbrain.llm.residency`, which is a HOST-RAM budget. So up to 8 GiB per
# resident model has been invisible to the evictor all along; on a box holding three models
# that is 24 GiB the plan could not see, on the machine whose failure mode is running out of
# exactly this.
#
# It belongs in the RESIDENT figure and NOT in the load reservation, for the same reason as
# context checkpoints and the vision peak: it is a cache LIMIT that fills lazily as prompts
# are served, not an allocation the load makes. A model that has just loaded has not paid it
# yet; a model that has been answering for an hour has.
#
# Budgeted at the default rather than the served value: an operator override rides
# `extra_server_args`, which the cost model does not parse. Under-counting an override is the
# same class of gap as the checkpoint count, and is why that flag is bounded (0..32 GiB) in
# the settings API rather than left open.
# ZERO because the gateway now serves `-cram 0` (llama_swap_config): the in-RAM prompt cache
# is switched off, so no resident model pays for it. It was 8.0 — llama.cpp's own default,
# which we inherited without writing the flag, and which cost 8 GiB of the same unified pool
# the weights come from, per resident model.
#
# MOVES WITH THE SERVING FLAG. This number and the `-cram` on the command line are one decision
# in two places: budgeting 8 GiB while serving 0 over-reserves 16 GiB across a co-resident pair
# and evicts models that fit; budgeting 0 while serving the default under-reserves on the path
# this box has hard-locked on.
CACHE_RAM_GB = 0.0

_KV_REFERENCE_TOKENS = 131072

# Per-slot context checkpoints the gateway serves (`--ctx-checkpoints`). Lives HERE, not in
# llama_swap_config, because two things need the same number: the command that sets it and the
# footprint that must budget for it. It was only in the command, so the memory model did not
# know checkpoints existed at all.
#
# 16, up from 2, MEASURED on the box against a real 33k-token conversation. On a HYBRID model
# `seq_pos_min` is the tail position (llama-memory-hybrid.cpp), so `pos_min >= pos_min_thold`
# always holds and llama.cpp must find a checkpoint at or before the divergence point or
# reprocess the WHOLE prompt from token 0. At 2 — with `--checkpoint-min-step` left at its
# 8192 default — both checkpoints sat bunched at the end of the conversation, none covered the
# divergence, and every turn paid a full re-prefill: 33,648 prompt tokens, 232 s, on repeat.
# With 16 + a 1024 step the same conversation processes only its delta: 814 tokens in 8.4 s,
# 1,084 in 15.9 s, and `erasing old context checkpoint` went from 12 occurrences to 0.
#
# Still half of llama.cpp's own default of 32.
CTX_CHECKPOINTS = 16

# The count for a model whose per-checkpoint cost has NOT been measured (`checkpoint_gb == 0.0`).
#
# The raise only pays where checkpoints are actually CREATED — a hybrid, or an SWA model served
# without `--swa-full` (llama.cpp zeroes `n_swa` when that flag is set, so gpt-oss creates none at
# all). Both Nemotron hybrids qualify and are unmeasured, and `nemotron-3.5-lightning-30b` runs TWO
# slots, so a flat raise would put 32 checkpoints of unknown size on the box against a budget of 0.
#
# So the raise is gated on the measurement rather than applied flat: `ctx_checkpoints()` hands the
# higher count only to models whose cost is known. That makes the setting self-limiting — the
# count cannot outrun the budget accounting for it — and it is the same principle as the
# deliberate zero on `checkpoint_gb`: a measurement earns the memory, a guess does not.
CTX_CHECKPOINTS_UNMEASURED = 2

# Qwen3.8-Flash-Next's per-token cache, MEASURED (FLASH_NEXT_ENGINE_PLAN §3a, F2 2026-10-01):
# cold loads at five layouts fit GTT ≈ 60.2 GiB + 7.0 GiB per 262,144 cells, and the slot count
# costs ~nothing (2 x 64k read the same as 1 x 131k). 7.0 per 262k is 3.5 per 128k — ~1.75x the
# §3 derivation from the GGUF headers (attention KV 1.594 + QSA indexer 0.398 = 1.99/128k), the
# same "derivations run light" the Qwen3.8 27B showed. Served as one `--kv-unified` pool, so
# `_kv_gb` charges this once against the pool's cells, never per slot.
#
# MOVES WITH THE SERVING FLAG: `-ctk`/`-ctv q8_0` on the entry and this number are one decision.
_FLASH_NEXT_KV_GB_PER_128K = 3.5

# Everything a Flash-Next load pins beyond weights, KV and the vision buffer: nothing. The fit's
# fixed term (60.2 GiB) already holds compute buffers, recurrent state and the projector, and
# the slot count moved GTT by noise, so the derived 1.5 GiB compute + 0.11 per slot would book
# memory no reading showed.
_FLASH_NEXT_RUNTIME_OVERHEAD_GB = 0.0

# What of the GGUF on disk the GPU never holds, MEASURED rather than taken from the header. The
# engram (PLE) table — the IQ4_NL `per_layer_token_embd` tensor, 26.82 GiB — is served
# memory-mapped and pinned to CPU (`--lazy-mode on`, `-ot per_layer_token_embd=CPU`; it
# exceeds Vulkan's 4 GiB binding limit anyway), its working set a few GB of reclaimable page
# cache. The F2 fit (§3a) shows ~1.6 GiB more stays off the GPU than the engram alone: its
# fixed term is 60.2 GiB INCLUDING the projector and vision workspace, against 61.3 GiB of
# on-disk weights less the engram. Booking the measured share keeps the device column on the
# fit instead of 1.6 GiB above it, without dropping the vision term the other entries carry:
#
#   88.1 on disk - 28.4 = 59.7 weights + 0.47 vision = 60.2 fixed (the fit's)
#   + 14.0 KV for the 512k pool (3.5 x 4)             = 74.2 device (the fit's 74.2)
#   + 9.7 host-only checkpoints (8 per slot x 11 x 0.11)  = 83.9 footprint (eviction and meter)
#
# A load is admitted on the device figure alone — see `_lazy_checkpoints` — so with the 6 GiB
# floor it needs ~80 GiB free.
_FLASH_NEXT_FILE_BACKED_GB = 28.4


def ctx_checkpoints(checkpoint_gb: float | None, served: int | None = 0) -> int:
    """Per-slot context checkpoints to serve a model with (`--ctx-checkpoints`).

    Takes the model's measured per-checkpoint cost rather than the model, because the gateway
    config renders from manifest dicts while the cost model holds `LocalModel`s. 0/None means
    unmeasured — see `CTX_CHECKPOINTS_UNMEASURED`.

    `served` is a catalog-pinned count (`LocalModel.served_ctx_checkpoints`) that wins over the
    rule. It exists for an entry whose cost is DERIVED and booked in the budget but whose count
    a plan fixed deliberately — Flash-Next serves 8 per slot (FLASH_NEXT_ENGINE_PLAN §3), where
    the measured-cost rule would hand it 16 on the strength of a number nobody has measured.
    The command and the footprint both read it through here, so they cannot disagree."""
    if served:
        return served
    return CTX_CHECKPOINTS if (checkpoint_gb or 0) > 0 else CTX_CHECKPOINTS_UNMEASURED


# Minimum token spacing between checkpoints (`--checkpoint-min-step`). llama.cpp defaults to
# 8192, which we never set — and the count above is worthless without it: 16 checkpoints forced
# 8192 apart still cannot cover a conversation densely enough to catch a divergence near the
# end. The two are one setting and are raised together. llama.cpp rejects anything below 64.
CHECKPOINT_MIN_STEP = 1024

# The CLIP/mtmd vision encoder's attention buffer — the real cost behind llama.cpp #27146, and
# NOT what this code previously claimed it was.
#
# What it actually is: with flash attention off in the CLIP graph, `clip_graph::build_attn`
# materializes the full attention matrix as F32 `[n_patches, n_patches, n_head]`. So it grows
# with the SQUARE of the image token count, and has nothing to do with the projector file's
# size. A fixed-resolution projector (Gemma) costs a few hundred MiB; only a dynamic-resolution
# one at a high token ceiling reaches double-digit GB.
#
# Two corrections to what this module used to assert, both of which matter:
#   - On the standard engine it is NOT a load-time cost. Load warms up at a capped 46x46 = 2116
#     tokens; the large allocation lands on the first FULL-RESOLUTION image encode, which can be
#     much later. The Flash engine's pin warms at the ceiling, so there it is taken at load.
#   - It is NOT transient. `ggml_gallocr_reserve_n_impl` only ever grows the buffer — there is
#     no shrink path — and it is freed at model unload. A smaller subsequent image releases
#     nothing. So it is a RESIDENT high-water mark, and belongs in footprint_gb too.
#
# The old flat 33.0 came from back-solving one freeze against a bug report that is (a) a
# different GPU (gfx1150 / 32 GB, not this box), and (b) a `total-vm` figure — virtual address
# space, with `anon-rss: 4 kB` — not resident memory. It was not a measurement of anything.
_CLIP_ATTN_HEADS = 16
_CLIP_MERGE = 2
# The image-token ceiling for the Qwen3-VL projector family, which Flash-Next and Qwen4 use.
# The standard engine's llama.cpp defaults it to 4096 (`set_limit_image_tokens(8, 4096)`).
# From the Flash engine's 882b189 pin, #33377 drops that default to the 2116-token warmup, so
# the flash renderer passes `--image-max-tokens` with this value to keep small text legible.
# Either way this is the worst case we are exposed to. A lower ceiling would cut it (1024 ->
# ~1 GiB) at some cost to grounding accuracy on small text.
VISION_MAX_IMAGE_TOKENS = 4096
# What the standard engine's llama.cpp warms the projector at during LOAD
# (`set_warmup_n_tokens(46 * 46)`). The gap between this and the ceiling above is why the
# balloon shows up long after a load reported success. From 882b189 the warmup reserves the
# ceiling itself, so on the Flash engine the full buffer is taken at load.
_VISION_WARMUP_IMAGE_TOKENS = 46 * 46


# Bytes per patch of CLIP attention workspace WITH flash attention on, anchored to a measured
# figure: 248.10 MiB at the 2116-token warmup (8464 patches). Flash attention never
# materializes the [n_patches, n_patches] matrix — it tiles — so the cost is linear in patches
# rather than quadratic, which is the whole difference.
_CLIP_FA_BYTES_PER_PATCH = 248.10 * 1024**2 / (2116 * _CLIP_MERGE**2)


def vision_attn_buffer_gb(
    max_image_tokens: int = VISION_MAX_IMAGE_TOKENS, *, flash_attention: bool = True
) -> float:
    """Resident GB the CLIP attention workspace reaches at `max_image_tokens`.

    MEASURED ON THIS BOX, no longer assumed. Loading `qwen3.8-27b-q4` beside a resident
    gpt-oss moved GTT 67.71 -> 93.73 GiB (+26.02, against 25.60 predicted for flash attention
    ON and 29.62 for OFF), and a subsequent full-resolution 2.1 MB image encode moved it only
    93.73 -> 93.84 (+0.11 GiB). With flash attention off that image would have allocated up to
    16 GiB. It is on — `-fa 1` reaches the CLIP graph — so the default is the linear branch.
    The previous default was the quadratic one, which over-reserved by ~145x.

    `flash_attention=False` keeps the quadratic worst case for a build or backend where it
    does not apply: `n_patches**2 * n_head * 4` bytes (F32, softmax in-place so 1x not 2x).
    Anything that drops `-fa` from the served flags has to revisit this."""
    n_patches = max_image_tokens * _CLIP_MERGE**2
    if flash_attention:
        return round(n_patches * _CLIP_FA_BYTES_PER_PATCH / 1024**3, 2)
    return round(n_patches**2 * _CLIP_ATTN_HEADS * 4 / 1024**3, 2)


def _flag_value(args: Sequence[str], flag: str) -> str | None:
    """The token after the last `flag` in `args`, or None when the flag is absent."""
    value: str | None = None
    for i, token in enumerate(args[:-1]):
        if token == flag:
            value = args[i + 1]
    return value


@dataclass(frozen=True)
class LocalModel:
    """One self-hostable model and how to provision it."""

    id: str  # stable settings-choice id (also the UI provider id)
    label: str  # human label for the settings screen
    served_model: str  # name the local gateway serves it under
    tiers: tuple[str, ...]  # capability tiers it can credibly serve
    supports_vision: bool
    supports_tools: bool
    # In the recommended default-enabled set the install prompt offers first.
    recommended: bool
    # Provisioning hints for scripts/local-llm-setup.sh.
    hf_repo: str
    gguf_include: str  # huggingface-cli --include glob for the weights
    mmproj_include: str | None  # vision projector glob, or None for text-only
    quant: str
    size_gb: float
    note: str = ""
    # The HF commit the files are pulled at (`hf download --revision`), or "" for the repo's
    # head. Set on a release young enough to be re-uploaded under the same names (Qwen4, whose
    # GGUFs were expected to change as llama.cpp fixes landed), so every box pulls the files
    # that were qualified. The sync's fast path only checks that files exist, so a changed
    # pin reaches a box that already holds the model through uninstall + install.
    hf_revision: str = ""
    # Emits a `reasoning_content` channel and honors a reasoning setting (gpt-oss
    # harmony effort / GLM thinking / a Qwen hybrid think toggle). Drives the settings
    # effort control and lets the router send a level to this model; default False
    # (plain Instruct variants and Llama here are non-thinking).
    supports_reasoning: bool = False
    # llama-server `--reasoning-format` for a model that emits its thinking inline as
    # `<think>…</think>` (DeepSeek-R1 / Qwen3-Thinking / a Qwen hybrid with thinking on):
    # "deepseek" makes llama.cpp parse those tags OUT of `content` into a separate
    # `reasoning_content` channel, which OpenAI-compatible clients (grok build) read as
    # the reasoning trace. Empty = leave llama.cpp's default (`auto`) — correct for
    # harmony/GLM reasoners, whose template `auto` handles.
    reasoning_format: str = ""
    # A Qwen-style HYBRID reasoner: thinking is a chat-template toggle
    # (`enable_thinking`), not a `reasoning_effort` level. The adapter maps the routed
    # level onto that toggle instead of sending `reasoning_effort` (which the Qwen
    # template ignores): "none" → `enable_thinking=false` (a real "reasoning off"),
    # any other level → thinking on. False for harmony/grok/GLM (they take the effort
    # verbatim) and for always-on `<think>` checkpoints (which have no off switch). Note a
    # harmony reasoner (gpt-oss) still has no genuine "none" — see `no_reasoning_off`.
    hybrid_thinking: bool = False
    # For a hybrid whose chat template ALSO understands a `reasoning_effort` level (Qwen3.8
    # onward): the map from OUR routed level to the level its template accepts. The toggle
    # alone is not enough for these — with thinking on and no level, the template applies the
    # card's own default, which for Qwen3.8 is `xhigh`, and a trivial prompt then burns
    # thousands of reasoning tokens (measured on-box: the same prompt took 37.9s / 439 output
    # tokens with no level against 13.8s / 161 with thinking off, and the long run's answer
    # was the SHORTER of the two). Empty (the default) preserves the toggle-only behavior
    # that is still correct for the Qwen3.5/3.6-era hybrids, whose templates ignore the field.
    # Keys are our levels; "none" never appears — it turns thinking off via the toggle.
    thinking_effort_map: dict[str, str] = field(default_factory=dict)
    # The template level a hybrid runs at when a call carries NO effort: the adapter then sends
    # neither the toggle nor a level (`openai_compat.apply_local_reasoning`, a None effort is a
    # no-op), so the chat template's own default applies — thinking on, at this level. Reported
    # so the settings screen can say what "unset" really runs at; "" = unknown / not a hybrid.
    template_default_effort: str = ""
    # This reasoner has NO real "reasoning off" — its lowest honored level is `low`, and a
    # routed "none" must be sent as `low` rather than "none". gpt-oss is the case: llama.cpp
    # turns `reasoning_effort:"none"` into `enable_thinking=false` + an ERASED effort, but the
    # harmony template ignores `enable_thinking` and defaults the erased effort to `medium` —
    # so "none" silently runs at MEDIUM (confirmed live 2026-08-26: the "none" turn reused the
    # medium cache and still emitted reasoning). Mapping it to `low` gives the owner the actual
    # minimum instead of a no-op. False for a model with a genuine off switch (a Qwen hybrid's
    # `enable_thinking`, GLM's own template), which keeps its true "none".
    no_reasoning_off: bool = False
    # The chat template renders a prior assistant step's `reasoning_content` back into the
    # prompt and honors a `preserve_thinking` kwarg. When set, the adapter replays the
    # reasoning of every step this model thought, earlier turns' included, and sends
    # `preserve_thinking=true` so the template renders all of them — which keeps the agent's
    # decisions consistent across a tool loop, the re-rendered steps byte-equal to what was
    # generated, and each follow-up an exact extension of the last prompt (KV reuse; the
    # bounded-thinking `false` mode re-rendered the previous turn differently and cost a
    # full re-prefill of the chat, 2026-10-07). Set only where the
    # served template is KNOWN to read both: Flash-Next (llama-server logs "chat template
    # supports preserving reasoning"). Unset elsewhere, a template that ignores the field
    # would gain nothing and one that renders it differently would break the prefix.
    preserves_reasoning: bool = False
    # Extra `llama-server` flags appended verbatim to the gateway command
    # (jbrain.llm.llama_swap_config). Carries the MTP self-speculative-decoding flags
    # (`--spec-type draft-mtp …`) for the MTP variant; empty for every model whose
    # serving is fully described by the fields above.
    extra_server_args: tuple[str, ...] = ()
    # `--image-min-tokens`: the FLOOR an image is encoded to, and the knob that decides
    # whether small text in a photo survives to the model. A FIELD rather than a raw flag in
    # extra_server_args, for the same reason context_window is: the operator can override it
    # per model (Settings → LLM), and an override has to REPLACE the default rather than be
    # appended after it — two of the same flag on one command line is unreadable as a record
    # of what is actually served. None on a text-only entry, where llama.cpp never reads it.
    #
    # Measured on a bottle label with fine print, three reads per floor: at 1024 (llama.cpp's
    # own default is lower still) one read in three was usable and the rest invented company
    # names; at 2048 all three read the core label; at 4096 all three read the core label AND
    # promotional small print the lower floors could not resolve at all.
    #
    # The shipped default is 2048 — the point where the core label became RELIABLE rather than
    # lucky. 4096 read strictly more on that image, but it is 4x llama.cpp's own floor and the
    # evidence is one photo, so the extra prefill is left as an opt-in per model rather than
    # spent on every image turn. Costs prefill and KV, never weights, so no floor can change
    # whether a model fits.
    image_min_tokens: int | None = None
    # Its engine decodes an `input_video` part (llama.cpp with ffmpeg in its image and a video
    # path in the projector). Gates the native video path (NATIVE_VIDEO_PLAN); every other
    # model reads a video as sampled stills.
    supports_video: bool = False
    # Its engine decodes no container: an `input_video` part carries the clip's frames as
    # pictures, which the engine pairs into the model's video tokens (Gufo with our
    # 0008-video-frames patch). The adapter rewrites the part; the charge is a clip's.
    video_as_frames: bool = False
    # A model still given `watch_video` while its engine takes no clip: the span reaches it
    # as the clip's own pictures (agent/videowatchtools.py), each charged as an image, so
    # twice a clip's charge. Opt-in, for an engine whose slot caps hold a watch's worth of
    # pictures: a 32k default window does not. On a `supports_video` entry it is what the
    # model falls back to once its engine has refused a clip (`refuse_video`).
    watches_stills: bool = False
    # The context window the gateway serves this model with (llama-server's `-c`)
    # ABSENT an operator override. The single source of truth: scripts/local-llm-setup.sh
    # stamps this into the llama-swap config, and the router reports it to the PWA's
    # context-usage meter. Kept conservative on this memory-bound box — the operator
    # raises it per-model up to `native_context_window` when the KV cache fits.
    context_window: int = 32768
    # The model's native (architectural) maximum context — the CEILING the operator
    # may raise the served window to from the settings drawer. 0 means "no headroom
    # above context_window" (the served default is already the max we expose). The
    # served default stays small for memory; this opens the door to the full window
    # the weights support, with the drawer's KV-cache estimate as the guardrail.
    native_context_window: int = 0
    # A HYBRID/RECURRENT attention stack (qwen35's Gated DeltaNet, Nemotron's Mamba-2) rather
    # than plain attention. Not derivable from `checkpoint_gb`, which is a memory figure we only
    # have for some of them — this is an architecture fact and drives SERVING decisions:
    # `--cache-reuse` is dropped for these (its partial-range `seq_rm` returns false for
    # recurrent memory and reaches GGML_ABORT, i.e. the server dies), and prefix reuse here is
    # mediated entirely by context checkpoints.
    recurrent: bool = False
    # KV-slot save/restore opt-in for entries the blanket rules would exclude. The default
    # rule (llama_swap_config + kv_prefix) admits plain attention models only; a HYBRID
    # (recurrent) model was excluded because a restore leaves the slot with no context
    # checkpoints — but llama.cpp's hybrid memory serializes BOTH halves of the state
    # (llama_memory_hybrid::state_write covers mem_attn and mem_recr), so a byte-stable
    # prefix (the load warm) restores soundly: the recurrent state lands exactly at the
    # prefix end, and the first divergence merely reprocesses from zero (today's cost,
    # fail-soft). MTP self-drafting is likewise safe: the draft derives from the target's
    # hidden states and is always verified — a restore costs brief draft acceptance, never
    # correctness. Set per entry once reasoned through; verified live per model.
    kv_slot_restorable: bool = False
    # Disk save/restore admitted only while the engine's llama-server carries the
    # checkpoint-sidecar patch (deploy/patches/0001). Without it a restore clears the slot's
    # context checkpoints and a hybrid re-prefills from zero even on a perfect match
    # (upstream Discussion #27950), so the file buys nothing. `kv_prefix` proves the patch at
    # runtime: a save that writes no `.ckpt` sidecar marks the build unpatched and the model
    # leaves the disk layer until the api restarts (FLASH_NEXT_ENGINE_PLAN §4b).
    kv_restore_needs_patch: bool = False
    # GiB per context checkpoint, per slot. Non-zero only for a HYBRID (recurrent) model,
    # where a checkpoint is a full copy of the recurrent state and is device-resident —
    # ~150 MiB for Qwen3.8 (llama.cpp #20145, #23371). Zero on an attention model, whose
    # checkpoints are cheap KV bookkeeping rather than a state copy.
    #
    # This term was missing entirely, which mattered once `--ctx-checkpoints` became an
    # operator-settable flag: the residency evictor would co-load a second model against RAM
    # already spoken for. Deliberately NOT set for the Nemotron Mamba-2 hybrids — their SSM
    # state has a different shape and nobody has measured it here, and a guessed number in a
    # budget that governs host stability is worse than a documented zero.
    #
    # That zero got 8x more expensive when CTX_CHECKPOINTS went 2 -> 16, so measuring it is now
    # worth doing: load a Nemotron, hold a multi-turn conversation, and read the `size = N MiB`
    # off its `create_check` lines via GET /api/debug/llm/upstream-logs. That is exactly how the
    # 0.28 above was obtained (275-284 MiB observed, against a catalog 0.15 taken from upstream
    # #27211's figure for a different quant).
    checkpoint_gb: float = 0.0
    # Measured override for the flat RUNTIME_OVERHEAD_GB, for a model whose resident
    # non-weight cost the constant misrepresents. The tiny Qwen3.5 hybrids are why this
    # exists: their compute/state buffers dwarf their weights, so the flat 0.55 declared a
    # 0.9 GiB model at 1.57 while it held 3.83 on the box — and the ledger, the load
    # pre-flight and the runaway ceiling all inherited the lie. None = use the constant.
    runtime_overhead_gb: float | None = None
    # Rough KV-cache size (GB) at the model's full 131072-token window — an ESTIMATE
    # (not a measurement) the settings drawer's memory bar uses to size the context
    # portion of each model's segment, scaled linearly by the configured window.
    # gpt-oss is low (alternating sliding-window attention); dense models are higher.
    kv_gb_per_128k: float = 0.0
    # Serve this model with `--swa-full` — full history on its sliding-window layers.
    #
    # Only meaningful for an interleaved-SWA model (gpt-oss). It is the PRECONDITION for
    # KV-slot restore doing anything: measured on the box 2026-08-17, a restore into a
    # windowed cache returns 200 with every token accounted for and llama-server then
    # re-prefills anyway (69,373 ms), while the same restore with this flag skips the
    # prefill entirely (194 ms). The failure without it is silent — same token count, same
    # bytes, same latency on the restore call — so this is not a tuning knob.
    #
    # It roughly DOUBLES the model's KV, which `footprint_gb` accounts for: every layer now
    # keeps full history instead of a 128-token window. Leave False for a dense model, where
    # it buys nothing and costs nothing (llama.cpp warns and ignores it).
    kv_full_history: bool = False
    # Override the GGUF's embedded chat template with a vendored one (basename under the image's
    # CHAT_TEMPLATE_DIR — see deploy/chat-templates/ and llama_swap_config). Set ONLY when the
    # stock template hurts serving: gpt-oss's harmony template renders a live `Current date`
    # into the prompt HEAD, which broke daily prompt-cache reuse of the whole persona+tools
    # prefix; the vendored copy moves that date to the prompt TAIL. Empty = use the GGUF's own
    # template (the default for every other model). The vendored file is a byte-for-byte copy
    # of upstream's template with only that one line moved, so tool-call parsing is unchanged.
    chat_template_file: str = ""
    # The vendor's RECOMMENDED sampling for this model (docs/reference/MODEL_PROMPTING.md).
    # The router applies it to every call so the model runs at its card's values instead of
    # llama.cpp's engine defaults (temp 0.8 / top_p 0.95 / top_k 40 / min_p 0.1 — which match
    # no card and, for gpt-oss, actively prune tokens the model wants). Empty for a model
    # whose vendor publishes none. A per-task `.prompt` `sampling:` override merges on top.
    sampling: Sampling = field(default_factory=Sampling)
    # A hybrid reasoner whose card gives DIFFERENT sampling for thinking vs non-thinking mode
    # (the Qwen hybrids) sets this to the thinking-mode values; the router picks it when the
    # model is generating a thinking trace, else `sampling`. None when the card is unified
    # (Nemotron/GLM) or the model has no thinking mode — `sampling` then applies always.
    sampling_thinking: Sampling | None = None
    # Which on-box engine serves this model (jbrain.llm.engine): the standard `local-llm`
    # gateway, or the Flash-Next container. Each engine renders only its own models, so the
    # standard gateway never tries to load a model its llama.cpp build cannot serve.
    engine: str = "standard"
    # The `-np` served when the operator has saved no slot count. 1 for every standard entry;
    # Flash-Next uses its slots as floating prefix caches (FLASH_NEXT_ENGINE_PLAN §4a).
    default_slots: int = 1
    # GB of the weight files served memory-mapped from disk rather than loaded resident — the
    # Flash-Next engram (PLE) table, pinned to CPU and paged in on demand. Subtracted from the
    # measured on-disk size when budgeting, because the kernel reclaims those pages under
    # pressure instead of the box running out of memory.
    file_backed_gb: float = 0.0
    # A separately shipped engram (PLE) table served in place of the one in the quant's last
    # shard (`llama-server --ple`): Unsloth's `engram/` folder lets any quant take any table
    # precision. Set, `gguf_include` names only the shards before the engram, and the shard
    # count `resolve_weight` checks counts this file as the last one.
    ple_include: str | None = None
    # An earlier `hf_revision` whose shards differ from the pinned one only in the MTP layer:
    # the model sync patches those bytes into weights already on disk (deploy/mtpgraft),
    # because it never re-hashes a present file and so would otherwise serve the old head.
    mtp_graft_from: str = ""
    # A catalog-pinned `--ctx-checkpoints` count, 0 for the measured/unmeasured rule in
    # `ctx_checkpoints()`. Set only where a plan fixed the count against a derived cost.
    served_ctx_checkpoints: int = 0
    # One shared `--kv-unified` pool with a role pinned to each slot (FLASH_NEXT_ENGINE_PLAN
    # §4a), or None for the even per-slot split every standard entry serves. When set, it — not
    # the context window or slot count — is the served shape, and `default_slots` equals its
    # slot count.
    kv_pool: slot_roles.KvPool | None = None
    # What sets this build apart from a sibling with the same quant (the Q8 engram table), for
    # display beside the quant. `quant` itself names files on disk, so it can't carry this.
    variant: str = ""
    # Whether the engine takes `id_slot` and slot save/restore/erase. False on Gufo, which has
    # no slot pinning (any session serves any request, its own cache restores the prefix), so
    # every pinning and slot-work path is gated on this rather than on `kv_pool`.
    pins_slots: bool = True
    # A catalog id whose downloaded files this entry serves too (GUFO_ENGINE_PLAN §2): the Gufo
    # entry links q8e's shard 1 and reads q8e's Q8_0 engram, adding only its own files. Set,
    # `gguf_include` names only this entry's own shards, and installing it installs the base.
    weights_from: str = ""
    # GiB a `weights_from` entry downloads into its own folder (the rest is its base's): the
    # install's disk check and progress bar count this, not `size_gb`. 0.0 means `size_gb`.
    own_size_gb: float = 0.0
    # GiB of K/V per 128k pool tokens for each K/V cache type the engine can serve, keyed by
    # type, when the type is an owner setting (`set_kv_type_selection`); empty for an entry
    # whose cache type is fixed by its flags (`kv_gb_per_128k` alone).
    kv_gb_per_128k_by_type: dict[str, float] = field(default_factory=dict)
    # The K/V type served when the owner has saved none; one of `kv_gb_per_128k_by_type`.
    default_kv_type: str = ""
    # HOST GiB for an engine-side prompt cache the entry serves with (Gufo's
    # `--cache-ram-bytes`), booked like `CACHE_RAM_GB` but per entry. Rendered from this same
    # field, so the flag and the booking move together. 0 on a Gufo entry is `off`, never
    # Gufo's own `0` (an automatic budget of up to 32 GiB the box never booked).
    cache_ram_gb: float = 0.0
    # The RAM cache sizes (GiB) the owner may pick instead, 0 for off; empty for an entry whose
    # size is fixed. `cache_ram_gb` is the default among them (`served_cache_ram_gb`).
    cache_ram_choices: tuple[int, ...] = ()
    # DISK GiB for Gufo's restart-safe prompt cache (`--cache-disk-bytes`), which holds only the
    # prefixes the warm keeper primes: every other request is sent `cache_persist: false`
    # (`llm/gufo_cache.py`). 0 = no disk tier.
    cache_disk_gb: float = 0.0
    # The GGUF's own trained-context key, where the engine (Gufo) refuses a longer context
    # without YaRN. 0 = the engine needs no such flag.
    gguf_context_length: int = 0
    # A Gufo MTP head shipped as its own file (`--mtp-model`), downloaded with the entry and
    # resolved by this glob in its folder (or its `weights_from` base's, when it has none of
    # its own). Empty = the head is inside the weights, or there is none.
    mtp_include: str = ""
    # The file in this entry's own folder that Gufo reads the n-gram (engram) table from on
    # every token: its page cache is the working set, so every page-cache drop keeps it while
    # the entry serves. Empty when the table is read from elsewhere (the base's engram).
    engram_include: str = ""
    # An engram table this entry downloads into its own folder and serves through Gufo's
    # `--ngram-table` in place of the table inside its `weights_from` base's shards. Set (an
    # "overlay"), the entry downloads only this file; its `gguf_include`, `mtp_include` and
    # `mmproj_include` are the base's and resolve in the base's folder.
    ngram_table_include: str = ""

    @property
    def is_overlay(self) -> bool:
        """Downloads only an engram table and serves every other file from its base's folder
        (`ngram_table_include`)."""
        return bool(self.ngram_table_include and self.weights_from)

    @property
    def quant_label(self) -> str:
        """The quant as the screens show it: two builds of one model must not read the same."""
        return f"{self.quant} + {self.variant}" if self.variant else self.quant

    @property
    def spec(self) -> str:
        return f"{LOCAL_PROVIDER}:{self.served_model}"

    @property
    def is_speculative(self) -> bool:
        """Served with speculative decoding (`--spec-type <mode>` in its serving flags, or
        Gufo's `--speculative <mode>` other than `off`). Read off the flags rather than a
        separate boolean so the fact and its cause can't drift apart;
        `llama_swap_config._is_speculative` is the same test on the manifest dicts the config
        generator sees."""
        if self.engine == engines.GUFO:
            return _flag_value(self.extra_server_args, "--speculative") not in (None, "off")
        return "--spec-type" in self.extra_server_args

    @property
    def splits_thinking(self) -> bool:
        """Whether the engine hands this model's thinking back on its own channel, so what is
        left in `content` is text meant for the owner. llama.cpp does it for a `<think>`-tag
        model only when told to (`--reasoning-format deepseek`); Gufo parses Qwen's tags itself
        and takes no such flag, so its entries carry no `reasoning_format` and still split."""
        return self.reasoning_format == "deepseek" or self.engine == engines.GUFO

    @property
    def kv_types(self) -> tuple[str, ...]:
        """The K/V cache types the owner may pick for this entry; empty when fixed."""
        return tuple(self.kv_gb_per_128k_by_type)

    @property
    def default_window(self) -> int:
        """The "window" every footprint reader passes when nothing is saved: a pooled entry's
        pool size, else its context window. Kept apart because a pool may offer its context
        window as one of its sizes (Gufo's 1M), and pricing an unsaved pool at that would
        book the 2M default as 1M."""
        return self.kv_pool.n_ctx if self.kv_pool is not None else self.context_window

    def saved_window(self, windows: Mapping[str, int] | None) -> int:
        """The saved window (a pooled entry's pool size) when there is one, else
        `default_window`."""
        return (windows or {}).get(self.id, self.default_window)

    @property
    def is_mtp_speculative(self) -> bool:
        """Speculative via the model's own MTP head (`--spec-type draft-mtp`). Unlike an
        external draft model, the MTP draft derives from the TARGET model's hidden states
        — there is no separate draft KV a slot file would miss — and speculative decoding
        verifies every draft against the target, so a KV restore can cost draft
        acceptance for a few tokens but never correctness. This is what lets these
        entries into the kv_prefix disk store while other speculative shapes stay out."""
        args = list(self.extra_server_args)
        try:
            return args[args.index("--spec-type") + 1] == "draft-mtp"
        except (ValueError, IndexError):
            return False

    def effective_slots(self, requested: int) -> int:
        """The `-np` this model will ACTUALLY serve with, given a requested slot count.
        Everything that reasons about slots (the gateway command, the residency budget, the
        settings drawer) goes through here, so none of them can disagree with the engine.

        An explicit request for more than one slot is now HONORED on a speculative model, at
        the cost of speculation (`serves_speculative`). It used to be silently clamped to 1,
        which was the worst of both: the operator asked for a second slot, did not get it, and
        got no signal saying so. A second slot is the only thing that stops a background task
        that FOLLOWS the interactive model (`research.title`, and anything a future feature
        routes the same way) from landing in the one slot and evicting a 32k primed prefix,
        which costs a ~100 s cold prefill. The chat titler (`session.title`) is one such task,
        and runs in the small slot that a second slot keeps apart. Trading MTP's decode gain
        (~22 vs ~11-12 t/s measured) for that is a real choice, and it is the operator's to
        make."""
        if self.kv_pool is not None:
            return self.kv_pool.served_slots(requested)
        return max(1, requested)

    def served_slots(self, saved: Mapping[str, int]) -> int:
        """The `-np` this model serves given the operator's saved slot overrides (catalog id ->
        count): the saved count when there is one, else the catalog's `default_slots`. Every
        reader of a slots map goes through here so an unconfigured model is budgeted at the slots
        it is served with, and a pooled model at its pool's slots unless a trial count is saved.
        """
        return self.effective_slots(saved.get(self.id, self.default_slots))

    def serves_speculative(self, requested_slots: int) -> bool:
        """Whether speculation is actually served at `requested_slots`.

        llama.cpp's speculative paths run ONE sequence — MTP takes no second parallel slot and
        draft acceptance collapses as concurrent sequences rise (reported on this exact gfx1151
        SoC). So the two features are mutually exclusive, and asking for slots turns speculation
        OFF rather than being ignored."""
        return self.is_speculative and max(1, requested_slots) == 1

    @property
    def max_context_window(self) -> int:
        """The largest `-c` the operator may select for this model: its native
        window when recorded, else the served default (no headroom above it)."""
        return self.native_context_window or self.context_window


# Order is the order the settings screen and install prompt present them.
CATALOG: tuple[LocalModel, ...] = (
    LocalModel(
        id="qwen3.5-0.8b",
        label="Qwen3.5 0.8B · tiny",
        served_model="qwen3.5-0.8b",
        # Hybrid, and the card warns this tiny one is especially loop-prone — hence the high
        # presence_penalty (2.0 non-thinking, 1.5 thinking) as the mitigation.
        sampling=Sampling(temperature=1.0, top_p=1.0, top_k=20, min_p=0.0, presence_penalty=2.0),
        sampling_thinking=Sampling(
            temperature=1.0, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=1.5
        ),
        tiers=("low",),
        supports_vision=False,
        supports_tools=True,
        recommended=False,
        hf_repo="unsloth/Qwen3.5-0.8B-GGUF",
        gguf_include="*Q8_0*.gguf",
        mmproj_include=None,
        quant="Q8_0",
        # 8-bit of a 0.8B dense model — near-lossless at trivial cost. On this
        # memory-bandwidth-bound box the Q4 savings (~0.3 GB) buy nothing, so the
        # tiny model keeps its quality rather than shaving already-thin headroom.
        size_gb=0.9,
        # Measured 2026-08-23 on the box: 3.83 GiB resident after a real prefill at 32768,
        # against 1.57 declared — the flat overhead constant was 2.3 GiB light on a model
        # this small. 3.3 anchors the declaration at 4.33, +0.5 over the measurement.
        runtime_overhead_gb=3.3,
        note="Tiniest catalog model — a fast, cheap worker for side projects that "
        "don't need to be smart (classification, extraction, short one-shots). "
        "Newer generation than qwen3-30b: a hybrid reasoner whose thinking is a "
        "chat-template toggle. Its level is set per task in LLM Settings (pick "
        "'none' to run it as a snappy Instruct model, or a thinking level for the "
        "extra depth). Loads instantly and co-resides beside anything.",
        # A hybrid Qwen: emits <think> when thinking is on, so parse it onto the
        # reasoning channel (deepseek) and drive the on/off via the hybrid toggle.
        supports_reasoning=True,
        reasoning_format="deepseek",
        hybrid_thinking=True,
        # Native 256k; serves the conservative gateway default like the other low-tier
        # entries. Its KV cache is negligible at this size, so a big -c is cheap here.
        native_context_window=262144,
        kv_gb_per_128k=0.5,
    ),
    LocalModel(
        id="qwen3.5-4b",
        label="Qwen3.5 4B · small",
        served_model="qwen3.5-4b",
        # Hybrid: non-thinking temp 0.7 / top_p 0.8, thinking temp 1.0 / top_p 0.95; both keep
        # presence_penalty 1.5 (Qwen3.5's anti-loop default), top_k 20.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5),
        sampling_thinking=Sampling(
            temperature=1.0, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=1.5
        ),
        tiers=("low",),
        supports_vision=False,
        supports_tools=True,
        recommended=False,
        hf_repo="unsloth/Qwen3.5-4B-GGUF",
        gguf_include="*Q8_0*.gguf",
        mmproj_include=None,
        quant="Q8_0",
        # 8-bit of a 4B dense model (~4.3 GB) — the step up from 0.8b when the tiny
        # model is too weak but you still want an instant, low-footprint local worker.
        size_gb=4.3,
        # MEASURED 2026-09-22, which is what the 9.5 that used to sit here asked for. That
        # number was floor-anchored to a load the runaway watchdog ABORTED on 2026-08-23 at
        # 12.8 GiB GTT and still climbing — an aborted load measures the abort, not the
        # model. A completed one now has: serving at 65536, with this as the only resident
        # model, the WHOLE BOX reported 7.85 GiB of GTT (`debug-connect.sh metrics`,
        # `gpu_mem.gtt_used_bytes`), against a 15.0 GiB declaration. The declaration was
        # roughly double the truth and it cost a real eviction — the operator loaded this
        # 4.3 GB model beside gpt-oss-120b and the coordinator threw the 120b out to make
        # room that already existed. 3.5 puts the declaration at 8.4 GiB at this window:
        # still ABOVE everything measured, because part of that 7.85 is the box's own
        # baseline GTT and not this model at all. Left deliberately generous rather than
        # tightened to the reading, since the reading has no no-model baseline subtracted
        # from it; revisit with one.
        runtime_overhead_gb=3.5,
        note="Small dense model — noticeably smarter than qwen3.5-0.8b while still "
        "loading instantly and co-residing beside anything. A solid low-tier daily "
        "driver for local one-shots. A hybrid reasoner: set its thinking level per "
        "task in LLM Settings ('none' runs it as a snappy Instruct model); tools on.",
        # A hybrid Qwen: emits <think> when thinking is on, so parse it onto the
        # reasoning channel (deepseek) and drive the on/off via the hybrid toggle.
        supports_reasoning=True,
        reasoning_format="deepseek",
        hybrid_thinking=True,
        # Native 256k; serves the conservative gateway default like the other low-tier
        # entries. A dense 4B KV stays cheap here, so a big -c is affordable.
        native_context_window=262144,
        kv_gb_per_128k=1.2,
    ),
    LocalModel(
        id="qwen3.8-flash-next",
        label="Qwen3.8 Flash-Next · vision + reasoning (Pooled engine)",
        served_model="qwen3.8-flash-next",
        # Same Qwen3.8 hybrid sampling split as the 27B entries: non-thinking temp 0.7 / top_p
        # 0.8 / presence_penalty 1.5; thinking temp 1.0 / top_p 0.95.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5),
        sampling_thinking=Sampling(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0),
        tiers=("vision", "high"),
        supports_vision=True,
        supports_tools=True,
        # Never pulled by a plain enable: ~88 GiB, and it only runs on its own engine.
        recommended=False,
        hf_repo="unsloth/Qwen3.8-Flash-Next-GGUF",
        gguf_include="*UD-IQ4_XS*.gguf",
        # Exact name, as on the 27B entries, so the BF16 projector beside it is not pulled.
        mmproj_include="mmproj-F16.gguf",
        image_min_tokens=2048,
        supports_video=True,
        quant="UD-IQ4_XS",
        # GiB on disk (the catalog's unit): HF's 93.7 decimal GB of UD-IQ4_XS shards is 87.3
        # GiB — the 60.4 GiB of weights plus the 26.8 GiB engram table in the plan's §3 — plus
        # the 904 MB (0.84 GiB) F16 projector. Kept at the GiB sum so the install bar does not
        # cap at 94% and read as a stall (the Nemotron note).
        size_gb=88.1,
        note="125B MoE (~6B active) + a 51B n-gram engram table, text + vision — a hybrid "
        "reasoner meant to replace the gpt-oss-120b + Qwen3.8-27B pair on its own engine "
        "(FLASH_NEXT_ENGINE_PLAN). Served from the separate Flash-Next container as one shared "
        "512k-token pool across eleven floating slots (warm role prefixes and live "
        "conversations); never co-resident with the standard gateway. ~88 GiB on disk; booked at "
        "the measured ~74 GiB on the GPU plus up to ~10 GiB of host-side prompt checkpoints "
        "(~84 GiB in all), and a load needs ~80 GiB free.",
        supports_reasoning=True,
        reasoning_format="deepseek",
        hybrid_thinking=True,
        thinking_effort_map=dict(QWEN38_EFFORT_LEVELS),
        template_default_effort=QWEN38_TEMPLATE_DEFAULT_EFFORT,
        # Verified live 2026-10-04 on the served template (`preserve_thinking` /
        # `last_query_index`); the 27B entries are not set until theirs is shown to match.
        preserves_reasoning=True,
        # The longest single sequence: any slot may grow to `n_ctx_train` inside the pool. The
        # served shape is `kv_pool`, which the window and slot overrides cannot change; each
        # role's own limit is its pool cap (slot_roles).
        context_window=262144,
        native_context_window=262144,
        kv_gb_per_128k=_FLASH_NEXT_KV_GB_PER_128K,
        runtime_overhead_gb=_FLASH_NEXT_RUNTIME_OVERHEAD_GB,
        recurrent=True,
        # DERIVED (~0.11 GiB, the recurrent state a checkpoint copies), not measured — F2 check
        # 4 replaces it. Booked rather than left at zero because the plan's resident budget
        # (§3) counts it, and the count is pinned below so the measured-cost rule cannot hand
        # this guess 16 per slot.
        checkpoint_gb=0.11,
        served_ctx_checkpoints=8,
        # The image builds the sidecar patch in (F4); the store still proves it per save.
        kv_restore_needs_patch=True,
        engine=engines.FLASH_NEXT,
        # Slots are floating prefix caches over one shared pool (§4a, WARM_SLOT_POOL_PLAN);
        # `effective_slots` serves the pool's count whatever this says, so the two are kept
        # equal.
        default_slots=slot_roles.FLASH_NEXT_POOL.n_slots,
        kv_pool=slot_roles.FLASH_NEXT_POOL,
        file_backed_gb=_FLASH_NEXT_FILE_BACKED_GB,
        extra_server_args=(
            # Read the GPU weights with a buffered read rather than through the mapping. With
            # `--lazy-mode on` the engram table below is STILL mapped (lazy tensors are mmapped
            # whatever the load mode, prefetch 0), so it stays file-backed; only the ~60 GiB
            # bound for Vulkan changes path. `mmap` MAP_POPULATEs those shards into page cache
            # before uploading, which is what drove a 1M-pool load under the guard's 6 GB host
            # floor twice. MEASURED 2026-10-03 at 512k: `none` loaded in 27 s (mmap 41), the
            # read's cache peaked at 52 GiB and fell back to ~18, steady host free 25.8 GB
            # against mmap's 16.5. What the read leaves in cache is unmapped and dropped by
            # range during the load (local_weights.drop_weights_page_cache_except_mapped).
            # The old note here — "`--no-mmap` exhausted RAM in the published runs" — predates
            # lazy mode, which is what keeps the engram out of that read. Catalog flags
            # supersede the shared command's `--no-mmap` (llama_swap_config), so this is the
            # ONLY load-mode flag on the line. `dio` would fall back to buffered on Vulkan's
            # pinned staging, so it buys nothing over `none`.
            "--load-mode",
            "none",
            # The 26.8 GiB engram tensor exceeds Vulkan's 4 GiB binding limit; GPU placement
            # aborted in the published runs. Pin it to CPU, paged in from the mapping. The
            # page-cache drop reads this rule to know which byte ranges to leave
            # (`cpu_mapped_tensor_patterns`).
            "-ot",
            "per_layer_token_embd=CPU",
            "--lazy-mode",
            "on",
            # q8_0 KV — `_FLASH_NEXT_KV_GB_PER_128K` MOVES WITH THIS. `-fa` is served
            # unconditionally, which a quantized cache requires.
            "-ctk",
            "q8_0",
            "-ctv",
            "q8_0",
            # Server-wide video sampling rate. Two frames merge into one image's tokens, so
            # the engine's default 4 fps costs >= 4k tokens per second of clip and a minute
            # fits no slot; at 1 fps a 60 s clip is ~30 pairs. Rendered from the same
            # constant the slot charge uses so the two cannot drift; NATIVE_VIDEO_PLAN V0's
            # on-box measurement confirms or moves it.
            "--video-fps",
            f"{slot_roles.VIDEO_FPS:g}",
        ),
    ),
)


# Qwen4-35B-A3B (FLASH_ENGINE_QWEN4_MTP_PLAN Q2): the Flash-Next family at about a third of the
# size — 40 layers, the same 3:1 Gated DeltaNet / QSA layout (10 attention layers, 2 KV heads x
# 256), 256 experts with ~3B active, and a 20.5B-parameter engram table in the same
# `per_layer_token_embd` tensor. So it runs on Flash-Next's engine with Flash-Next's serving
# flags (load mode, the engram pinned to CPU, lazy mode, q8_0 KV, video fps) and its slots, and
# the engine serves ONE of them at a time (`sole_model`). Unsloth's two-shard layout keeps the
# engram alone in shard 2, as Flash-Next's repo does, so the page-cache drop and the file-backed
# booking work unchanged. Pinned to the HF commit they were picked at: a day-old repo is
# re-uploaded as llama.cpp fixes land (#33685 keeps qwen4exp control tensors unquantized).
# 400b9113 is Unsloth's official MTP update (2026-12-07): only shard 1's MTP layer changed, so
# a box holding the first pin is grafted in place (deploy/mtpgraft) rather than re-downloaded.
_QWEN4_HF_REVISION = "400b9113d44de8dfb8541a690aebbeaf8f597d3b"
_QWEN4_MTP_GRAFT_FROM = "85a51187d937d87d799be9a10fa30732ee31432c"

# MEASURED (2026-12-05, Q3): the resident footprint grew 17.3 from a 1M to a 2M pool (44.5 ->
# 61.8), 2.16 per 128k cells, booked at 2.25 so the estimate is never under the load. The
# derived 2.92 (Flash-Next's per-layer cost x 10/12) ran high.
_QWEN4_KV_GB_PER_128K = 2.25
# DERIVED: compute buffers and the vision workspace, which Flash-Next's measured fit folded into
# its fixed term. Booked rather than zero until a cold load replaces it.
_QWEN4_RUNTIME_OVERHEAD_GB = 2.0
# DERIVED: one context checkpoint is the recurrent state, 30 DeltaNet layers x 32 heads x
# 128 x 128 x f32 (~60 MiB), plus the conv rows.
_QWEN4_CHECKPOINT_GB = 0.07


def _qwen4(
    *,
    model_id: str,
    label: str,
    quant: str,
    size_gb: float,
    engram_gb: float,
    note: str,
    gguf_include: str | None = None,
    ple_include: str | None = None,
    variant: str = "",
) -> LocalModel:
    flash_next = _BY_ID_PRE[FLASH_NEXT_ID]
    return dataclasses.replace(
        flash_next,
        id=model_id,
        label=label,
        served_model=model_id,
        hf_repo="unsloth/Qwen4-35B-A3B-GGUF",
        hf_revision=_QWEN4_HF_REVISION,
        mtp_graft_from=_QWEN4_MTP_GRAFT_FROM,
        gguf_include=gguf_include or f"*{quant}*.gguf",
        ple_include=ple_include,
        # Exact name: the repo also ships mmproj-BF16 and -F32, which a glob would pull too.
        mmproj_include="mmproj-F16.gguf",
        quant=quant,
        variant=variant,
        size_gb=size_gb,
        note=note,
        # Measured on the box (2026-12-16): a 13 s phone clip sent as an `input_video` part
        # came back described in order with its cut times (11.6k prompt tokens at the
        # engine's default rate, 44 s). The engine's 1 fps rate is kept from Flash-Next.
        supports_video=True,
        thinking_effort_map=dict(QWEN4_EFFORT_LEVELS),
        template_default_effort=QWEN4_TEMPLATE_DEFAULT_EFFORT,
        # The model card turns `preserve_thinking` on by default: the model expects to see its
        # own earlier thinking on each step. Without it a tool loop shows the model its calls
        # without the reasoning behind them, which can send it round the same calls again
        # (owner, 2026-12-11). The owner can still turn the replay off per engine on the LLM
        # screen's reasoning card (`EngineEfforts.replays`).
        preserves_reasoning=True,
        context_window=slot_roles.QWEN4_CTX_TRAIN,
        native_context_window=slot_roles.QWEN4_CTX_TRAIN,
        kv_gb_per_128k=_QWEN4_KV_GB_PER_128K,
        runtime_overhead_gb=_QWEN4_RUNTIME_OVERHEAD_GB,
        checkpoint_gb=_QWEN4_CHECKPOINT_GB,
        kv_pool=slot_roles.QWEN4_POOL,
        default_slots=slot_roles.QWEN4_POOL.n_slots,
        file_backed_gb=engram_gb,
    )


FLASH_NEXT_ID = "qwen3.8-flash-next"
_BY_ID_PRE = {m.id: m for m in CATALOG}
CATALOG = CATALOG + (
    # GiB, the catalog's unit: shard 1 24.72 GB + the IQ4_NL engram 11.52 GB + the 0.90 GB
    # projector = 37.14 GB = 34.6 GiB. The engram is 10.73 GiB of it.
    _qwen4(
        model_id="qwen4-35b-a3b",
        label="Qwen4 35B-A3B · vision + reasoning (Pooled engine)",
        quant="UD-Q4_K_XL",
        size_gb=34.6,
        engram_gb=10.73,
        note="35B MoE (~3B active) + a 20B n-gram engram table, text + vision — Flash-Next's "
        "smaller sibling (Dec 2026), served on the Pooled engine in place of Flash-Next, on the "
        "same roles over fourteen slots and a 2M-token pool. ~35 GiB on disk; about "
        "two-thirds Flash-Next's memory, estimated until it has served on the box.",
    ),
    # The same Q4 weights with the Q8_0 engram table in place of the shipped IQ4_NL one
    # (owner, 2026-12-05): Unsloth measures mean KLD 0.0375 -> 0.0352 on UD-Q4_K_XL, ~6%, and
    # BF16 no better than Q8_0. The table is served memory-mapped from the SSD, so it costs
    # page cache for the rows text actually touches, not GPU memory. Its own entry (and folder)
    # because the two differ in files; shard 2 (the IQ4_NL table) is never downloaded.
    # GiB: shard 1 24.72 GB + the Q8_0 engram 21.76 GB + the 0.90 GB projector = 47.38 GB.
    _qwen4(
        model_id="qwen4-35b-a3b-q8e",
        label="Qwen4 35B-A3B · Q8 engram · vision + reasoning (Pooled engine)",
        quant="UD-Q4_K_XL",
        variant="Q8 engram",
        size_gb=44.1,
        engram_gb=20.27,
        gguf_include="*UD-Q4_K_XL*-00001-of-00002.gguf",
        ple_include="*engram-Q8_0.gguf_file",
        note="Qwen4 35B-A3B Q4 with the Q8_0 engram table swapped in (llama.cpp --ple), "
        "~6% lower KL divergence than the shipped table. Same GPU memory; the larger table "
        "is read from the SSD as needed. ~44 GiB on disk.",
    ),
)

# Qwen4 on the Gufo engine (GUFO_ENGINE_PLAN §2-3). Its own LocalModel rather than `_qwen4`,
# which copies Flash-Next's llama.cpp-shaped fields: nothing here is a llama-server flag.
#
# K/V per 128k pool tokens, DERIVED from Gufo's source (§3), until G1 measures them: 10
# attention layers x 2 heads x 256 x (K + V) plus the MTP layer, and the pooled indexer keys
# (F16 in both cases). F16: 22 + 0.7 = 22.7 KiB a token; q8_0 (patch P4, 34 bytes per 32
# values): 11.7 + 0.7 = 12.4 KiB. So 2M costs ~45 GiB at F16 and ~25 at q8_0.
GUFO_KV_F16 = "f16"
GUFO_KV_Q8_0 = "q8_0"
# q8_0's row with less rounding noise (patch 0005, `gufo:…/qwen4exp_engine/kv_type.hpp`):
# "fit" picks each block's scale by its error, "mix" spreads a block's large values before
# rounding. The bytes are q8_0's, so they price as it does. Owner-selectable so the box can
# compare them against F16 (`gufo-probe-g1.sh` P4) before one becomes the default.
GUFO_KV_Q8_VARIANTS = ("q8_fit", "q8_mix", "q8_mix_fit")
_GUFO_QWEN4_Q8_KV_GB_PER_128K = round(12.4 * _KV_REFERENCE_TOKENS / 1024**2, 3)
_GUFO_QWEN4_KV_GB_PER_128K: dict[str, float] = {
    GUFO_KV_F16: round(22.7 * _KV_REFERENCE_TOKENS / 1024**2, 3),
    GUFO_KV_Q8_0: _GUFO_QWEN4_Q8_KV_GB_PER_128K,
    **dict.fromkeys(GUFO_KV_Q8_VARIANTS, _GUFO_QWEN4_Q8_KV_GB_PER_128K),
}
# DERIVED (§3 "What it costs after G1"): fourteen sessions' fixed state at ~0.2 GiB once P2
# stops reserving vision rows and pooled keys per session, plus Gufo's deferred scratch.
_GUFO_QWEN4_RUNTIME_OVERHEAD_GB = 4.0
# Gufo's RAM prefix cache, sized for ONE long chat's checkpoint. Checkpoints are copies on this
# box (its GTT leaves Gufo's page lending off), so 16 GiB of them went to the K/V pool on
# 2026-12-21 and a chat lives in its session, with its persona's prefix on the disk tier. But the
# model is recurrent: a session cannot step back, so with no checkpoint at all a Stop mid-answer
# re-read the whole chat. The owner asked for one checkpoint back, for the chat last spoken in
# (2026-12-22), at a size they pick. 10 GiB holds a chat of about 700k tokens
# (`checkpoint_tokens`); one larger than the budget gets none. A chat's own checkpoints share
# their rows.
_GUFO_QWEN4_CACHE_RAM_GB = 10.0
# The disk tier holds primed prefixes only (a persona's ~30-60k tokens is under a GiB at q8_0),
# so this is room for every persona and learned prefix several times over.
_GUFO_QWEN4_CACHE_DISK_GB = 32.0
# Were the RAM cache off with the disk tier on, Gufo would keep up to 512 MiB of pinned backing for
# disk captures (gufo:docs/internal/server.md, `--cache-ram-bytes off`).
GUFO_DISK_CAPTURE_BACKING_GB = 0.5
# The Unsloth GGUF's `qwen4exp.context_length`. Gufo's source calls 262,144 the shipped native
# context, but the box's first Gufo load (2026-12-18) refused `--enable-yarn` with "context
# 1048576 is within the native 1048576 tokens": the GGUF we pin carries 1M, so no YaRN.
_QWEN4_GGUF_CONTEXT_LENGTH = slot_roles.QWEN4_CTX_TRAIN
# GiB on disk of every file Gufo opens, each counted once wherever it lives: shard 1 (24.72
# GB, through the link to q8e's copy), shard 2 (11.52 GB, the IQ4_NL table Gufo's split reader
# needs present), the BF16 projector (0.90 GB) and q8e's Q8_0 engram (21.76 GB) = 58.90 GB.
_GUFO_QWEN4_SIZE_GB = 54.86
# Shard 2 (10.73 GiB) and the Q8_0 engram (20.27 GiB) are read from the files, never held
# resident, which leaves ~23.9 GiB: shard 1 with the MTP head (23.0) and the projector (0.84).
_GUFO_QWEN4_FILE_BACKED_GB = 31.0
# What the Gufo entry downloads itself: shard 2 (10.73 GiB) and the projector (0.84 GiB).
_GUFO_QWEN4_OWN_SIZE_GB = 11.57
GUFO_QWEN4_ID = "qwen4-35b-a3b-q8e-gufo"
_QWEN4_Q8E = next(m for m in CATALOG if m.id == "qwen4-35b-a3b-q8e")
CATALOG = CATALOG + (
    LocalModel(
        id=GUFO_QWEN4_ID,
        label="Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)",
        served_model=GUFO_QWEN4_ID,
        sampling=_QWEN4_Q8E.sampling,
        sampling_thinking=_QWEN4_Q8E.sampling_thinking,
        tiers=("vision", "high"),
        supports_vision=True,
        supports_tools=True,
        recommended=False,
        hf_repo="unsloth/Qwen4-35B-A3B-GGUF",
        hf_revision=_QWEN4_HF_REVISION,
        # Only this entry's own shard: shard 1 is a link to q8e's copy, so a glob matching it
        # would have `hf download` replace the link with a 24.7 GB duplicate.
        gguf_include="*UD-Q4_K_XL*-00002-of-00002.gguf",
        # BF16: the file Gufo's lock pins and its quality report covers. Fetched into an
        # `mmproj/` subfolder, since Gufo loads a `mmproj-BF16.gguf` it finds beside shard 1
        # whether or not it was asked to.
        mmproj_include="mmproj-BF16.gguf",
        quant="UD-Q4_K_XL",
        variant="Q8 engram",
        size_gb=_GUFO_QWEN4_SIZE_GB,
        note="Qwen4 35B-A3B Q4 with the Q8_0 engram, served by Gufo (GUFO_ENGINE_PLAN): about "
        "3.5x the prefill and, with MTP, about 2x the decode of the Pooled engine, over a "
        "shared pool of up to 2M tokens across fourteen sessions with q8_0 K/V. Uses q8e's "
        "files and adds ~12 GiB of its own. Images and video.",
        supports_reasoning=True,
        hybrid_thinking=True,
        thinking_effort_map=dict(QWEN4_EFFORT_LEVELS),
        template_default_effort=QWEN4_TEMPLATE_DEFAULT_EFFORT,
        preserves_reasoning=True,
        # Gufo takes a video as its frames (deploy/patches/gufo/0008-video-frames.patch). An
        # image built before that patch refuses the part; the model then watches a span as
        # the clip's pictures, so video works on either image with nothing to switch.
        supports_video=True,
        video_as_frames=True,
        watches_stills=True,
        context_window=slot_roles.QWEN4_CTX_TRAIN,
        native_context_window=slot_roles.QWEN4_CTX_TRAIN,
        recurrent=True,
        engine=engines.GUFO,
        default_slots=slot_roles.GUFO_QWEN4_POOL.n_slots,
        kv_pool=slot_roles.GUFO_QWEN4_POOL,
        pins_slots=False,
        weights_from="qwen4-35b-a3b-q8e",
        own_size_gb=_GUFO_QWEN4_OWN_SIZE_GB,
        kv_gb_per_128k=_GUFO_QWEN4_KV_GB_PER_128K[GUFO_KV_Q8_0],
        kv_gb_per_128k_by_type=dict(_GUFO_QWEN4_KV_GB_PER_128K),
        default_kv_type=GUFO_KV_Q8_0,
        runtime_overhead_gb=_GUFO_QWEN4_RUNTIME_OVERHEAD_GB,
        cache_ram_gb=_GUFO_QWEN4_CACHE_RAM_GB,
        cache_ram_choices=(0, 5, 10, 16),
        cache_disk_gb=_GUFO_QWEN4_CACHE_DISK_GB,
        file_backed_gb=_GUFO_QWEN4_FILE_BACKED_GB,
        gguf_context_length=_QWEN4_GGUF_CONTEXT_LENGTH,
        # Gufo's own flags, bounded by `launch_flags.GUFO_EXTRA_ARG_FLAGS` when an operator adds
        # more. MTP from the model's own head (no extra file); DFlash2 is G5.
        extra_server_args=("--speculative", "mtp"),
    ),
)

# Qwen4 at Q8 on Gufo (GUFO_ENGINE_PLAN G7, owner 2026-12-18; §2's "Q8-weights sibling"):
# Unsloth's UD-Q8_K_XL, the second build Gufo's lock pins. Standalone: shard 2 is its own Q8_0
# n-gram table, read from the file, so no `--ngram-table` and no base. Gufo measured about half
# Q4's decode on gfx1151. Its attention shape is Qwen4's, so patch 0004's q8_0 cache serves it.
# GiB on disk: shard 1 40.53 GB + shard 2 21.76 GB + the 0.90 GB BF16 projector = 63.19 GB.
_GUFO_QWEN4_Q8_SIZE_GB = 58.85
# Shard 2 (the Q8_0 table, 20.27 GiB) is read from the file, so ~38.6 GiB stays resident.
_GUFO_QWEN4_Q8_FILE_BACKED_GB = 20.27
GUFO_QWEN4_Q8_ID = "qwen4-35b-a3b-q8-gufo"
_GUFO_QWEN4 = CATALOG[-1]
CATALOG = CATALOG + (
    dataclasses.replace(
        _GUFO_QWEN4,
        id=GUFO_QWEN4_Q8_ID,
        label="Qwen4 35B-A3B · Q8 · vision + reasoning (Gufo engine)",
        served_model=GUFO_QWEN4_Q8_ID,
        gguf_include="*UD-Q8_K_XL*.gguf",
        quant="UD-Q8_K_XL",
        variant="",
        size_gb=_GUFO_QWEN4_Q8_SIZE_GB,
        note="Qwen4 35B-A3B at Q8 (UD-Q8_K_XL) on Gufo: the same pool, sessions and q8_0 K/V as "
        "the Q4 build, about half its decode speed and ~15 GiB more memory. ~59 GiB to "
        "download. Images and video.",
        weights_from="",
        own_size_gb=0.0,
        file_backed_gb=_GUFO_QWEN4_Q8_FILE_BACKED_GB,
        engram_include="*UD-Q8_K_XL*-00002-of-00002.gguf",
    ),
)

# Qwen3.8 Flash-Next on Gufo (GUFO_ENGINE_PLAN G7, owner 2026-12-18). Gufo serves only Unsloth's
# UD-Q4_K_XL at the revision its lock pins (`gufo:src/models/qwen38_flash_next`), not the
# UD-IQ4_XS the Pooled engine serves, so it is a download of its own. There is no Q8 build to
# offer: Unsloth ships no UD-Q8_K_XL, and the plain Q8_0 holds ~125 GiB beside its table, past
# the ~108 GiB the GPU can map. The "Q8" choice is the Q8_0 engram table instead (below).
_FLASH_NEXT_GUFO_REVISION = "d96201194f103c906994f283f504209dc8d2a10c"
# Gufo's published figure, F16 with MTP: about 27.5 KiB a token (`gufo:docs/models/
# qwen3.8-flash-next.md` "Long context"). F16 only: patch 0004 refuses q8_0 on this shape.
_GUFO_FLASH_NEXT_KV_GB_PER_128K = round(27.5 * _KV_REFERENCE_TOKENS / 1024**2, 3)
# DERIVED like Qwen4's (§3): eleven sessions' fixed state, Gated DeltaNet's recurrent state
# included, and Gufo's deferred scratch. G7's box probe replaces it.
_GUFO_FLASH_NEXT_RUNTIME_OVERHEAD_GB = 4.0
# A quarter of Qwen4's: the weights leave little room, and the box probe shows what a smaller
# cache costs in reuse.
_GUFO_FLASH_NEXT_CACHE_RAM_GB = 4.0
# GiB on disk: four shards (111.33 GB), the shared Q8_0 MTP head (2.79 GB) and the BF16
# projector (0.91 GB) = 115.03 GB.
_GUFO_FLASH_NEXT_SIZE_GB = 107.13
# Shard 4 is the IQ4_NL engram table alone (26.82 GiB, byte-identical to the Pooled build's
# shard 4), read from the file: ~80.3 GiB stays resident.
_GUFO_FLASH_NEXT_FILE_BACKED_GB = 26.82
GUFO_FLASH_NEXT_ID = "qwen3.8-flash-next-gufo"
_FLASH_NEXT = next(m for m in CATALOG if m.id == "qwen3.8-flash-next")
_GUFO_FLASH_NEXT = dataclasses.replace(
    _GUFO_QWEN4,
    id=GUFO_FLASH_NEXT_ID,
    label="Qwen3.8 Flash-Next · vision + reasoning (Gufo engine)",
    # Its disk tier waits on the owner: the Qwen4 entry's prefix store is what he asked for.
    cache_disk_gb=0.0,
    served_model=GUFO_FLASH_NEXT_ID,
    sampling=_FLASH_NEXT.sampling,
    sampling_thinking=_FLASH_NEXT.sampling_thinking,
    hf_repo="unsloth/Qwen3.8-Flash-Next-GGUF",
    hf_revision=_FLASH_NEXT_GUFO_REVISION,
    gguf_include="*UD-Q4_K_XL*.gguf",
    mtp_include="MTP/mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf",
    engram_include="*UD-Q4_K_XL*-00004-of-00004.gguf",
    quant="UD-Q4_K_XL",
    variant="",
    size_gb=_GUFO_FLASH_NEXT_SIZE_GB,
    note="Qwen3.8 Flash-Next (UD-Q4_K_XL) on Gufo, with MTP: a 262k context over a shared "
    "pool of 256k to 512k at F16 K/V, since its weights hold ~80 GiB. No room for image or "
    "music beside it. ~107 GiB to download. Images and video.",
    # Flash-Next's own template levels: Gufo passes the level through to the template.
    thinking_effort_map=dict(QWEN38_EFFORT_LEVELS),
    template_default_effort=QWEN38_TEMPLATE_DEFAULT_EFFORT,
    context_window=slot_roles.FLASH_NEXT_CTX_TRAIN,
    native_context_window=slot_roles.FLASH_NEXT_CTX_TRAIN,
    default_slots=slot_roles.GUFO_FLASH_NEXT_POOL.n_slots,
    kv_pool=slot_roles.GUFO_FLASH_NEXT_POOL,
    weights_from="",
    own_size_gb=0.0,
    kv_gb_per_128k=_GUFO_FLASH_NEXT_KV_GB_PER_128K,
    kv_gb_per_128k_by_type={},
    default_kv_type="",
    runtime_overhead_gb=_GUFO_FLASH_NEXT_RUNTIME_OVERHEAD_GB,
    cache_ram_gb=_GUFO_FLASH_NEXT_CACHE_RAM_GB,
    cache_ram_choices=(),
    file_backed_gb=_GUFO_FLASH_NEXT_FILE_BACKED_GB,
    gguf_context_length=slot_roles.FLASH_NEXT_CTX_TRAIN,
)
# The same weights with Unsloth's Q8_0 engram table (owner, 2026-12-18), as Qwen4's q8e: the
# table is read from the SSD, so GPU memory is unchanged. This entry downloads only the table
# (54.4 GB) and serves everything else from the Flash-Next Gufo folder; Gufo's split reader
# still opens that folder's shard 4 (the IQ4_NL table), which goes unread.
_GUFO_FLASH_NEXT_Q8E_TABLE_GB = 50.67
GUFO_FLASH_NEXT_Q8E_ID = "qwen3.8-flash-next-q8e-gufo"
CATALOG = CATALOG + (
    _GUFO_FLASH_NEXT,
    dataclasses.replace(
        _GUFO_FLASH_NEXT,
        id=GUFO_FLASH_NEXT_Q8E_ID,
        label="Qwen3.8 Flash-Next · Q8 engram · vision + reasoning (Gufo engine)",
        served_model=GUFO_FLASH_NEXT_Q8E_ID,
        # The weights, MTP head and projector globs stay the base's: an overlay serves them
        # from the base's folder (`is_overlay`).
        engram_include="",
        ngram_table_include="*engram-Q8_0.gguf_file",
        variant="Q8 engram",
        # Every file Gufo opens, once: the base's 107.13 GiB and this table.
        size_gb=round(_GUFO_FLASH_NEXT_SIZE_GB + _GUFO_FLASH_NEXT_Q8E_TABLE_GB, 2),
        note="Qwen3.8 Flash-Next Q4 on Gufo with the Q8_0 engram table in place of the shipped "
        "IQ4_NL one, read from the SSD: the same memory as the Q4 build. Installs it too, "
        "and adds ~51 GiB of its own.",
        weights_from=GUFO_FLASH_NEXT_ID,
        own_size_gb=_GUFO_FLASH_NEXT_Q8E_TABLE_GB,
        file_backed_gb=round(_GUFO_FLASH_NEXT_FILE_BACKED_GB + _GUFO_FLASH_NEXT_Q8E_TABLE_GB, 2),
    ),
)

_BY_ID = {m.id: m for m in CATALOG}

# DECOMMISSIONED model ids — entries removed from the catalog above that must be
# actively UNINSTALLED from any box still holding them, not merely dropped from the
# picker. deploy/local-models-sync.sh reads this (via `retired_ids()`) and, for any
# retired id actually present on a box, force-subtracts it from the served roster and
# prunes its weights on the next update — the no-shell path to retiring a model the
# operator can't `rm` themselves (CLAUDE.md #10). A box that never installed one is
# unaffected (it stays off the fast-path only while a retired weight lingers).
# The 3.6 pair is superseded by qwen3.8-27b / -q4 (its newer-generation twins), so nothing
# routes there. `qwen3.8-27b-mtp` is a different retirement: MTP turned out to be a serving MODE
# of the Q4 entry rather than a model, so the duplicate entry was dropped from CATALOG — but it
# was never listed here, which is not the same thing. Dropping an id from the catalog only hides
# it from the picker; a box that installed it keeps ~16.8 GB of weights under
# /models/qwen3.8-27b-mtp/ that nothing will ever serve and the owner cannot `rm` (CLAUDE.md
# #10). Listing it is what actually reclaims the disk on the next update.
# The Dec 2026 cut (owner, 2026-12-05): the box runs the Pooled engine for everything, so
# every standard-engine model but the two small Qwen3.5s went.
RETIRED_IDS: tuple[str, ...] = (
    "qwen3.6-27b",
    "qwen3.6-27b-q4",
    "qwen3.8-27b-mtp",
    "qwen3-vl-30b",
    "qwen3-vl-30b-q4",
    "llama-4-scout-int4",
    "gpt-oss-120b",
    "nemotron-3.5-lightning-30b",
    "qwen3.8-27b",
    "qwen3.8-27b-q4",
    "qwen3.8-27b-abliterated",
    "qwen3-coder-next",
    "qwen3-coder-next-q8",
    "glm-4.5-air",
    "qwen3-30b-a3b",
    "llama-3.3-70b",
    "nemotron-3-super-120b",
    "qwen3.5-122b-a10b-mtp",
    "qwen3-next-80b-a3b",
)

# Served-model names that emit reasoning + honor `reasoning_effort`. The router
# consults this to decide whether a `local:<served_model>` call may carry an effort
# (and the loop/UI surface the thinking trace only for these).
REASONING_SERVED_MODELS: frozenset[str] = frozenset(
    m.served_model for m in CATALOG if m.supports_reasoning
)


_BY_SERVED = {m.served_model: m for m in CATALOG}

# Fallback window for a `local:<served_model>` spec we don't recognize (an operator
# serving a model outside the catalog): the gateway's default `-c` for the set.
DEFAULT_LOCAL_CONTEXT_WINDOW = 32768


def get(model_id: str) -> LocalModel | None:
    return _BY_ID.get(model_id)


def context_window(served_model: str) -> int:
    """The context window a `local:<served_model>` runs with — the catalog value
    when known, else the gateway's default. Drives the PWA's context-usage meter."""
    model = _BY_SERVED.get(served_model)
    return model.context_window if model else DEFAULT_LOCAL_CONTEXT_WINDOW


def supports_vision(served_model: str) -> bool:
    """Whether a `local:<served_model>` can accept image content. False for a served
    name outside the catalog — the safe default that drops image bytes rather than
    sending them to a model with no vision projector (which errors at the gateway)."""
    model = _BY_SERVED.get(served_model)
    return model.supports_vision if model else False


# Served models whose running engine refused a video part, and when (monotonic): an engine
# image older than the catalog (an update whose engine build failed keeps the previous
# image). A refusal lapses, because an engine rebuild from Ops replaces the image without
# restarting this process; asking an old image again costs one refused request.
_VIDEO_REFUSED: dict[str, float] = {}
VIDEO_REFUSAL_SECONDS: Final = 900.0


def refuse_video(served_model: str) -> None:
    """Record that `served_model`'s engine refused a video part, so nothing sends it another
    for `VIDEO_REFUSAL_SECONDS`."""
    _VIDEO_REFUSED[served_model] = time.monotonic()


def video_refused(served_model: str) -> bool:
    """Whether `served_model`'s engine refused a video part recently enough to still count."""
    at = _VIDEO_REFUSED.get(served_model)
    return at is not None and time.monotonic() - at < VIDEO_REFUSAL_SECONDS


def supports_video(served_model: str) -> bool:
    """Whether a `local:<served_model>` takes a native `input_video` part. False off the
    catalog, like `supports_vision`: an unconfirmed engine gets stills, never a clip. False
    too while its engine's refusal of one stands (`refuse_video`)."""
    model = _BY_SERVED.get(served_model)
    return bool(model and model.supports_video and not video_refused(served_model))


def video_as_frames(served_model: str) -> bool:
    """Whether a video goes to `served_model` as its frames rather than as a clip."""
    model = _BY_SERVED.get(served_model)
    return model.video_as_frames if model else False


def watches_video(served_model: str) -> bool:
    """Whether a `local:<served_model>` is offered `watch_video`: it takes a clip, or it sees
    pictures and its entry opts in to watching a span as pictures (`watches_stills`)."""
    model = _BY_SERVED.get(served_model)
    if model is None:
        return False
    return supports_video(served_model) or (model.supports_vision and model.watches_stills)


def tool_round_text_is_analysis(served_model: str) -> bool:
    """Whether a tool-call round's `content` from this model is leaked thinking rather
    than something it meant the owner to read. True for a harmony reasoner (gpt-oss), which
    has no user-facing preamble and sometimes puts a tool round's analysis on the content
    channel. False for a model whose engine splits its thinking onto `reasoning_content`
    (`LocalModel.splits_thinking`: the Qwen family, on llama.cpp or Gufo), so what is left in
    `content` is narration the owner should keep seeing — treating it as analysis is what made
    Qwen's answer text vanish into the trace mid-turn, again on Gufo (owner, 2026-12-19). A
    served name outside the catalog keeps the harmony assumption (the prior behavior)."""
    model = _BY_SERVED.get(served_model)
    return model is None or not model.splits_thinking


def replays_reasoning(provider: str, served_model: str) -> bool:
    """Whether assistant steps' reasoning goes back on the wire to (provider, model).
    The ONE gate the adapter's serializer and the router's slot estimate share. Never a cloud
    provider, and never a served name outside the catalog (an unknown template)."""
    if provider != LOCAL_PROVIDER:
        return False
    model = _BY_SERVED.get(served_model)
    return model.preserves_reasoning if model else False


def id_for_served(served_model: str) -> str | None:
    """Catalog id for a served-model name (the gateway loads/reports served names,
    but per-model settings — overrides, staging — key off the catalog id), or None
    for a served name outside the catalog."""
    model = _BY_SERVED.get(served_model)
    return model.id if model else None


def get_by_served(served_model: str) -> LocalModel | None:
    """The catalog entry a gateway `served_model` name maps to, or None for a served
    name outside the catalog (an operator serving something unlisted)."""
    return _BY_SERVED.get(served_model)


def pool_of(served_model: str) -> slot_roles.KvPool | None:
    """The shared KV pool `served_model` serves, or None when its slots split `-c` evenly."""
    model = _BY_SERVED.get(served_model)
    return model.kv_pool if model is not None else None


def pins_slots(served_model: str) -> bool:
    """Whether calls to `served_model` may name a slot (`id_slot`) and its slots may be saved,
    restored or erased. False only for an entry that says so (Gufo, whose sessions float and
    whose own cache restores prefixes); a name outside the catalog keeps llama-server's
    behavior."""
    model = _BY_SERVED.get(served_model)
    return model.pins_slots if model is not None else True


def slot_pool_of(served_model: str) -> slot_roles.KvPool | None:
    """The pool whose SLOTS this process may pin, tend and save for `served_model`: its pool
    when the engine pins slots, else None. Every slot-work path (placement, `id_slot`, the
    keeper, the pool guard, slot save/restore/erase, the probes) reads this; the role caps,
    the meter and pricing keep reading `pool_of`, which Gufo still has (GUFO_ENGINE_PLAN §4)."""
    return pool_of(served_model) if pins_slots(served_model) else None


def effective_pool(
    model: LocalModel, windows: Mapping[str, int] | None
) -> slot_roles.KvPool | None:
    """The pool `model` serves given the saved per-model window overrides (catalog id ->
    tokens), or None for a model without one.

    A pooled model's saved "window" is its pool size: the one per-model override it has no
    other use for, so the size is chosen through the same store, routes and loaders every
    window override already travels (`set_local_context_window_value`), and every reader that
    passes `windows.get(id, context_window)` as the window — the gateway's load charge,
    residency's eviction budget, the settings meter — prices the size actually served."""
    if model.kv_pool is None:
        return None
    return model.kv_pool.resized((windows or {}).get(model.id))


def cpu_mapped_tensor_patterns(model: LocalModel) -> tuple[str, ...]:
    """The tensor-name regexes the catalog pins to CPU (`-ot <regex>=CPU`) on a file-backed
    model — the tensors whose pages the engine serves from the file mapping, so a page-cache
    drop must leave them (`local_weights.drop_weights_page_cache_except_mapped`).

    Read off the catalog's own flags rather than a second field, so the placement rule and the
    drop that respects it cannot drift apart. Empty for a model with no file-backed share."""
    if model.file_backed_gb <= 0:
        return ()
    args = list(model.extra_server_args)
    out: list[str] = []
    for flag, value in zip(args, args[1:], strict=False):
        if flag not in ("-ot", "--override-tensor"):
            continue
        for rule in value.split(","):
            pattern, _, buffer = rule.rpartition("=")
            if pattern and buffer.upper() == "CPU":
                out.append(pattern)
    return tuple(out)


def engine_of(served_model: str) -> engines.Engine:
    """The engine that serves `served_model`. A name outside the catalog is an operator-served
    model on the standard gateway, the only one an unlisted model can be added to."""
    model = _BY_SERVED.get(served_model)
    return engines.parse(model.engine) if model is not None else engines.STANDARD


# Which model the Pooled engine serves, as this process last read it from the settings store
# (`set_flash_selection`, refreshed beside the effective engine — `engine.ActiveEngine`). The
# engine holds one model at a time, so this is a process-wide fact like the effective engine,
# and the sync readers below (the remap, effort levels, the switch's smoke pick) must agree with
# the async refresh that set it. None, or an id that is not a flash-engine entry, reads as the
# first flash-engine entry — Flash-Next — which is what every box served before Qwen4.
_flash_selection: str | None = None
# This process's installed catalog ids (LOCAL_MODELS), read once: a selection that is not
# installed is not what the engine serves — its config falls back to the first installed flash
# model (`served_flash_model`), so the remap and every reader here must fall back the same way.
_flash_installed: frozenset[str] | None = None


def set_flash_selection(model_id: object) -> None:
    global _flash_selection
    _flash_selection = model_id if isinstance(model_id, str) and model_id else None


def set_flash_installed(model_ids: Sequence[str] | None) -> None:
    """Pin the installed set (tests); None re-reads it from the settings on next use."""
    global _flash_installed
    _flash_installed = frozenset(model_ids) if model_ids is not None else None


def _installed_ids() -> frozenset[str]:
    global _flash_installed
    if _flash_installed is None:
        try:
            from jbrain.config import get_settings  # lazy: config is heavier than the catalog

            _flash_installed = frozenset(get_settings().local_models)
        except Exception:  # noqa: BLE001 — no settings (a bare script): filter nothing
            _flash_installed = frozenset()
    return _flash_installed


def engine_models(engine: engines.Engine) -> tuple[LocalModel, ...]:
    """Every catalog entry `engine` can serve, in catalog order."""
    return tuple(m for m in CATALOG if engines.parse(m.engine) == engine)


def flash_models() -> tuple[LocalModel, ...]:
    """Every catalog entry the Pooled engine can serve, Flash-Next first."""
    return engine_models(engines.FLASH_NEXT)


# Engines that serve ONE model for every local call (the remap sends each call to it). The
# standard gateway serves a roster.
SOLE_MODEL_ENGINES: frozenset[engines.Engine] = frozenset({engines.FLASH_NEXT, engines.GUFO})


# Which model the Gufo engine serves, as this process last read it from the settings store
# (`set_gufo_selection`), kept exactly like `_flash_selection` (GUFO_ENGINE_PLAN G7). None, or
# an id that is not a Gufo entry, reads as the first Gufo entry (Qwen4 with the Q8 engram), the
# one every box served before the engine had a choice.
_gufo_selection: str | None = None


def set_gufo_selection(model_id: object) -> None:
    global _gufo_selection
    _gufo_selection = model_id if isinstance(model_id, str) and model_id else None


def gufo_model(selection: str | None = None) -> LocalModel | None:
    """The Gufo entry `selection` names, falling back to the first one when it names none. With
    no argument: the model the engine actually serves in this process (`served_gufo_model`)."""
    if selection is None:
        return served_gufo_model(_gufo_selection, _installed_ids())
    models = engine_models(engines.GUFO)
    for m in models:
        if m.id == selection:
            return m
    return models[0] if models else None


def served_gufo_model(selection: str | None, installed: Collection[str]) -> LocalModel | None:
    """What the Gufo engine serves: the selected entry when it is installed, else its first
    installed entry, else the selection as named — `served_flash_model`'s rule, so the render,
    the remap and the switch cannot disagree."""
    pick = _gufo_selection if selection is None else selection
    chosen = gufo_model(pick or "")
    if not installed or (chosen is not None and chosen.id in installed):
        return chosen
    for m in engine_models(engines.GUFO):
        if m.id in installed:
            return m
    return chosen


def engine_model(engine: engines.Engine, selection: str | None = None) -> LocalModel | None:
    """`flash_model` or `gufo_model` for a sole-model engine; None for a roster engine."""
    if engine == engines.GUFO:
        return gufo_model(selection)
    if engine == engines.FLASH_NEXT:
        return flash_model(selection)
    return None


def served_engine_model(
    engine: engines.Engine, selection: str | None, installed: Collection[str]
) -> LocalModel | None:
    """`served_flash_model` or `served_gufo_model` for a sole-model engine."""
    if engine == engines.GUFO:
        return served_gufo_model(selection, installed)
    if engine == engines.FLASH_NEXT:
        return served_flash_model(selection, installed)
    return None


def flash_model(selection: str | None = None) -> LocalModel | None:
    """The flash-engine entry `selection` names, falling back to the first one when it names
    none. With no argument: the model the engine actually SERVES in this process — the
    selection, unless it is not installed (`served_flash_model`)."""
    if selection is None:
        return served_flash_model(_flash_selection, _installed_ids())
    models = flash_models()
    for m in models:
        if m.id == selection:
            return m
    return models[0] if models else None


def served_flash_model(selection: str | None, installed: Collection[str]) -> LocalModel | None:
    """The one place that decides what the Pooled engine serves: the selected entry when it is
    installed, else the first installed flash entry in catalog order, else the selection as
    named (nothing installed, or the installed set unknown — empty). The rendered config, the
    remap and the switch all go through it, so a selection whose weights were uninstalled can
    never route calls to a name the config does not carry."""
    # None is this process's selection (the renders pass none and rely on the stamp).
    pick = _flash_selection if selection is None else selection
    chosen = flash_model(pick or "")
    if not installed or (chosen is not None and chosen.id in installed):
        return chosen
    for m in flash_models():
        if m.id in installed:
            return m
    return chosen


def sole_model(engine: engines.Engine) -> LocalModel | None:
    """The one model `engine` serves for every local call, or None for an engine that serves a
    roster. The Pooled engine serves ONE model (plan §4c: every local call remaps to it), chosen
    by the owner among its entries; the standard gateway has many, so there is nothing to remap
    onto."""
    if engine == engines.GUFO:
        return gufo_model()
    if engine == engines.FLASH_NEXT:
        return flash_model()
    return None


def load_blocked_reason(m: LocalModel, active: engines.Engine) -> str | None:
    """Why a Load of `m` cannot work while `active` serves, or None: another engine's model,
    or a Pooled-engine model other than the selected one (its config names only that one)."""
    own = engines.parse(m.engine)
    blocked = engines.blocked_reason(own, active)
    if blocked is not None:
        return blocked
    sole = sole_model(active)
    if own in SOLE_MODEL_ENGINES and sole is not None and sole.id != m.id:
        return (
            f"The {engines.LABEL[own]} engine is serving {sole.label} — change its model "
            "to load this one"
        )
    return None


def remap_for_engine(served_model: str, active: engines.Engine) -> str | None:
    """The served name a local call for `served_model` must use while `active` serves.

    Its own name when it belongs to `active`; the active engine's sole model when that engine
    has one (Flash-Next on: every local call goes to it); None when the active engine has a
    roster and the name is not on it (a Flash-Next pick while Standard serves) — the caller
    then falls back to its own default instead of refusing. Stored picks are never rewritten;
    this is applied per call (FLASH_NEXT_ENGINE_PLAN §4c). A flash name other than the selected
    flash model is remapped too (FLASH_ENGINE_QWEN4_MTP_PLAN §3.2)."""
    sole = sole_model(active)
    if engine_of(served_model) == active and (sole is None or served_model == sole.served_model):
        return served_model
    # Another flash model's name (a stored pick, a GrowBot preference or a debug spec still
    # naming Flash-Next while Qwen4 serves) goes to the one that is served: the engine's config
    # names only it, so the name as given would evict and then fail to load.
    return sole.served_model if sole is not None else None


# The context length KV estimates are normalized to: kv_gb_per_128k is the KV cache at
# 131072 tokens, and KV scales linearly with the served window. (Defined near the top, beside
# the runtime-overhead and vision terms, because load_footprint_gb needs them.)


def resident_weights_gb(model: LocalModel, disk_gb: float | None) -> float:
    """The weights a load pins: the measured on-disk size when known, else the nominal
    `size_gb`, less whatever the engine serves memory-mapped from disk (`file_backed_gb`).

    Flash-Next's engram table is ~27 GiB of the 88 on disk, pinned to CPU and paged in on
    demand; the kernel reclaims those pages under pressure rather than the box running out, so
    charging them as resident would refuse a load that fits (FLASH_NEXT_ENGINE_PLAN §3).
    Clamped at zero so a partial download read as `disk_gb` cannot go negative."""
    weights = disk_gb if disk_gb is not None else model.size_gb
    return max(0.0, weights - model.file_backed_gb)


def _slots_or_default(model: LocalModel, slots: int | None) -> int:
    """None means "whatever this model serves unconfigured" — its catalog `default_slots`."""
    return model.default_slots if slots is None else slots


def _checkpoints_gb(model: LocalModel, slots: int) -> float:
    return (
        model.checkpoint_gb
        * ctx_checkpoints(model.checkpoint_gb, model.served_ctx_checkpoints)
        * model.effective_slots(slots)
    )


# The owner's saved K/V cache type per catalog id, as this process last read it from the
# settings store (`set_kv_type_selection`). A module-level selection like `_flash_selection`
# rather than a parameter, because every pricing function funnels through `_kv_gb` and none of
# their many callers then has to learn the setting: it is refreshed on every effective-engine
# read (`settings_store`), before each render (`llama_swap_config`) and on save, so the worker
# and every API process agree.
_kv_type_selection: dict[str, str] = {}


def set_kv_type_selection(saved: Mapping[str, object] | None) -> None:
    global _kv_type_selection
    _kv_type_selection = {
        k: v for k, v in (saved or {}).items() if isinstance(k, str) and isinstance(v, str)
    }


def kv_type(model: LocalModel, saved: Mapping[str, str] | None = None) -> str:
    """The K/V cache type `model` is served and priced at: the saved type when it is one of
    the entry's, else its default; "" for an entry whose type is fixed by its flags. `saved`
    defaults to this process's selection."""
    if not model.kv_gb_per_128k_by_type:
        return ""
    chosen = (_kv_type_selection if saved is None else saved).get(model.id)
    return chosen if chosen in model.kv_gb_per_128k_by_type else model.default_kv_type


# The owner's saved RAM cache size per catalog id, kept like `_kv_type_selection`.
_cache_ram_selection: dict[str, int] = {}


def set_cache_ram_selection(saved: Mapping[str, object] | None) -> None:
    global _cache_ram_selection
    _cache_ram_selection = {
        k: v
        for k, v in (saved or {}).items()
        if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
    }


def served_cache_ram_gb(model: LocalModel, saved: Mapping[str, int] | None = None) -> float:
    """GiB of RAM prompt cache `model` is served with: the owner's saved size when it is one of
    the entry's, else its default. `saved` defaults to this process's selection."""
    chosen = (_cache_ram_selection if saved is None else saved).get(model.id)
    if chosen is not None and chosen in model.cache_ram_choices:
        return float(chosen)
    return model.cache_ram_gb


# Beside its rows, a checkpoint copies ~60 MB of recurrent state whole (873 MB measured at 63,572
# tokens of q8 K/V). Gufo keeps ~11% of the budget for its records. Patch 0012 is what makes the
# rest usable at q8: before it, a third of each page group was stranded and 10 GiB held ~500k.
_CHECKPOINT_FIXED_BYTES = 60_000_000
_CHECKPOINT_BUDGET_SHARE = 0.89


def checkpoint_tokens(model: LocalModel, gb: float, kv: str | None = None) -> int:
    """About how long a chat `gb` GiB of RAM cache holds the checkpoint of, in tokens, at the
    K/V type `model` is served with (or `kv`): a checkpoint holds the session's own rows."""
    saved = None if kv is None else {model.id: kv}
    row_bytes = kv_gb_per_128k(model, saved) * 1024**3 / _KV_REFERENCE_TOKENS
    room = gb * 1024**3 * _CHECKPOINT_BUDGET_SHARE - _CHECKPOINT_FIXED_BYTES
    return max(0, int(room / row_bytes))


def kv_gb_per_128k(model: LocalModel, saved: Mapping[str, str] | None = None) -> float:
    """GiB of K/V per 128k tokens at the type `model` is served with (`kv_type`)."""
    if not model.kv_gb_per_128k_by_type:
        return model.kv_gb_per_128k
    return model.kv_gb_per_128k_by_type[kv_type(model, saved)]


def _kv_gb(model: LocalModel, window: int, slots: int, kv_type: str | None = None) -> float:
    """KV cache (GiB) for `model` held at `window` tokens across `slots` parallel slots.

    Linear off the 128k reference. `--swa-full` (`kv_full_history`) gives the sliding-window
    layers a full-size cache instead of a ring, which roughly doubles the term — counted here
    so the load reservation, the eviction budget and the settings meter cannot drift apart.
    The rate follows the owner's K/V type where the entry has one (`kv_gb_per_128k`), or
    `kv_type` when a caller prices a type that is not saved (the Engine page's choices)."""
    rate = kv_gb_per_128k(model, None if kv_type is None else {model.id: kv_type})
    if model.kv_pool is not None:
        # One shared pool: the cells (llama.cpp) or the shared cap (Gufo) are sized once at
        # load, however many slots share them. A pooled model's "window" is its saved pool size
        # (`effective_pool`).
        kv = rate * model.kv_pool.resized(window).n_ctx / _KV_REFERENCE_TOKENS
    else:
        kv = rate * window / _KV_REFERENCE_TOKENS * model.effective_slots(slots)
    return kv * 2 if model.kv_full_history else kv


def footprint_gb(
    model: LocalModel, window: int, *, disk_gb: float | None = None, slots: int | None = None
) -> float:
    """Total unified-memory footprint (GiB) of `model` held resident at `window`
    tokens: weights + KV cache. Weights = the measured on-disk size when known
    (`disk_gb`), else the catalog's nominal `size_gb`; KV scales linearly off the 128k
    reference (`kv_gb_per_128k * window / 131072`) — the same figures the settings
    memory meter shows. `slots` (llama-server `-np`) multiplies the KV: each parallel
    slot holds its own `window`-sized cache, so a second slot (the interactive
    keep-warm slot) doubles the KV cost while the weights are shared. On a Strix Halo
    box the iGPU draws from unified system RAM, so this one number is the whole cost of
    keeping the model loaded. The residency budget compares it against live free RAM.

    `slots` goes through `effective_slots`, so a speculative model costs one slot's KV even
    with a larger override saved — matching what the gateway will really serve rather than
    reserving for slots the engine won't allocate. None means the catalog's `default_slots`.

    Weights exclude the file-backed share (`resident_weights_gb`)."""
    slots = _slots_or_default(model, slots)
    weights = resident_weights_gb(model, disk_gb)
    # `--swa-full` doubling lives in `_kv_gb`: omitting it under-reported the model by several
    # GB in both the meter and the eviction budget — on a box that has hard-locked under
    # memory pressure.
    kv = _kv_gb(model, window, slots)
    # Context checkpoints: per slot, and on a hybrid a full copy of the recurrent state each.
    #
    # HOST RAM, not device memory, despite what this comment said for as long as it existed:
    # `common_prompt_checkpoint` holds `std::vector<uint8_t>` buffers (llama.cpp common/common.h).
    # CONFIRMED on the box — raising the count from 2 to 16 left GTT at 26.21 GiB, unchanged to
    # the centibyte. It still belongs in this total because on Strix Halo host and device draw
    # on one physical pool, so the budget counts it either way; what changes is that checkpoints
    # do NOT add to the GTT cap pressure that is this box's documented hang mode.
    #
    # Budgeted at the SERVED count — an operator override through `--ctx-checkpoints` is not
    # threaded in here, which is why that flag is bounded in the settings API rather than left
    # open.
    checkpoints = _checkpoints_gb(model, slots)
    return round(
        weights
        + kv
        + checkpoints
        + CACHE_RAM_GB
        + engine_cache_host_gb(model)
        + _runtime_overhead_gb(model)
        + _vision_resident_gb(model),
        2,
    )


def engine_cache_host_gb(model: LocalModel, gb: float | None = None) -> float:
    """Host GiB the engine's own prompt cache pins: its RAM budget (`gb` prices a size that is
    not saved), or with that off and a disk tier on, the capture backing Gufo keeps for disk
    writes."""
    ram = served_cache_ram_gb(model) if gb is None else gb
    if ram:
        return ram
    return GUFO_DISK_CAPTURE_BACKING_GB if model.cache_disk_gb else 0.0


def _runtime_overhead_gb(model: LocalModel) -> float:
    """Everything a resident model pins that is neither weights nor KV: the recurrent state of
    any linear-attention layers, compute and output buffers, and the MTP draft context on a
    speculative entry. Small individually, but omitting all of them is what made the MTP
    entry's estimate 3 GiB light against the measurement."""
    base = (
        model.runtime_overhead_gb if model.runtime_overhead_gb is not None else RUNTIME_OVERHEAD_GB
    )
    # Gufo's MTP cache is in its per-token K/V figure, and it builds no second context.
    mtp = model.is_speculative and model.engine != engines.GUFO
    return base + (MTP_OVERHEAD_GB if mtp else 0.0)


def _vision_resident_gb(model: LocalModel) -> float:
    """The CLIP attention buffer a vision model reaches once it has encoded a full-resolution
    image, and then holds until unload (there is no shrink path — see vision_attn_buffer_gb).

    In `footprint_gb` rather than only in the load estimate because it is PERSISTENT: the
    earlier code had this backwards, reserving it for the load and hiding it from the eviction
    budget, which is the arrangement that lets a box drift into trouble after the load
    succeeded. Nothing for a text-only entry, nor on Gufo, whose image rows are allocated per
    image from the pool's shared cap (GUFO_ENGINE_PLAN P2) and whose projector weights are in
    `size_gb`."""
    if model.engine == engines.GUFO:
        return 0.0
    return vision_attn_buffer_gb() if model.mmproj_include else 0.0


def load_footprint_gb(
    model: LocalModel,
    window: int | None = None,
    *,
    slots: int | None = None,
    kv_type: str | None = None,
) -> float:
    """Device memory to have free before loading `model`, in GiB.

    Weights + KV at the window it will actually be SERVED at + runtime overhead, and for a
    vision model the CLIP attention buffer at its LOAD-TIME warmup size rather than its
    eventual peak. The standard engine's llama.cpp warms the projector at a capped 46x46 = 2116
    image tokens (`set_warmup_n_tokens`), and the full-resolution buffer only materializes on
    the first real image — which may be much later, or never. Reserving the peak here would
    refuse loads that are genuinely safe; the peak is the eviction budget's problem
    (`footprint_gb`), which is where it now lives. The Flash engine's pin (#33377) warms at the
    ceiling the renderer passes, so its load books the full buffer.

    `window` and `slots` are the OPERATOR-RESOLVED values (Settings → LLM per-model overrides),
    the same pair the gateway config generator writes as `-c` / `-np` and the same pair the
    eviction budget sizes with. They default to the catalog's own window and one slot, which is
    what an unconfigured box serves.

    Passing them is not optional in practice. This function took no window at all until a
    measurement caught it: the abliterated 27B is served at `-c 262144` against a catalog
    default of 32768, so the pre-flight reserved 20.29 GB for a load that measured 36.92 GB —
    1.8x light, on the one code path whose stated job is refusing a load rather than freezing
    the host. KV is linear in the window, so any override at all moves this number.

    `kv_type` prices a K/V cache type other than the saved one, for an entry that offers a
    choice; None prices the type it is served with.

    Kept distinct from `footprint_gb` because the two answer different questions, but note the
    difference is now much smaller than the old code assumed — and pointed the other way."""
    served_window = model.default_window if window is None else window
    n_slots = _slots_or_default(model, slots)
    total = (
        resident_weights_gb(model, None)
        + _kv_gb(model, served_window, n_slots, kv_type)
        + _runtime_overhead_gb(model)
    )
    if model.mmproj_include and model.engine != engines.GUFO:
        warmup = (
            VISION_MAX_IMAGE_TOKENS
            if model.engine == engines.FLASH_NEXT
            else _VISION_WARMUP_IMAGE_TOKENS
        )
        total += vision_attn_buffer_gb(warmup)
    return round(total, 2)


def declared_gb(
    model: LocalModel, window: int, *, disk_gb: float | None = None, slots: int | None = None
) -> tuple[float, float]:
    """The reservation ledger's two columns for one instance: (host_gb, device_gb).

    THE ONE PLACE A DECLARATION IS COMPUTED. The ledger charges a row at intent and holds that
    charge, unchanged, for the instance's whole life — so this number is not an estimate the
    system revisits, it is the promise the box is then protected by. Derived here rather than at
    the call sites because a second derivation is a second answer, and eight uncoordinated
    memory budgets is the state this work exists to end.

    THE SPLIT IS REAL EVEN THOUGH THE POOL IS ONE. On Strix Halo the iGPU draws GTT from system
    RAM, so every device byte is also a host byte — device is a SUBSET of host, never a second
    pool to add on. What distinguishes them is what is host-ONLY: today that is the context
    checkpoints (`common_prompt_checkpoint` holds `std::vector<uint8_t>`, CONFIRMED on the box —
    raising the count from 2 to 16 left GTT unchanged to the centibyte), plus `--cache-ram`,
    which is carried in the sum but currently contributes NOTHING because `CACHE_RAM_GB` is 0.0
    — it is here so that flipping the serving flag moves this number with it, not because it is
    doing work today. Those cost host RAM and add nothing to the GTT cap pressure that is this
    box's documented hang mode, so charging them to the device column would refuse loads that
    are safe, and charging them to neither is how the host ran out while GTT looked
    comfortable.

    The vision attention buffer is counted at its RESIDENT size, not the load-time warmup size
    `load_footprint_gb` uses. That difference is deliberate and points the other way from the
    usual: a pre-flight asks "what will be allocated in the next three minutes", where the
    warmup cap is right; a reservation asks "what will this instance be holding for its whole
    life", and `ggml_gallocr_reserve_n_impl` only ever grows the allocation — a smaller later
    image releases nothing. Declaring the warmup figure would silently under-reserve every
    vision model from its first real image onward."""
    slots = _slots_or_default(model, slots)
    device = (
        resident_weights_gb(model, disk_gb)
        + _kv_gb(model, window, slots)
        + _runtime_overhead_gb(model)
        + _vision_resident_gb(model)
    )
    checkpoints = 0.0 if _lazy_checkpoints(model) else _checkpoints_gb(model, slots)
    host_only = checkpoints + CACHE_RAM_GB + engine_cache_host_gb(model)
    return round(device + host_only, 2), round(device, 2)


def _lazy_checkpoints(model: LocalModel) -> bool:
    """Whether a load's admission charge leaves the context checkpoints out.

    Only for a pooled model. Checkpoints are host RAM allocated lazily — a slot makes one only
    after it has seen `CHECKPOINT_MIN_STEP`-spaced prompt growth, and most of Flash-Next's eight
    slots hold short prompts — so charging all 64 at intent (7 GiB) refused a switch onto a box
    that fits the model with room to spare. They stay in `footprint_gb` (eviction and the meter
    count them once they can exist), and once allocated they show in the measured free memory
    that every later admission takes the minimum against (`admission._available_gb`). The
    gap is a load's own growth after admission, bounded at the 7 GiB this leaves out. Every
    standard entry keeps the old charge, byte for byte."""
    return model.kv_pool is not None


def recommended_ids() -> tuple[str, ...]:
    """The default-enabled set the install prompt offers first."""
    return tuple(m.id for m in CATALOG if m.recommended)


def live_pick(*picks: str) -> str:
    """The first non-empty pick that is not a retired id, else "".

    A model pick outlives the catalog cut that retired it — in stored settings and in a box
    `.env` (update-inner.sh only appends a missing key) — and no install path can bring it
    back, so it must fall through to the next choice rather than fail every call."""
    return next((p for p in picks if p and p not in RETIRED_IDS), "")


def retired_ids() -> tuple[str, ...]:
    """Decommissioned model ids the sync must force-uninstall + prune on the next update
    (RETIRED_IDS). These are no longer in CATALOG, so they can never be re-selected — the
    list only drives the removal of weights left on a box from before they were retired."""
    return RETIRED_IDS


def with_bases(ids: Sequence[str]) -> list[str]:
    """`ids` with each entry's `weights_from` base added just before it (installing an entry
    installs its base, and the base is kept while the entry is), order kept, no repeats."""
    out: list[str] = []
    for i in ids:
        model = _BY_ID.get(i)
        for want in ((model.weights_from,) if model and model.weights_from else ()) + (i,):
            if want not in out:
                out.append(want)
    return out


def served_folders(model: LocalModel) -> tuple[str, ...]:
    """The model folders `model` serves files from: its own, then its `weights_from` base's
    (Gufo reads the base's Q8 engram from the SSD on every token). Every page-cache drop site
    resolves an entry's folders through this, so a base is never treated as idle while an
    entry that serves from it is up."""
    return (model.id, model.weights_from) if model.weights_from else (model.id,)


def linked_bases(model_ids: Iterable[str]) -> set[str]:
    """The `weights_from` bases of the given entries: folders in use while those entries are."""
    return {m.weights_from for i in model_ids if (m := _BY_ID.get(i)) and m.weights_from}


def kept_engram_glob(model: LocalModel) -> str:
    """The file in `model`'s own folder whose page cache is Gufo's working set while it serves
    (the n-gram table read from the SSD on every token), or "" when its own folder holds none."""
    return model.engram_include or (model.ngram_table_include if model.is_overlay else "")


def own_size_gb(model: LocalModel) -> float:
    """GiB `model`'s install downloads into its own folder."""
    return model.own_size_gb or model.size_gb


def selected(ids: Sequence[str]) -> tuple[LocalModel, ...]:
    """Catalog entries for the given ids, in catalog order; unknown ids dropped."""
    wanted = set(ids)
    return tuple(m for m in CATALOG if m.id in wanted)


def jcode_models(
    local_llm_enabled: bool,
    local_models: Sequence[str],
    engine: engines.Engine = engines.STANDARD,
) -> tuple[LocalModel, ...]:
    """Installed, tool-capable local models — the set code mode (jcode) can run, in catalog
    order. The single source of truth for three consumers that must agree: the jcode model
    dropdown (llm_settings), the sandbox's grok `/model` list, and the residency-aware jcode
    proxy's allow-list (api.jcode_llm). jcode is a tool-using agent, so non-tool models are
    excluded; empty when local hosting is off (nothing installed to serve).

    Only `engine`'s models: the other engine's gateway is down, so offering one of its models
    would offer a load that cannot be served (FLASH_NEXT_ENGINE_PLAN §4). On the Pooled engine,
    only the model it serves (`_engine_roster`)."""
    installed = set(local_models)
    return _engine_roster(
        tuple(
            m
            for m in CATALOG
            if local_llm_enabled
            and m.id in installed
            and m.supports_tools
            and engines.parse(m.engine) == engine
        ),
        engine,
    )


def _engine_roster(
    models: tuple[LocalModel, ...], engine: engines.Engine
) -> tuple[LocalModel, ...]:
    """`models` as the engine actually serves them: everything on a roster engine, and only the
    selected model on the Pooled engine, whose config names that one alone."""
    sole = sole_model(engine)
    if sole is None:
        return models
    return tuple(m for m in models if m.id == sole.id)


def growbot_models(
    local_llm_enabled: bool,
    local_models: Sequence[str],
    engine: engines.Engine = engines.STANDARD,
) -> tuple[LocalModel, ...]:
    """Installed local models of `engine` — the set the GrowBot creature may think on, and the
    allow-list of its proxy (api.growbot_llm). A chat with no tools, so unlike `jcode_models`
    no tool support is required; `supports_vision` says which can see the camera."""
    installed = set(local_models)
    return _engine_roster(
        tuple(
            m
            for m in CATALOG
            if local_llm_enabled and m.id in installed and engines.parse(m.engine) == engine
        ),
        engine,
    )


def _manifest(ids: Sequence[str]) -> str:
    """JSON download manifest for the setup script (one object per model)."""
    models = selected(ids) if ids else CATALOG
    return json.dumps([asdict(m) for m in models], indent=2)


if __name__ == "__main__":  # scripts/local-llm-setup.sh and the model sync read this
    if sys.argv[1:2] == ["--with-bases"]:
        print(" ".join(with_bases(sys.argv[2:])))
    else:
        print(_manifest(sys.argv[1:]))
