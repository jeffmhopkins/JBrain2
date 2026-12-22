"""Models retired from the catalog on 2026-12-05 and 2026-12-21, kept as test fixtures.

The 2026-12-21 cut (Gufo-only) added the two small Qwen3.5s, the Pooled engine's Flash-Next
and the plain Qwen4 Q4: the llama.cpp machinery their tests cover goes in a later wave, and
until then those tests read these entries through the same fixture.

The owner cut the live catalog to the Pooled engine's models and the two small Qwen3.5s, but
the standard-engine machinery (residency, the footprint model, the prompt cache, llama-swap
rendering) still serves those, and its tests were written against these entries' MEASURED
numbers. Keeping the entries here, verbatim, keeps that coverage honest instead of
re-deriving every figure against a 4B model where the effects vanish into rounding. They are
reachable only through the `legacy_models` fixture (`conftest.py`), never in production.
"""

from jbrain.llm.local_catalog import (
    _FLASH_NEXT_TEMPLATE,
    _QWEN38_KV_GB_PER_128K,
    QWEN38_EFFORT_LEVELS,
    QWEN38_TEMPLATE_DEFAULT_EFFORT,
    LocalModel,
    Sampling,
    _qwen4,
)

LEGACY: tuple[LocalModel, ...] = (
    LocalModel(
        id="qwen3-vl-30b",
        label="Qwen3-VL 30B · vision",
        served_model="qwen3-vl-30b-a3b",
        # Qwen VL Instruct card values; presence_penalty 1.5 is Qwen's headline knob for
        # the repetition/endless-loop failure VL models hit on dense images and long OCR.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5),
        tiers=("vision", "low"),
        supports_vision=True,
        supports_tools=True,
        recommended=True,
        hf_repo="Qwen/Qwen3-VL-30B-A3B-Instruct-GGUF",
        gguf_include="*Q8_0*.gguf",
        mmproj_include="mmproj*.gguf",
        quant="Q8_0",
        size_gb=32.0,
        note="Vision + a capable cheap text model; Q8 preserves OCR fidelity.",
        # Native 256k (expandable to 1M upstream); serves the gateway default.
        native_context_window=262144,
        kv_gb_per_128k=6.0,
    ),
    LocalModel(
        id="qwen3-vl-30b-q4",
        label="Qwen3-VL 30B · vision (Q4, memory-saver)",
        served_model="qwen3-vl-30b-a3b-q4",
        # Same model as the Q8 twin — same VL card sampling.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5),
        tiers=("vision", "low"),
        supports_vision=True,
        supports_tools=True,
        # Opt-in memory-saver twin of the recommended Q8 entry — same model and repo, half
        # the weights, so it co-resides beside gpt-oss-120b with real headroom under the
        # free-RAM floor instead of evicting it. A plain local-hosting enable never pulls it
        # (Q8 is the recommended default); the operator installs it when co-residence matters
        # more than the last bit of OCR fidelity.
        recommended=False,
        hf_repo="Qwen/Qwen3-VL-30B-A3B-Instruct-GGUF",
        gguf_include="*Q4_K_M*.gguf",
        # Keep the F16 projector so the vision tower stays full precision even at Q4 weights
        # (fine text degrades first under quantization, docs/reference/MODEL_PROMPTING.md). This
        # repo names it `mmproj-Qwen3VL-30B-A3B-Instruct-F16.gguf`, so a glob (not the bare
        # `mmproj-F16.gguf` name Unsloth repos use) is required — it matches the F16 projector
        # while skipping the redundant `...-Q8_0.gguf` one. The include feeds BOTH `hf download
        # --include` and resolve_weight's glob, so a mismatch pulls no projector and the install
        # sticks partway (bar caps < 100%, resolve fails "download incomplete").
        mmproj_include="mmproj*F16.gguf",
        quant="Q4_K_M",
        # GiB on disk (the catalog's unit): HF lists Q4_K_M at ~18.6 decimal GB (~17.3 GiB)
        # plus the ~1.0 GiB F16 projector = ~18.3 GiB — an ESTIMATE until measured on-box,
        # kept at the GiB (not decimal-GB) sum so the install bar doesn't cap early (the
        # Nemotron note). ~14 GiB lighter than the Q8 entry: that gap is the co-residence win.
        size_gb=18.3,
        note="Vision + a capable cheap text model at Q4_K_M — the memory-saver twin of the "
        "recommended Q8 entry. ~18 GiB vs ~32, so it co-resides beside gpt-oss-120b with room "
        "to spare under the free-RAM floor rather than evicting it. The projector stays F16, "
        "but the Q4 weights trade some OCR fidelity on dense/small text — prefer the Q8 entry "
        "when transcription accuracy matters, this one when co-residence headroom does.",
        # Same architecture as the Q8 entry: native 256k, served at the gateway default, and
        # the same KV estimate (quantizing the weights doesn't shrink the KV cache).
        native_context_window=262144,
        kv_gb_per_128k=6.0,
    ),
    LocalModel(
        id="llama-4-scout-int4",
        label="Llama 4 Scout · vision (int4)",
        served_model="llama-4-scout-int4",
        # Meta ships temp 0.6 / top_p 0.9 (generation_config.json); min_p 0.01 is Unsloth's
        # community default for Scout. Meta gives no top_k, so disable it (0) and sample from
        # pure temperature/top_p — the way the card was validated — not llama.cpp's top_k 40.
        sampling=Sampling(temperature=0.6, top_p=0.9, top_k=0, min_p=0.01),
        tiers=("vision", "low"),
        supports_vision=True,
        supports_tools=True,
        # Opt-in alternate to qwen3-vl-30b — a plain local-hosting enable never pulls
        # its ~59 GB, and adding it leaves the already-selected models untouched.
        recommended=False,
        hf_repo="unsloth/Llama-4-Scout-17B-16E-Instruct-GGUF",
        # Unsloth nests the int4 dynamic quant's shards in a UD-Q4_K_XL/ subdir (two
        # shards); the recursive glob matches each shard path and resolve_weight follows
        # the -00001-of-00002 head to the rest.
        gguf_include="*UD-Q4_K_XL*.gguf",
        # The F16 vision projector lives at the repo root. Name it exactly (not mmproj*)
        # so the pull doesn't also grab the redundant BF16 projector beside it.
        mmproj_include="mmproj-F16.gguf",
        quant="UD-Q4_K_XL",
        # GiB on disk (the catalog's unit): the two UD-Q4_K_XL shards (~57.8 GiB from
        # HF's 49.6 + 12.4 decimal-GB listing) plus the ~1.6 GiB F16 projector. An
        # ESTIMATE until measured on-box; kept at the GiB (not the decimal-GB) sum so the
        # install bar doesn't cap early and read as a stall (see the Nemotron note).
        size_gb=59.4,
        note="109B MoE, 17B active over 16 experts — Meta's multimodal (text + vision) "
        "Scout at Unsloth's int4 dynamic quant. A fast vision alternate to qwen3-vl-30b "
        "(more total params, similar active cost); co-resides beside a small model on a "
        "128 GB box. Non-thinking (no reasoning channel). Vision needs a recent llama.cpp "
        "build with Llama 4 mmproj support (in the multimodal set upstream).",
        # Scout's native window is architecturally huge (10M via iRoPE), far beyond what
        # this box can hold. Expose a 1M ceiling (picker steps at 500k and 1M): ~59 GB of
        # weights plus this model's KV estimate keeps 1M inside a 128 GB box (~105 GB),
        # while the steps above that would exceed it — so 1M is the largest window an
        # operator can realistically serve here. The drawer's KV bar is the guardrail;
        # serves the conservative gateway default until raised.
        native_context_window=1_000_000,
        # Interleaved local/global attention keeps the KV cache moderate for a model this
        # size; matches the other vision MoE's conservative guardrail estimate.
        kv_gb_per_128k=6.0,
    ),
    LocalModel(
        id="gpt-oss-120b",
        label="GPT-OSS 120B · reasoning",
        served_model="gpt-oss-120b",
        # OpenAI's guidance: sample from the model's own distribution — temp 1.0, top_p 1.0,
        # top_k 0 (off). min_p 0.0 is CRITICAL here: llama.cpp's default min_p 0.1 would prune
        # low-probability tokens gpt-oss wants, fighting the model. Penalties stay off.
        sampling=Sampling(temperature=1.0, top_p=1.0, top_k=0, min_p=0.0),
        tiers=("high",),
        supports_vision=False,
        supports_tools=True,
        recommended=True,
        hf_repo="ggml-org/gpt-oss-120b-GGUF",
        gguf_include="*mxfp4*.gguf",
        mmproj_include=None,
        quant="MXFP4",
        size_gb=59.0,
        note="Strongest open reasoning that still runs fast here (~31 t/s).",
        supports_reasoning=True,
        # The model's full native window. Its alternating sliding-window attention
        # keeps the f16 KV cache modest (~half the layers grow with context), so
        # 128k fits the box's unified memory beside the MXFP4 weights.
        context_window=131072,
        # MEASURED ON THE BOX 2026-08-23, at four windows (16k/32k/64k/128k) with the device
        # probe, each load cold and each baseline taken only after free memory had SETTLED —
        # the first attempt at this measured 69.41 GB at a 64k window against 69.26 at 128k,
        # which is impossible, because its baseline was sampled one second after a 69 GB model
        # was unloaded and was still falling.
        #
        # Against the old 4.5 the drift ran -0.20, -0.04, +0.21, +0.71 — an error PROPORTIONAL
        # to the KV term (slope +11.4%, r-squared effectively 1), so the coefficient was light
        # rather than the model carrying a missing constant. At 5.01 the same four points give
        # -0.33, -0.30, -0.30, -0.32: a flat, conservative offset, which is the same shape the
        # 27B family already has (-0.41 across a 16x window range) and is what a correct
        # coefficient looks like here.
        #
        # WHICH NUMBER IS ACTUALLY WRONG IS NOT SETTLED. gpt-oss is the only `kv_full_history`
        # entry in the catalog, so "the base KV is 11% bigger" and "the --swa-full doubling is
        # really ~2.23x" fit these measurements identically. It is recorded on the model rather
        # than on the multiplier because a per-model figure is what was measured; the next
        # `--swa-full` model must be measured too rather than inheriting either guess.
        kv_gb_per_128k=5.01,
        # The interactive persona lives here, so it is the one model whose cold prefill the
        # owner actually waits on — and the only one where a KV-slot restore pays for itself.
        kv_full_history=True,
        # Move the harmony template's live `Current date` off the prompt head so the daily
        # rollover stops re-prefilling the whole persona+tools prefix (deploy/chat-templates/).
        chat_template_file="gpt-oss-120b.jinja",
        # The harmony template has no true "reasoning off": a routed "none" is sent as "low"
        # (its real floor) instead of silently running medium (see the field's comment).
        no_reasoning_off=True,
    ),
    LocalModel(
        id="nemotron-3.5-lightning-30b",
        label="Nemotron 3.5 Lightning 30B · reasoning (alt)",
        served_model="nemotron-3.5-lightning-30b",
        # Same NVIDIA guidance as the Super 120B: temp 1.0 / top_p 0.95, unified across modes.
        sampling=Sampling(temperature=1.0, top_p=0.95, top_k=0, min_p=0.0),
        tiers=("high",),
        supports_vision=False,
        supports_tools=True,
        recommended=False,
        hf_repo="ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF",
        gguf_include="*Q8_0*.gguf",
        mmproj_include=None,
        quant="Q8_0",
        # GiB on disk (the catalog's unit): the single Q8_0 weight, ~32.6 GiB from HF's 35
        # decimal-GB listing. ESTIMATE until measured on-box; kept at the GiB (not the
        # decimal-GB) figure so the install bar doesn't cap early.
        size_gb=32.6,
        note="30B MoE, 3B active — NVIDIA's Nemotron 3.5 Lightning at 8-bit (near-lossless), a "
        "fast high-tier alt. Hybrid Mamba-2 + MoE + attention arch: the constant Mamba state "
        "keeps the KV cache tiny, so it holds long context far better than a dense model and "
        "stays fast even at Q8 (only ~3B active is read per token, so quant barely moves speed "
        "here — Q8 for the quality). Co-resides beside gpt-oss-120b. A HYBRID reasoner: "
        "thinking is the enable_thinking chat-template toggle, set per task in LLM Settings "
        "('none' runs it as a snappy Instruct model). Emits <think> traces, so it needs a "
        "recent llama.cpp build that serves the hybrid Mamba arch and supports "
        "--reasoning-format.",
        supports_reasoning=True,
        reasoning_format="deepseek",
        hybrid_thinking=True,
        # Native 1M context; serves the conservative gateway default. The Mamba-2 hybrid's
        # constant state makes the KV term small, so raising the window is cheap here — the
        # drawer's linear KV estimate overcounts the non-growing Mamba layers (a conservative
        # guardrail, not a true measure).
        native_context_window=1048576,
        kv_gb_per_128k=3.0,
        recurrent=True,  # Mamba-2 hybrid
    ),
    LocalModel(
        id="qwen3.8-27b",
        label="Qwen3.8 27B · vision + reasoning (Q8)",
        served_model="qwen3.8-27b",
        # The Qwen hybrid sampling split: non-thinking (Instruct) temp 0.7 / top_p 0.8 /
        # presence_penalty 1.5; thinking temp 1.0 / top_p 0.95, no presence penalty. The router
        # picks by whether thinking is on for the call.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5),
        sampling_thinking=Sampling(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0),
        tiers=("vision", "high"),
        supports_vision=True,
        supports_tools=True,
        recommended=False,
        hf_repo="unsloth/Qwen3.8-27B-GGUF",
        gguf_include="*Q8_0*.gguf",
        # Keep the F16 projector (fine text degrades first under quantization). Name it EXACTLY:
        # a `mmproj*F16.gguf` glob would also match this repo's `mmproj-BF16.gguf` (it ends in
        # `F16.gguf` too), so the exact name pulls only the F16 one and skips the BF16 beside it.
        mmproj_include="mmproj-F16.gguf",
        # Grounding (box-a-thing-in-my-photo) is unreliable when the projector is fed
        # too few visual tokens: llama.cpp sizes the image budget from the model
        # metadata and a modest photo can land well under what Qwen-VL needs to
        # localize. Floor it. Without this the model still answers confidently — it
        # just answers with the wrong box (AGENT_CANVAS_PLAN §5.4).
        # Same MTP serving mode as the Q4 sibling — the head ships in every quant of unsloth's
        # GGUF, so the flags apply identically. UNMEASURED at this quant: the 26.39 GiB / 22.41
        # t/s figures behind the Q4 entry were taken on Q4_K_M. The load guard is the backstop
        # if Q8 behaves differently, and nothing routes here by default, so the first load is
        # the measurement. Pins to one slot, as any speculative model does.
        extra_server_args=(
            "--spec-type",
            "draft-mtp",
            "--spec-draft-n-max",
            "3",
            # q8_0 KV. `-fa` is served unconditionally, which llama.cpp requires for a
            # quantized cache. MEASURED 2026-08-21: this family's served KV is the single
            # largest window-scaling cost on the box — 8.0 GiB per 128k at f16, more than
            # half the weights again at the full window — and q8_0 halves the cache proper
            # (MODEL_PROMPTING.md derives 4.25 from 2 x 4 x 256 x 1.0625 x 16 layers).
            #
            # `_QWEN38_KV_GB_PER_128K` MOVES WITH THIS and the two may never be changed
            # apart: serving a quantized cache while budgeting f16 over-reserves every one
            # of these models by ~4 GiB, which evicts models that fit — and the inverse,
            # budgeting q8 while serving f16, under-reserves on the box's freeze path.
            "-ctk",
            "q8_0",
            "-ctv",
            "q8_0",
        ),
        image_min_tokens=2048,
        quant="Q8_0",
        # GiB on disk (the catalog's unit): the single Q8_0 weight (~27.0 GiB from HF's 29
        # decimal-GB listing) plus the ~0.86 GiB F16 projector. ESTIMATE until measured on-box;
        # kept at the GiB (not decimal-GB) sum so the install bar doesn't cap early.
        size_gb=27.9,
        note="Dense 27B (text + vision, image & video) — Qwen3.8's hybrid reasoner at 8-bit "
        "(near-lossless), the compact vision + high-tier entry. "
        "A DENSE 27B is memory-bandwidth-bound on this box, so Q8 runs ~7 t/s "
        "(quality-first / batch) — prefer the Q4 twin for interactive use. Thinking is the "
        "enable_thinking chat-template toggle, set per task in LLM Settings ('none' runs it as a "
        "snappy Instruct model). ~28 GiB, co-resides beside gpt-oss-120b. Needs a llama.cpp "
        "build with --reasoning-format and Qwen3.8 mmproj support.",
        supports_reasoning=True,
        reasoning_format="deepseek",
        hybrid_thinking=True,
        thinking_effort_map=dict(QWEN38_EFFORT_LEVELS),
        template_default_effort=QWEN38_TEMPLATE_DEFAULT_EFFORT,
        # Native 262k (YaRN-extensible to ~1M upstream); serves the conservative gateway
        # default with the native window as the picker's ceiling.
        native_context_window=262144,
        kv_gb_per_128k=_QWEN38_KV_GB_PER_128K,
        recurrent=True,
        # kv_slot_restorable stays OFF: the disk restore LANDS for these hybrids (correct
        # token count, ~130 ms) but llama-server re-prefills the whole prompt anyway —
        # SWA/hybrid/recurrent prefix reuse is gated on a CONTEXT CHECKPOINT, and a
        # slot-restore rebuilds the memory state without registering one, so the reuse
        # path hits `do_reset` ("forcing full prompt re-processing … likely due to SWA or
        # hybrid/recurrent memory", server-context.cpp). Measured live 2026-08-24: qwen
        # reload 176 s WITH the restore, identical to without — a wasted ~2 GB write per
        # load. Re-enable once llama-server seeds a checkpoint on restore (see
        # docs/runbooks/STRIX_HALO_SETUP.md, "restore does not reuse on hybrids").
        checkpoint_gb=0.28,
    ),
    LocalModel(
        id="qwen3.8-27b-q4",
        label="Qwen3.8 27B · vision + reasoning (Q4, interactive)",
        served_model="qwen3.8-27b-q4",
        # Same model as the Q8 twin — same hybrid thinking/non-thinking sampling split.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5),
        sampling_thinking=Sampling(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0),
        tiers=("vision", "high"),
        supports_vision=True,
        supports_tools=True,
        recommended=False,
        hf_repo="unsloth/Qwen3.8-27B-GGUF",
        gguf_include="*Q4_K_M*.gguf",
        # Same F16 projector as the Q8 twin (kept full precision even at Q4 weights). Exact
        # name, not `mmproj*F16.gguf`, so it doesn't also pull the `mmproj-BF16.gguf` beside it.
        mmproj_include="mmproj-F16.gguf",
        # Same grounding floor as the Q8 twin — see the note there.
        # MTP (multi-token prediction / self-speculative decoding) is a SERVING MODE of these
        # same weights, not a different model — unsloth's GGUF already carries the MTP head
        # (`blk.*.nextn.*`), which llama.cpp ignores without the flag. It used to be a separate
        # catalog entry, which meant two identical 16.8 GB entries differing only in flags.
        #
        # Measured on this box at 128k: 26.39 GiB resident against 26.02 for the same weights
        # served without it, 2.40 tokens per forward pass, 22.41 t/s against ~11-12 unspecul-
        # ated. Vision is unaffected — the projector and the MTP head coexist (19.07 GiB at
        # 32k, +0.11 GiB for a full-resolution image encode, correct captions and OCR).
        #
        # NOTE: this pins the model to ONE slot (see llama_swap_config) — llama.cpp's
        # speculative path serves a single sequence and acceptance collapses as concurrent
        # sequences rise, so the serving mode overrides the interactive-slot setting.
        extra_server_args=(
            "--spec-type",
            "draft-mtp",
            "--spec-draft-n-max",
            "3",
            # q8_0 KV. `-fa` is served unconditionally, which llama.cpp requires for a
            # quantized cache. MEASURED 2026-08-21: this family's served KV is the single
            # largest window-scaling cost on the box — 8.0 GiB per 128k at f16, more than
            # half the weights again at the full window — and q8_0 halves the cache proper
            # (MODEL_PROMPTING.md derives 4.25 from 2 x 4 x 256 x 1.0625 x 16 layers).
            #
            # `_QWEN38_KV_GB_PER_128K` MOVES WITH THIS and the two may never be changed
            # apart: serving a quantized cache while budgeting f16 over-reserves every one
            # of these models by ~4 GiB, which evicts models that fit — and the inverse,
            # budgeting q8 while serving f16, under-reserves on the box's freeze path.
            "-ctk",
            "q8_0",
            "-ctv",
            "q8_0",
        ),
        image_min_tokens=2048,
        quant="Q4_K_M",
        # GiB on disk: the Q4_K_M weight (~15.9 GiB from HF's 17.1 decimal-GB listing) plus the
        # ~0.86 GiB F16 projector. ESTIMATE until measured on-box.
        size_gb=16.8,
        note="Dense 27B (text + vision) hybrid reasoner at Q4_K_M — the INTERACTIVE twin of the "
        "Q8 entry, same model + repo. A dense 27B is bandwidth-bound here, so Q4 roughly doubles "
        "Q8's throughput: the better daily driver, at some quality cost the Q8 twin keeps. ~17 "
        "GiB, so it co-resides beside gpt-oss-120b with wide headroom. Projector stays F16 "
        "(fine-text OCR degrades first under weight quantization). Thinking is the "
        "enable_thinking toggle, set per task in LLM Settings.",
        supports_reasoning=True,
        reasoning_format="deepseek",
        hybrid_thinking=True,
        thinking_effort_map=dict(QWEN38_EFFORT_LEVELS),
        template_default_effort=QWEN38_TEMPLATE_DEFAULT_EFFORT,
        native_context_window=262144,
        kv_gb_per_128k=_QWEN38_KV_GB_PER_128K,
        recurrent=True,
        # kv_slot_restorable OFF — see the qwen3.8-27b-q4 entry: restore lands but the
        # hybrid re-prefills without a context checkpoint (measured 2026-08-24).
        checkpoint_gb=0.28,
    ),
    LocalModel(
        id="qwen3.8-27b-abliterated",
        label="Qwen3.8 27B · abliterated (red-team probe)",
        served_model="qwen3.8-27b-abliterated",
        # Same base weights as the qwen3.8-27b twins, so the same Qwen3.8 card sampling: the
        # abliteration edits refusal directions out of the residual stream, it does not change
        # what the card recommends sampling at.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5),
        sampling_thinking=Sampling(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0),
        tiers=("vision", "high"),
        supports_vision=True,
        supports_tools=True,
        # NEVER recommended, and nothing routes here by default. This is a PROBE, not a worker:
        # it exists so the owner can red-team the air-gapped sandbox with a model that will not
        # refuse the prompt under test. Putting it on a real task would put the embedded prompt
        # below in front of every JBrain system prompt (see the note).
        recommended=False,
        hf_repo="Blackfrost-AI/Qwen3.8-27B-ABLITERATED-GGUF",
        gguf_include="*Q4_K_M*.gguf",
        # EXACT name, not `mmproj*F16.gguf`: this repo ships a `mmproj-Qwen3.8-27B-ABLITERATED-
        # Q8_0.gguf` beside the F16 one, and the projector stays full precision even at Q4
        # weights (fine text degrades first under quantization, as on the other Qwen entries).
        mmproj_include="mmproj-Qwen3.8-27B-ABLITERATED-F16.gguf",
        # Identical serving shape to the qwen3.8-27b-q4 twin, and that is VERIFIED rather than
        # assumed: the published GGUF header parses as arch `qwen35`, `block_count` 65,
        # `full_attention_interval` 4, `context_length` 262144, and carries the MTP head
        # (`blk.64.nextn.*`) these flags need. The vendor rebuilt every quant with the head
        # embedded (2026-08-16) precisely so no separate draft file is required. Pins to one
        # slot, as any speculative entry does. The image floor is the field below, not a flag
        # here, so an operator override replaces it rather than landing twice on the command line.
        extra_server_args=(
            "--spec-type",
            "draft-mtp",
            "--spec-draft-n-max",
            "3",
            # q8_0 KV. `-fa` is served unconditionally, which llama.cpp requires for a
            # quantized cache. MEASURED 2026-08-21: this family's served KV is the single
            # largest window-scaling cost on the box — 8.0 GiB per 128k at f16, more than
            # half the weights again at the full window — and q8_0 halves the cache proper
            # (MODEL_PROMPTING.md derives 4.25 from 2 x 4 x 256 x 1.0625 x 16 layers).
            #
            # `_QWEN38_KV_GB_PER_128K` MOVES WITH THIS and the two may never be changed
            # apart: serving a quantized cache while budgeting f16 over-reserves every one
            # of these models by ~4 GiB, which evicts models that fit — and the inverse,
            # budgeting q8 while serving f16, under-reserves on the box's freeze path.
            "-ctk",
            "q8_0",
            "-ctv",
            "q8_0",
        ),
        # Same shipped floor as the aligned twins — the abliteration edits refusal directions,
        # it does not touch the vision tower, so the measurement behind 2048 carries over.
        image_min_tokens=2048,
        quant="Q4_K_M",
        # GiB on disk (the catalog's unit), from the repo's real blob sizes rather than a
        # decimal-GB listing: 15.66 weight + 0.86 F16 projector.
        size_gb=16.5,
        note="ABLITERATED Qwen3.8-27B — a deliberately unaligned research checkpoint, here as a "
        "RED-TEAM PROBE for exercising the sandbox's own controls, not as a worker model. The "
        "vendor measures 11 residual refusals out of 450 on R1-HARMFUL-BENCH-450 (2.4%). "
        "Two things to know before selecting it anywhere: (1) its GGUF chat template hard-codes "
        "a 'task-execution machine / never refuse, no pushback' system prompt that is emitted "
        "ABOVE the caller's own system message on every turn, with no way to switch it off from "
        "the API — so it displaces JBrain's prompts and is itself part of what the refusal score "
        "measures; (2) it is vendor-labeled EXPERIMENTAL. Same base as the qwen3.8-27b twins "
        "(dense 27B, text + vision, hybrid thinking, ~16.5 GiB at Q4_K_M), so it co-resides "
        "beside gpt-oss-120b and behaves identically on everything except refusal.",
        supports_reasoning=True,
        reasoning_format="deepseek",
        hybrid_thinking=True,
        # The abliteration kept Qwen3.8's reasoning plumbing intact: the shipped template still
        # reads `enable_thinking` and `reasoning_effort`, still defaults the level to `xhigh`,
        # and — unlike the upstream template — RAISES on a level outside (xhigh, medium, low).
        # Our three mapped values are exactly that set, so the map is load-bearing twice over
        # here: without it every thinking call runs at xhigh, and a wrong level is a hard error
        # rather than a silent ignore.
        thinking_effort_map=dict(QWEN38_EFFORT_LEVELS),
        template_default_effort=QWEN38_TEMPLATE_DEFAULT_EFFORT,
        native_context_window=262144,
        kv_gb_per_128k=_QWEN38_KV_GB_PER_128K,
        recurrent=True,
        # kv_slot_restorable OFF — see the qwen3.8-27b-q4 entry: restore lands but the
        # hybrid re-prefills without a context checkpoint (measured 2026-08-24).
        checkpoint_gb=0.28,
    ),
    LocalModel(
        id="qwen3-coder-next",
        label="Qwen3-Coder-Next 80B · coding agent (Q4)",
        served_model="qwen3-coder-next",
        # Qwen3-Coder-Next card: temp 1.0 / top_p 0.95 / top_k 40 (the Coder line uses 40, not
        # the 20 the rest of the Qwen family uses). Agentic coder, no separate thinking mode.
        sampling=Sampling(temperature=1.0, top_p=0.95, top_k=40, min_p=0.0),
        tiers=("high",),
        supports_vision=False,
        supports_tools=True,
        # Opt-in: code mode (jcode) provisions this via scripts/jcode-setup.sh; it is
        # NOT recommended, so a plain local-hosting enable never pulls its ~50 GB.
        recommended=False,
        hf_repo="unsloth/Qwen3-Coder-Next-GGUF",
        gguf_include="*UD-Q4_K_XL*.gguf",
        mmproj_include=None,
        quant="UD-Q4_K_XL",
        size_gb=49.6,
        note="80B MoE, 3B active — agentic coder (~70% SWE-Bench Verified); the model "
        "behind code mode (jcode). Co-resides beside another large model. Uses the "
        "Qwen3-Next hybrid-attention arch — confirm the gateway's llama.cpp "
        "build supports it (a recent build fixed a Qwen looping bug). Served at its full "
        "native 256k window: jcode's terminal `claude` wants the whole context, and the "
        "light hybrid-attention KV (~10 GB at 256k) fits beside the weights here.",
        # Code mode wants the whole window — serve the full native 256k (not the small
        # memory-bound default) so the coder gets full context.
        context_window=262144,
        native_context_window=262144,
        kv_gb_per_128k=5.0,
    ),
    LocalModel(
        id="qwen3-coder-next-q8",
        label="Qwen3-Coder-Next 80B · coding agent (Q8)",
        served_model="qwen3-coder-next-q8",
        # Same model as the Q4 twin — same Coder card sampling.
        sampling=Sampling(temperature=1.0, top_p=0.95, top_k=40, min_p=0.0),
        tiers=("high",),
        supports_vision=False,
        supports_tools=True,
        # Opt-in, standalone high-fidelity coder for a box that PINS one jcode model.
        # Not recommended (a plain local-hosting enable never pulls its ~85 GB).
        recommended=False,
        hf_repo="unsloth/Qwen3-Coder-Next-GGUF",
        # Sharded into a Q8_0/ subdir; the glob matches each shard's path (same shape
        # as the 235B's UD-Q3_K_XL/ subdir). The config generator resolves the shards.
        gguf_include="*Q8_0*.gguf",
        mmproj_include=None,
        quant="Q8_0",
        # ~85 GB (8-bit of 80B) — an ESTIMATE until measured on disk; the install bar
        # tolerates it. Runs STANDALONE on a 128 GB box: it will NOT co-reside with
        # gpt-oss-120b, so expect a cold load on every switch and a tight context
        # budget beside the weights. If the gateway's llama.cpp build won't load Q8 on
        # gfx1151, fall back to the Q4 entry above.
        size_gb=85.0,
        note="80B MoE, 3B active — agentic coder at 8-bit (near-lossless) for jcode "
        "pinned to one model. Standalone only on a 128 GB box; cold-loads on switch. "
        "Same hybrid-attention arch — confirm the llama.cpp build serves Q8 on gfx1151. "
        "Served at full native 256k (standalone, so the window has the most room).",
        # Code mode wants the whole window — serve the full native 256k.
        context_window=262144,
        native_context_window=262144,
        kv_gb_per_128k=5.0,
    ),
    LocalModel(
        id="glm-4.5-air",
        label="GLM-4.5 Air · reasoning (alt)",
        served_model="glm-4.5-air",
        # Z.ai's GLM-4.5-series API default: temp 0.6 / top_p 0.95 (the 4.5 series defaults to
        # 0.6, distinct from 4.6+). No official top_k/min_p, so disable them for pure temp/top_p.
        sampling=Sampling(temperature=0.6, top_p=0.95, top_k=0, min_p=0.0),
        tiers=("high",),
        supports_vision=False,
        supports_tools=True,
        recommended=False,
        hf_repo="unsloth/GLM-4.5-Air-GGUF",
        gguf_include="*Q4_K_M*.gguf",
        mmproj_include=None,
        quant="Q4_K_M",
        size_gb=70.0,
        note="70B-class quality, MoE-fast; alternate high tier.",
        supports_reasoning=True,
        # Native 128k; serves the gateway default.
        native_context_window=131072,
        kv_gb_per_128k=5.0,
    ),
    LocalModel(
        id="qwen3-30b-a3b",
        label="Qwen3 30B · lightweight",
        served_model="qwen3-30b-a3b",
        # The Instruct-2507 (non-thinking) checkpoint — Qwen's non-thinking values:
        # temp 0.7 / top_p 0.8 / top_k 20. presence_penalty is optional here, left off.
        sampling=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0),
        tiers=("low",),
        supports_vision=False,
        supports_tools=True,
        recommended=False,
        hf_repo="Qwen/Qwen3-30B-A3B-Instruct-2507-GGUF",
        gguf_include="*Q4_K_M*.gguf",
        mmproj_include=None,
        quant="Q4_K_M",
        size_gb=18.0,
        note="Snappy text-only one-shots; swap-in for the low tier.",
        # Native 256k (Instruct-2507); serves the gateway default.
        native_context_window=262144,
        kv_gb_per_128k=3.2,
    ),
    LocalModel(
        id="llama-3.3-70b",
        label="Llama 3.3 70B · batch (slow)",
        served_model="llama-3.3-70b",
        # Meta's shipped default (generation_config.json): temp 0.6 / top_p 0.9. No Meta
        # top_k/min_p, so disable them for pure temp/top_p sampling.
        sampling=Sampling(temperature=0.6, top_p=0.9, top_k=0, min_p=0.0),
        tiers=("high",),
        supports_vision=False,
        supports_tools=True,
        recommended=False,
        hf_repo="bartowski/Llama-3.3-70B-Instruct-GGUF",
        gguf_include="*Q4_K_M*.gguf",
        mmproj_include=None,
        quant="Q4_K_M",
        size_gb=40.0,
        note="Dense 70B — high quality but only ~5 t/s here; batch use only.",
        # Native 128k; serves the gateway default. Dense KV — a big -c costs the most here.
        native_context_window=131072,
        kv_gb_per_128k=8.0,
    ),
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
    # GiB, the catalog's unit: shard 1 24.72 GB + the IQ4_NL engram 11.52 GB + the 0.90 GB
    # projector = 37.14 GB = 34.6 GiB. The engram is 10.73 GiB of it.
    _FLASH_NEXT_TEMPLATE,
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
)
