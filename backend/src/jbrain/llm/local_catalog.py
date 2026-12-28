"""Curated catalog of self-hostable local models.

The single source of truth for the OPT-IN local-hosting feature: it names the
models we support running on-box (on the Gufo engine, the only one left — owner,
2026-12-21), maps each to a `local:<model>` router spec, and records the
provisioning facts the setup script needs to download the right GGUF weights.
One entry, `qwen4-35b-a3b-q8e`, is a weights base that is never served. Tuned
for an AMD Strix Halo class box (large unified memory, ~256 GB/s bandwidth)
where MoE / small-dense models with a small active-param set are the only ones
that run at interactive speed.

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

# Everything a load pins that is neither weights nor KV, for this model family:
#   ~0.14 GiB  Gated DeltaNet recurrent state across the 48 linear-attention layers (f32,
#              constant — it does not grow with context)
#   ~0.40 GiB  compute + output buffers at the served `-ub`
# The first two apply to every entry and were simply missing: weights + KV alone predicted
# 16.4 GiB for the MTP entry against ~19.5 GiB measured on-box, and this is half of that gap.
RUNTIME_OVERHEAD_GB = 0.55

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

# The image-token ceiling for the Qwen3-VL projector family, which Flash-Next and Qwen4 use: the
# worst case one picture is charged against a slot's cap. A lower ceiling would cost grounding
# accuracy on small text.
VISION_MAX_IMAGE_TOKENS = 4096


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
    # Which on-box engine serves this model (jbrain.llm.engine): Gufo, the only one.
    engine: str = engines.GUFO
    # False for a weights base that is never served on its own (`qwen4-35b-a3b-q8e`): it is
    # installed and removed with the entries that read it (`weights_from`), and every reader
    # that lists, renders, routes or offers a model skips it (`listed`).
    serves: bool = True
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
    # GiB of host RAM the engine may keep prepared pictures in, beside `cache_ram_gb`.
    picture_cache_gb: float = 0.0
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
        and speculative decoding verifies every draft against the target, so a restored
        prefix can cost draft acceptance for a few tokens but never correctness."""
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


# Qwen3.8's hybrid sampling split: non-thinking temp 0.7 / top_p 0.8 / presence_penalty 1.5;
# thinking temp 1.0 / top_p 0.95. Qwen4 and Flash-Next share it.
_QWEN_SAMPLING = Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5)
_QWEN_SAMPLING_THINKING = Sampling(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0)

# Qwen4-35B-A3B's Unsloth GGUFs, pinned to the HF commit they were picked at: a day-old repo is
# re-uploaded as llama.cpp fixes land. 400b9113 is Unsloth's official MTP update (2026-12-07):
# only shard 1's MTP layer changed, so a box holding the first pin is grafted in place
# (deploy/mtpgraft) rather than re-downloaded.
_QWEN4_HF_REVISION = "400b9113d44de8dfb8541a690aebbeaf8f597d3b"
_QWEN4_MTP_GRAFT_FROM = "85a51187d937d87d799be9a10fa30732ee31432c"

# Order is the order the settings screen and install prompt present them.
CATALOG: tuple[LocalModel, ...] = (
    # The Q4 weights with the Q8_0 engram table in place of the shipped IQ4_NL one (owner,
    # 2026-12-05): Unsloth measures mean KLD 0.0375 -> 0.0352 on UD-Q4_K_XL, ~6%, and BF16 no
    # better than Q8_0. A WEIGHTS BASE, never served (`serves=False`): its Pooled engine is
    # retired (owner, 2026-12-21, Gufo-only), and Gufo's Qwen4 Q4 entry reads shard 1 and this
    # Q8_0 engram from its folder (`weights_from`). `with_bases` / `linked_bases` install and
    # keep it with the Gufo entry; `orphaned_bases` retires it once nothing reads it.
    # GiB: shard 1 24.72 GB + the Q8_0 engram 21.76 GB + the 0.90 GB projector = 47.38 GB.
    LocalModel(
        id="qwen4-35b-a3b-q8e",
        label="Qwen4 35B-A3B · Q8 engram weights (read by Gufo's Qwen4)",
        served_model="qwen4-35b-a3b-q8e",
        tiers=(),
        supports_vision=False,
        supports_tools=False,
        recommended=False,
        serves=False,
        hf_repo="unsloth/Qwen4-35B-A3B-GGUF",
        hf_revision=_QWEN4_HF_REVISION,
        mtp_graft_from=_QWEN4_MTP_GRAFT_FROM,
        gguf_include="*UD-Q4_K_XL*-00001-of-00002.gguf",
        ple_include="*engram-Q8_0.gguf_file",
        # Exact name: the repo also ships mmproj-BF16 and -F32, which a glob would pull too.
        mmproj_include="mmproj-F16.gguf",
        quant="UD-Q4_K_XL",
        variant="Q8 engram",
        size_gb=44.1,
        note="The Qwen4 35B-A3B Q4 shard and Q8_0 engram table that Gufo's Qwen4 (Q8 engram) "
        "reads. Not served on its own; installed and removed with that model. ~44 GiB on disk.",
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
# What patch 0013 lets Gufo's qwen4exp runner (this shape and Flash-Next's) keep of a long
# chat's prepared pictures (`ImageCache::kLongContextCapacityBytes`). It fills only as chats
# carry pictures, but the ledger charges a resident engine for what it can reach.
_GUFO_PICTURE_CACHE_GB = 1.0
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
CATALOG = CATALOG + (
    LocalModel(
        id=GUFO_QWEN4_ID,
        label="Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)",
        served_model=GUFO_QWEN4_ID,
        sampling=_QWEN_SAMPLING,
        sampling_thinking=_QWEN_SAMPLING_THINKING,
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
        weights_from="qwen4-35b-a3b-q8e",
        own_size_gb=_GUFO_QWEN4_OWN_SIZE_GB,
        kv_gb_per_128k=_GUFO_QWEN4_KV_GB_PER_128K[GUFO_KV_Q8_0],
        kv_gb_per_128k_by_type=dict(_GUFO_QWEN4_KV_GB_PER_128K),
        default_kv_type=GUFO_KV_Q8_0,
        runtime_overhead_gb=_GUFO_QWEN4_RUNTIME_OVERHEAD_GB,
        cache_ram_gb=_GUFO_QWEN4_CACHE_RAM_GB,
        picture_cache_gb=_GUFO_PICTURE_CACHE_GB,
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

# Unsloth's Dynamic v3.5 re-upload of the same Q4 (2026-12-28), offered beside the qualified
# build so the owner can compare the two on the box before either replaces the other (owner,
# 2026-12-28). In UD-Q4_K_XL only shard 1 changed: the token embedding IQ4_NL -> Q8_0 and the
# output head Q6_K -> Q8_0, with the MTP layer kept. Shard 2, the Q8_0 engram and the projector
# are byte-identical across the two revisions. Gufo's lock still pins 400b9113, so this file is
# one its upstream has not run; its loader takes a Q8_0 embedding and head (the head through
# the Q8_0 planar and screened routes instead of the Q6_K ones).
#
# Both shards are its own, since a `weights_from` entry links only its base's missing shards and
# the base's shard 1 is the old one; the Q8_0 engram is read from q8e as Gufo's Q4 reads it.
# GiB: shard 1 23.37 + shard 2 10.73 + the BF16 projector 0.84 = 34.94 of its own, plus the
# 20.27 engram = 55.21 opened. Shard 2 and the engram are read from the files (31.0).
_QWEN4_V35_HF_REVISION = "b068eeccbecff93347583944ec4d42bca763b8ce"
GUFO_QWEN4_V35_ID = "qwen4-35b-a3b-v35-gufo"
CATALOG = CATALOG + (
    dataclasses.replace(
        _GUFO_QWEN4,
        id=GUFO_QWEN4_V35_ID,
        label="Qwen4 35B-A3B · Q8 engram · Unsloth v3.5 (Gufo engine)",
        served_model=GUFO_QWEN4_V35_ID,
        hf_revision=_QWEN4_V35_HF_REVISION,
        gguf_include="*UD-Q4_K_XL*.gguf",
        variant="Q8 engram, v3.5",
        size_gb=55.21,
        own_size_gb=34.94,
        note="Unsloth's Dynamic v3.5 re-upload of the Qwen4 Q4 (Dec 28), for comparing with the "
        "build above: a Q8 token embedding and output head, the same Q8 engram, pool and "
        "MTP. Uses q8e's engram and adds ~35 GiB of its own. Images and video.",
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
_GUFO_FLASH_NEXT = dataclasses.replace(
    _GUFO_QWEN4,
    id=GUFO_FLASH_NEXT_ID,
    label="Qwen3.8 Flash-Next · vision + reasoning (Gufo engine)",
    # Its disk tier waits on the owner: the Qwen4 entry's prefix store is what he asked for.
    cache_disk_gb=0.0,
    served_model=GUFO_FLASH_NEXT_ID,
    sampling=_QWEN_SAMPLING,
    sampling_thinking=_QWEN_SAMPLING_THINKING,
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
    picture_cache_gb=_GUFO_PICTURE_CACHE_GB,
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
# Gufo-only (owner, 2026-12-21): the standard gateway and the Pooled engine are retired, so their
# last models go — the two small Qwen3.5s (standard), Flash-Next's llama.cpp IQ4_XS build and
# the plain Qwen4 Q4 (Pooled). `qwen4-35b-a3b-q8e` stays: it is the Gufo Qwen4's weights base.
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
    "qwen3.5-0.8b",
    "qwen3.5-4b",
    "qwen3.8-flash-next",
    "qwen4-35b-a3b",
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


def self_caches(served_model: str) -> bool:
    """Whether `served_model` is a catalog model, served by Gufo, which keeps its own prompt
    cache (`gufo_cache`). A name outside the catalog is no model this box serves."""
    model = _BY_SERVED.get(served_model)
    return model is not None and model.serves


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


def engine_of(served_model: str) -> engines.Engine:
    """The engine that serves `served_model`: Gufo, for every name."""
    model = _BY_SERVED.get(served_model)
    return engines.parse(model.engine) if model is not None else engines.DEFAULT_ENGINE


# This process's installed catalog ids (LOCAL_MODELS), read once: a selection that is not
# installed is not what the engine serves — its config falls back to the first installed Gufo
# model (`served_gufo_model`), so the remap and every reader here must fall back the same way.
_installed: frozenset[str] | None = None


def set_installed(model_ids: Sequence[str] | None) -> None:
    """Pin the installed set (tests); None re-reads it from the settings on next use."""
    global _installed
    _installed = frozenset(model_ids) if model_ids is not None else None


def _installed_ids() -> frozenset[str]:
    global _installed
    if _installed is None:
        try:
            from jbrain.config import get_settings  # lazy: config is heavier than the catalog

            _installed = frozenset(get_settings().local_models)
        except Exception:  # noqa: BLE001 — no settings (a bare script): filter nothing
            _installed = frozenset()
    return _installed


def engine_models(engine: engines.Engine) -> tuple[LocalModel, ...]:
    """Every catalog entry `engine` can serve, in catalog order: never a weights base."""
    return tuple(m for m in CATALOG if m.serves and engines.parse(m.engine) == engine)


# Which model the Gufo engine serves, as this process last read it from the settings store
# (`set_gufo_selection`, refreshed beside the effective engine — `engine.ActiveEngine`). The
# engine holds one model at a time, so this is a process-wide fact like the effective engine,
# and the sync readers below (the remap, effort levels, the switch's smoke pick) must agree
# with the async refresh that set it (GUFO_ENGINE_PLAN G7). None, or an id that is not a Gufo
# entry, reads as the first Gufo entry (Qwen4 with the Q8 engram), the one every box served
# before the engine had a choice.
_gufo_selection: str | None = None


def set_gufo_selection(model_id: object) -> None:
    global _gufo_selection
    _gufo_selection = model_id if isinstance(model_id, str) and model_id else None


# Which Gufo build the engine runs (`engine.GUFO_BUILDS`), kept like `_gufo_selection`.
_gufo_build: engines.GufoBuild = engines.DEFAULT_GUFO_BUILD


def set_gufo_build(build: object) -> None:
    global _gufo_build
    _gufo_build = engines.parse_gufo_build(build)


def gufo_build() -> engines.GufoBuild:
    return _gufo_build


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
    """The one place that decides what the Gufo engine serves: the selected entry when it is
    installed, else its first installed entry in catalog order, else the selection as named
    (nothing installed, or the installed set unknown — empty). The rendered config, the remap
    and the switch all go through it, so a selection whose weights were uninstalled can never
    route calls to a name the config does not carry."""
    # None is this process's selection (the renders pass none and rely on the stamp).
    pick = _gufo_selection if selection is None else selection
    chosen = gufo_model(pick or "")
    if not installed or (chosen is not None and chosen.id in installed):
        return chosen
    for m in engine_models(engines.GUFO):
        if m.id in installed:
            return m
    return chosen


def sole_model(engine: engines.Engine = engines.DEFAULT_ENGINE) -> LocalModel | None:
    """The one model the engine serves for every local call (every local call remaps to it),
    chosen by the owner among its entries."""
    return gufo_model()


def load_blocked_reason(m: LocalModel, active: engines.Engine) -> str | None:
    """Why a Load of `m` cannot work, or None: a weights base, or a Gufo model other than the
    selected one (the engine's config names only that one)."""
    if not m.serves:
        return "A weights base that another model reads — load that model instead"
    sole = sole_model(active)
    if sole is not None and sole.id != m.id:
        return (
            f"The {engines.LABEL[active]} engine is serving {sole.label} — change its model "
            "to load this one"
        )
    return None


def remap_for_engine(served_model: str, active: engines.Engine) -> str | None:
    """The served name a local call for `served_model` must use while `active` serves: the
    engine's sole model, whatever was named. Another model's name (a stored pick, a GrowBot
    preference or a debug spec still naming a retired model, or the Gufo model not selected)
    goes to the one that is served: the engine's config names only it, so the name as given
    would evict and then fail to load. Stored picks are never rewritten; this is applied per
    call. None when nothing is installed to serve."""
    sole = sole_model(active)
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
        + _runtime_overhead_gb(model),
        2,
    )


def engine_cache_host_gb(model: LocalModel, gb: float | None = None) -> float:
    """Host GiB the engine's own caches pin: its prepared pictures, and its prompt cache's RAM
    budget (`gb` prices a size that is not saved), or with that off and a disk tier on, the
    capture backing Gufo keeps for disk writes."""
    ram = served_cache_ram_gb(model) if gb is None else gb
    if not ram and model.cache_disk_gb:
        ram = GUFO_DISK_CAPTURE_BACKING_GB
    return model.picture_cache_gb + ram


def _runtime_overhead_gb(model: LocalModel) -> float:
    """Everything a resident model pins that is neither weights nor KV: the recurrent state of
    any linear-attention layers, compute and output buffers, and the MTP draft context on a
    speculative entry. Small individually, but omitting all of them is what made the MTP
    entry's estimate 3 GiB light against the measurement."""
    # Gufo's MTP cache is in its per-token K/V figure, and it builds no second context.
    return (
        model.runtime_overhead_gb if model.runtime_overhead_gb is not None else RUNTIME_OVERHEAD_GB
    )


def load_footprint_gb(
    model: LocalModel,
    window: int | None = None,
    *,
    slots: int | None = None,
    kv_type: str | None = None,
) -> float:
    """Device memory to have free before loading `model`, in GiB.

    Weights + KV at the window it will actually be SERVED at + runtime overhead. Gufo
    allocates an image's rows per image from the pool's shared cap (GUFO_ENGINE_PLAN P2) and
    its projector weights are in `size_gb`, so vision adds no term of its own.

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
    comfortable."""
    slots = _slots_or_default(model, slots)
    device = (
        resident_weights_gb(model, disk_gb)
        + _kv_gb(model, window, slots)
        + _runtime_overhead_gb(model)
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


def listed(model: LocalModel) -> bool:
    """Whether the owner sees `model` as a model of its own: every entry that serves. A weights
    base (`qwen4-35b-a3b-q8e`) is installed and removed with the entries that read it
    (`with_bases`), never on its own."""
    return model.serves


def orphaned_bases(readers: Iterable[str]) -> tuple[str, ...]:
    """The hidden weights bases (not `listed`) that no entry in `readers` reads, in catalog order.

    A hidden base is installed and kept only with an entry that reads it (`with_bases`), and the
    owner cannot see it to remove it. One left with no reader — `qwen4-35b-a3b-q8e` on a box that
    ran it as the retired Pooled engine's Qwen4 and never installed Gufo's — is ~44 GiB nothing
    serves, so the model sync retires it like a `RETIRED_IDS` entry. `readers` is every id the
    sync could keep: installed or queued for install, less the uninstall queue."""
    read = linked_bases(readers)
    return tuple(m.id for m in CATALOG if not listed(m) and m.id not in read)


def selected(ids: Sequence[str]) -> tuple[LocalModel, ...]:
    """Catalog entries for the given ids, in catalog order; unknown ids dropped."""
    wanted = set(ids)
    return tuple(m for m in CATALOG if m.id in wanted)


def _engine_roster(
    models: tuple[LocalModel, ...], engine: engines.Engine
) -> tuple[LocalModel, ...]:
    """`models` as the engine actually serves them: only the selected model, since the engine's
    config names that one alone."""
    sole = sole_model(engine)
    if sole is None:
        return models
    return tuple(m for m in models if m.id == sole.id)


def growbot_models(
    local_llm_enabled: bool,
    local_models: Sequence[str],
    engine: engines.Engine = engines.DEFAULT_ENGINE,
) -> tuple[LocalModel, ...]:
    """Installed local models of `engine` — the set the GrowBot creature may think on, and the
    allow-list of its proxy (api.growbot_llm). A chat with no tools, so no tool
    support is required; `supports_vision` says which can see the camera."""
    installed = set(local_models)
    return _engine_roster(
        tuple(
            m
            for m in CATALOG
            if local_llm_enabled
            and m.id in installed
            and m.serves
            and engines.parse(m.engine) == engine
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
    elif sys.argv[1:2] == ["--orphaned-bases"]:
        print("orphaned-bases:" + " ".join(orphaned_bases(sys.argv[2:])))
    else:
        print(_manifest(sys.argv[1:]))
