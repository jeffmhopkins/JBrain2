# Flash engine: Qwen4-35B-A3B as a second model, and MTP speculation

> **Status:** Superseded 2026-12 · **Superseded-by:** `../plans/GUFO_ONLY_ENGINE_PLAN.md` — the owner retired every on-box engine but Gufo (2026-12-21); this engine and its llama.cpp builds were deleted, open waves dropped. Prior status: In progress · Waves Q1🟡 Q1b✅ Q2🟡 Q3🟡 Q4🟡

Scheduled by the owner on 2026-12-05 ("do the modifications so we can try the qwen4 model and
profile against flash"), with one constraint: **the slots stay exactly as they are** — Qwen4
runs on Flash-Next's 11-slot pool unchanged; only the model differs. (Since 2026-12-07 Qwen4 serves 14 slots, measured to load at its 2M pool.) The owner then allowed the
pool to grow to 1M cells for Qwen4 ("I am ok with increasing context since it can do 1M"), so
both models were measured at 1M. After the first profile the owner raised Qwen4 further ("we
have the RAM"): jerv's two chat slots go to its trained 1M (then the scheduled and jcode slots too, so a chat's plan steps are not held to 262k, and research to 512k), and the pool to 2M cells (`slot_roles.QWEN4_POOL`), measured at 61.8 GB: a 3M pool,
aimed at 80-90 GB, aborts at load on Vulkan (`cache_idx_k` cannot run SET_ROWS — the indexer's
key cache outgrows one Vulkan buffer), so 2M is this box's ceiling. 1M measured 44.5 GB. Flash-Next is unchanged. The owner also asked
for a Q8 engram: the catalog's `qwen4-35b-a3b-q8e` pairs the Q4 GPU shard with Unsloth's
`engram/…-Q8_0.gguf_file` through llama.cpp's `--ple` (`LocalModel.ple_include`; never the IQ4_NL
shard 2), the same GPU memory with ~20 GiB of table served off the SSD; the debug perplexity job
refuses it until it can pass `--ple`. The owner asked on 2026-12-04, the day Qwen4-35B-A3B was released,
whether it could be offered as an option alongside Qwen3.8-Flash-Next, and whether there is a
newer way to run Flash-Next than the one built in `FLASH_NEXT_ENGINE_PLAN.md`
("the Flash-Next plan" below). This doc answers both with one sequence: bump the engine's
llama.cpp, let the engine serve an owner-selected model, qualify Qwen4 on the box, then measure
MTP speculative decoding for both models.

Every number marked *estimate* is derived, not measured; Q1, Q3 and Q4 replace them. Two
independent reviews (one against this codebase, one against upstream sources) shaped this
revision; §9 records what they changed.

## 1. What changed since the Flash-Next plan

| Change | Source | What it means for us |
|---|---|---|
| **Qwen4-35B-A3B released** (2026-12-03/04): 35B MoE with 3B activated, plus a 20B n-gram ("engram"/PLE) table and a 2B MTP layer; text + image + video input; 1M native context; Apache-2.0; reasoning effort `xhigh` / `high` (default) / `low` / `off`, `preserve_thinking` on by default | [model card](https://huggingface.co/Qwen/Qwen4-35B-A3B), [HF blog](https://huggingface.co/blog/qwen4) | Same family as Flash-Next: 40 layers in a 3:1 Gated DeltaNet / QSA layout (10 attention layers, 2 KV heads × 256, 128-wide indexer key), 256 experts (8 routed + 1 shared). No vendor or independent benchmarks published yet. |
| **llama.cpp support**, [#33626](https://github.com/ggml-org/llama.cpp/pull/33626), merged 2026-12-03 as `74e7f44650e264c311e777cd894e24f9847dc050` | upstream | Maps `Qwen4Moe*` onto the existing `qwen4exp` graph; adds the `qwen4` pre-tokenizer and template. Vision goes through the unmodified Qwen3-VL ViT (no `tools/mtmd` change); video only has a template placeholder. Our flash-next image pins `869034b` (2026-10-01) and cannot load Qwen4 (`unknown pre-tokenizer type: 'qwen4'`, as [kyuz0#148](https://github.com/kyuz0/amd-strix-halo-toolboxes/issues/148) shows for a build 11 minutes before the merge). We build llama.cpp from source, so only our pin moves. |
| **Open upstream follow-ups** (as of 2026-12-04) | [#33682](https://github.com/ggml-org/llama.cpp/pull/33682), [#33685](https://github.com/ggml-org/llama.cpp/pull/33685), [#33673](https://github.com/ggml-org/llama.cpp/issues/33673) | #33682: with a **quantized KV cache (we serve q8_0)** qwen4exp decode attends over the whole cache, so speed falls with depth — fix measured on CUDA only. #33685: stop quantizing qwen4exp control tensors (`hc_*`, `ssm_beta/alpha`, `ple_conv1d`); Unsloth's UD-Q4_K_XL has them at Q8_0, so a merge likely means re-uploads. #33673: draft-mtp depth ≥ 2 crashes on Qwen4 (CUDA, first seen with `-np 2 -kvu`). |
| **MTP draft-head speculation**: upstream qwen4exp MTP landed as [#29761](https://github.com/ggml-org/llama.cpp/pull/29761) (2026-10-01), benchmarked only at `-np 1`. Multi-slot drafting exists generally ([#22838](https://github.com/ggml-org/llama.cpp/pull/22838)) but is unvalidated on hybrids. | upstream | The cross-slot contamination report is [#28286](https://github.com/ggml-org/llama.cpp/issues/28286) (draft-mtp with `--parallel 4` on gfx1151: one request's text appeared in another's output), auto-closed stale 2026-10-18, **never fixed**. |
| **Community Flash-Next MTP on Strix Halo** | [drluoto](https://github.com/drluoto/flash-next-strix-halo) (fork, separate FR-Spec Q5_K draft, n-max 3, 2 slots: 61 tok/s short code; @8k 43 code / 32 prose; @32k 38–49), [Anothers](https://github.com/Anothers/qwen38-flash-next-strix-halo) (mainline + 2 PRs, separate `-md` draft, n-max 5, 1 slot: 13.1 → 27.2 tok/s @52k) | Large gains on code, much smaller on prose. Unsloth's Qwen4 guide: ~1.3× on code, ~1.05× on prose, acceptance ~0.68 at depth 2 ([guide](https://unsloth.ai/docs/models/qwen4)). |
| **gufo** now lists Flash-Next and Qwen4-35B-A3B | [gufo](https://github.com/gufo-org/gufo) | ROCm-first, untagged when this row was written (tagged releases since, v0.43.0 on 2026-12-17). The Qwen4 side of this is now `GUFO_ENGINE_PLAN.md`; Flash-Next stays in the Flash-Next plan's F5. |

## 2. The release to use

**`unsloth/Qwen4-35B-A3B-GGUF`, `UD-Q4_K_XL` with `mmproj-F16.gguf`.** The owner asked for Q4
only (2026-12-05), so the Q8 variant below is reference, not a catalog entry.

| Release | Why / why not |
|---|---|
| `Qwen/Qwen4-35B-A3B` BF16 and `-FP8` safetensors | For vLLM/SGLang. We run neither, and gfx1151 has no FP8 matmul. |
| `ggml-org/Qwen4-35B-A3B-GGUF` (Q4_K_M 36.0 GB, Q6_K 51.0, Q8_0 59.4) | Single-file GGUFs (engram inside), only a BF16 projector, MTP as separate files, control tensors kept BF16. Q3's quality reference, not the served build. |
| **`unsloth/Qwen4-35B-A3B-GGUF`** | Two shards per quant: shard 1 holds the GPU weights **and the MTP head** (`blk.40.nextn.*`), shard 2 holds only `per_layer_token_embd`. Same layout as Flash-Next's repo, so the byte-range page-cache drop and `file_backed_gb` work as today. `mmproj-F16.gguf` (899 MB) is present. An `engram/` folder offers the table at IQ4_NL / Q5_1 / Q8_0 / BF16; Unsloth reports a Q8_0 table cuts UD-Q4_K_XL's KLD ~6%. |

Sizes (shard 1 / shard 2, decimal GB, HF tree 2026-12-04): UD-Q4_K_XL 24.72 / 11.52 (IQ4_NL
table), UD-Q8_K_XL 40.53 / 21.76 (Q8_0 table). Unsloth KLD: Q8_K_XL 0.0171, Q4_K_XL 0.0375; both
1.000 on its RULER-style 32k–128k tests.

**Pin the download.** A day-old repo will be re-uploaded (#33685 alone likely triggers one).
The catalog has no HF revision field today; Q2 adds one (§3.2).

## 3. Shape

### 3.1 Q1 — the pin bump re-qualifies Flash-Next

There is one flash-next image, so moving its llama.cpp rebuilds Flash-Next's engine too, two
months of upstream later. Q1 is a Flash-Next re-qualification first and Qwen4 enablement second.

- `LLAMA_CPP_COMMIT` is declared twice in `deploy/Dockerfile.flash-next` (the build stage and the
  runtime stage); both move together, to one full SHA at or after `74e7f44`. Before choosing it,
  check #33682 / #33685 / #33673 and take a later commit if any has merged. Record the carried
  PRs in the Dockerfile header, as the current pin does.
- Re-validate `deploy/patches/0001-server-preserve-checkpoints-across-slot-save-restore.patch`
  and `deploy/apply-llama-image-floor.sh` against the new commit (both fail hard on drift by
  design; a drift is fixed in the same PR). **As built:** upstream #26004 now writes the context
  checkpoints into the slot file itself, so `apply-llama-patches.sh` detects
  `save_slot_checkpoints(` and inserts only a marker that writes an empty `<file>.ckpt` beside a
  save; the api's `kv_prefix` admits a hybrid only when a save leaves that sidecar, so the gate
  keeps working without a sidecar format of our own. The image-floor helper became a template
  because `clip_hparams` was renamed `mtmd_hparams`.
- Record which tool-call parser the merge wires for qwen4exp (#33626 touches the qwen3-coder
  parser), and confirm Flash-Next's own still round-trips.
- The standard `local-llm` image is not touched.
- **Overlap with the Flash-Next plan.** Its F2 (the soak) and F4 are still open. Q1's 60-minute
  soak at the new pin closes F2's soak; the Flash-Next plan's F2 line is updated in Q1's PR to
  say so. F4's open items stay F4's.
- **Rollback:** revert the pin, Ops → Update.

### 3.2 Q2 — the Flash engine serves a selected model

Today the engine is one model by construction, and more than one function assumes it:

| Where | Assumption | Change |
|---|---|---|
| `local_catalog.sole_model` | First catalog entry with the engine. Sync, catalog-only; called from pure code (`engine_effort` :43, :57; the router's remaps ~:258, :278, :791), `engine_switch` (:199, :335), `api/jcode_llm.py` :248 and the CLI renderer (`llama_swap_config._saved_overrides`). | Takes the selected model as an argument (or reads a cached value refreshed beside the effective engine, as `engine_loader` does for the engine). The plan does **not** keep the signature; every caller is touched. |
| `local_catalog.remap_for_engine` | Returns a name unchanged whenever its model's engine is active. | Remap **any flash-engine name other than the selected model** — stored picks, `debug-connect --spec local:qwen3.8-flash-next` and GrowBot all still name Flash-Next. Without this, `residency` evicts and then fails against a config that does not name it. |
| `smoketest.py` (~:241–262) | Post-update smoke loads the smallest installed tool-capable model on the engine. | Load the selected model. |
| `api/debug.py` `_flash_next_model_path` (:4473) | `CATALOG` `entries[0]`, not via `sole_model`. | Takes the selected model (or an explicit `model` field on the perplexity request). |
| `agent/readtools.py` `CANVAS_MODELS` (~:185), `agent/grounding.py` `_CONVENTIONS` (~:62) | Hardcode `qwen3.8-flash-next`. | Keyed by a catalog capability, so photo markup and grounding keep working while Qwen4 serves. |
| `growbot/server/serve.py` `PREFERRED_MODELS` (~:274) | Hardcodes the id. | Prefer whatever the flash engine serves. |
| supervisor `gateway.PERPLEXITY_ARGS` (~:113) | Hardcodes `-ot per_layer_token_embd=CPU`. | Unchanged: the same tensor name holds for Qwen4. Stated so nobody wonders. |
| `engine_effort` rows | Keyed by engine, not model. | Unchanged; a stored level carries across a model change. Stated in the PWA copy. |

**Settings, not `.env` — as built, one key.** `llm_local_flash_model` in the existing settings
table (no migration, no new RLS test). One key is enough because the gateway re-stamps its config
from the store immediately before every load, so the value written just before the load is what
gets rendered; the switch writes the previous id back on any rollback. Every read of the
effective engine also stamps the selection into the process (`local_catalog.set_flash_selection`),
so `sole_model` stays sync for its pure callers.

**A model change runs inside `EngineSwitcher`** (`POST /api/settings/llm/engine` with
`{"engine": "flash-next", "model": "qwen4-35b-a3b"}`), so it shares the one-switch-at-a-time
lock, the supervisor hold, the drain and the smoke. With the Flash engine already the only one
up and a different model asked for, it drains, unloads, writes the selection, loads, smoke-tests
text, tool and **image**, and on a failed load or probe unloads it, writes the previous id back
and reloads that. From Standard, the selection is written before the Flash container starts.
Admission stays closed until other processes' engine caches (which carry the selection) expire.
The rendered config only ever names one flash model, and a flash model that is not selected
reads "change its model to load this one" on its Load button.

**PWA:** `LocalEngineCard` is a status page today, so the model picker is a new control. The GUI
gate applies (mock first, `reference/DESIGN.md`). It lists installed flash-engine models with
their measured footprint; install/uninstall stays in On-box models. The engine label is
"Pooled" (`engine.py` LABEL, `engineState.ts`; owner, 2026-12-05); service, image, config file and `engine.FLASH_NEXT`
identifiers do not change.

**Catalog entry** `qwen4-35b-a3b` (UD-Q4_K_XL only, per the owner), copying the
Flash-Next entry's shape: `engine=FLASH_NEXT`, `recommended=False`, `supports_vision`,
`supports_tools`, `supports_video` **only after Q3 verifies it**, `recurrent`, `hybrid_thinking`,
`reasoning_format`, `sampling` / `sampling_thinking` from the model card (thinking 1.0 / 0.95 /
20; non-thinking 0.7 / 0.8 / 20, presence 1.5), `kv_pool=QWEN4_POOL` (Flash-Next's 11 slots
and caps unchanged, but a 1M-cell pool with a 512k choice, since the owner accepts the larger
context and the model trains at 1M), `kv_restore_needs_patch=True` (otherwise the recurrent rule makes it ineligible for
restore), `checkpoint_gb` and `served_ctx_checkpoints` (derived until measured),
`file_backed_gb` (the engram shard), `size_gb` in **GiB** (Q4: ≈ 33.8 + 0.8 projector), an exact
`gguf_include` for the quant subdirectory, `mmproj_include="mmproj-F16.gguf"`,
`image_min_tokens=2048`, and the Flash-Next serving flags (`--load-mode none`,
`-ot per_layer_token_embd=CPU`, `--lazy-mode on`, q8_0 KV, `-fa 1`, checkpoints) until Q3 shows a
flag is wrong. The window is the model's 1M (`QWEN4_CTX_TRAIN`, `slot_roles.py`); per-slot caps
are Flash-Next's. The pool size is set per model from the PWA through the existing
`PUT /api/settings/llm/local-models/{id}/context-window` route.

**Effort map:** `QWEN4_EFFORT_LEVELS = {"low": "low", "medium": "high"}`, "none" through the
hybrid toggle (`off`), `template_default_effort="high"`. Two thinking levels only (owner,
2026-12-21): per-level measurements on this model ([Bottlecap](https://bottlecapai.com/post/thinkingcap-qwen4-35b-a3b/),
7 benchmarks) put xhigh at 77.9 against high's 75.3 and low's 73.8 for 27% and 63% more thinking
tokens, tied with high on reasoning Q&A, and off at 57.3. Our `high` has no key, so a stored or
per-call `high` runs at the template's high, and the screen and chat sheet offer off / low /
medium. Budgets sized for shorter traces were raised to leave the answer room after Qwen4's
(titles, captions, video frames and summary, intake, entity disambiguation, tool review), and
the two calls whose cap holds the answer alone (the desk panel's 256-token reply, Moltbook's
32-token solve) are sent `none`. `preserves_reasoning` is on
(owner, 2026-12-11): the model card turns `preserve_thinking` on by default, and a tool loop that
hid the model's earlier thinking from it looped until its budget ran out. The owner can turn the
replay off per engine on the LLM screen's reasoning card.

**HF revision pin:** a `hf_revision` field on `LocalModel` (it reaches the manifest through
`asdict`), passed as `--revision` in `deploy/download-local-weights.sh`. The sync's fast path is a
glob-presence check (`local-models-sync.sh`), so a changed pin would never re-pull files already
on disk. The revision stamp that would force a re-pull is **deferred**: it matters only once the
pin moves, and the first install is pinned either way.

**Derived budget until Q3 measures it** (*estimate*). Flash-Next measured 7.0 GiB per 262,144
cells with 12 attention layers; Qwen4 has 10 with the same head shapes, so ~5.8 GiB per 262k.
At 512k cells:

| | GPU weights (shard 1) | KV + indexer | Vision + compute | Resident GTT | + MTP (Q4 only) | File-backed engram |
|---|---|---|---|---|---|---|
| UD-Q4_K_XL | ~23.0 GiB | ~11.7 | ~2.5 | **~37** | +2.6–3.3 | 10.7 GiB |
| UD-Q8_K_XL | ~37.7 GiB | ~11.7 | ~2.5 | **~52** | +2.6–3.3 | 20.3 GiB |
| Flash-Next (measured, its §3a) | | | | 74–83 | unmeasured | 26.8 GiB |

`kv_gb_per_128k` and `runtime_overhead_gb` are booked at these values with a comment saying they
are derived, as Flash-Next's were before F2. **Measured 2026-12-05 at 1M cells:** Qwen4
UD-Q4_K_XL 44.5 GB GTT, Flash-Next 85.9 GB (Q1, Q3).

### 3.3 Q4 — speculation with a slot pool

Our rules turn MTP off on any multi-slot model, in more than one place:
`llama_swap_config.py` (~:370–374) drops every `--spec-*` flag when `n_slots > 1`, and
`LocalModel.serves_speculative` (`local_catalog.py` ~:547) is false above one slot, so
`MTP_OVERHEAD_GB` (booked only from catalog flags, ~:1594) is never charged for a pool model.
Flash-Next serves an 11-slot pool and Qwen4 a 14-slot one (measured on the box, 2026-12-07; `../plans/WARM_SLOT_POOL_PLAN.md` §1). (`launch_flags` already allowlists `--spec-*`, and
`kv_prefix._eligible` takes the `kv_restore_needs_patch` branch first, so neither blocks.)

The slots are prefix caches, not concurrency (Flash-Next plan §4a), so usually one sequence
decodes at a time. Whether MTP is safe across the pool at the new pin is answered on the box
before the rule changes:

1. **Memory.** The rollback reserve is **recurrent state, not pool cells**: llama.cpp keeps
   `1 + spec-draft-n-max` copies of a hybrid's recurrent state per sequence (Jan
   [#9186](https://github.com/janhq/jan/pull/9186) measured ~600 MiB per slot at 4 rows on their
   model). For Qwen4 (*estimate*: 30 DeltaNet layers × 32 heads × 128² × f32 ≈ 60 MiB per row):
   ~+1.4 GiB at n-max 2, ~+2.1 at n-max 3 across 11 slots, plus ~1.2 GiB for the MTP layer's own
   attention KV over 512k cells. Measured for both models; `MTP_OVERHEAD_GB` becomes per-entry.
2. **No cross-slot contamination** ([#28286](https://github.com/ggml-org/llama.cpp/issues/28286),
   unfixed upstream): temperature-0 output on slot A is token-identical with and without
   concurrent decodes on slots B and C, with MTP on, and identical to MTP off.
3. **Slot save/restore and checkpoints** still restore a warm prefix with the draft context
   present, through the sidecar patch.
4. **The MTP head loads and runs at depth 2.** (#33673 crashes depth ≥ 2 on CUDA; Anothers had to
   strip a duplicate `nextn.shared_head_norm` from a separate Flash-Next draft.) Either failure is
   recorded, not patched around.
5. **Speed**, at 512 / 8k / 32k, n-max 2 and 3, **split by workload**: code, prose, tool-calling
   agent turns, JSON. Acceptance from `/slots[].speculative` and `/metrics` (never `/props`, per
   the existing comment).

**The spike needs no terminal.** Q4's first PR adds a debug-token-only override, stored as a
settings key beside the operator extra-args, that `llama_swap_config` reads to keep `--spec-*` on
the flash engine's pool; `_try_regenerate` re-renders with it; the overhead is charged from the
override as well as from catalog flags. The owner's normal path is unchanged until adoption.

**Adoption** is a per-entry catalog flag (`speculative_with_pool=True`); standard-engine entries
keep today's rule.

## 4. Waves

### Q1 — llama.cpp pin bump, Flash-Next re-qualified 🟡
**Built 2026-12-05:** pin `4066b9d406ec1dd4f82809cd735f515adca607ce` (master of that date; #33682 and #33685
not yet merged). Both patch scripts apply once and re-run as no-ops, and `llama-server` and
`llama-perplexity` build with them applied (CPU build; the Vulkan build is the image's).
**Measured on the box 2026-12-05** (debug token, Flash-Next at a 1M pool): decode 25 / 26 / 25
tok/s at short / 8k / 32k prompts (no depth regression against 23.5), prefill 560 tok/s at 8k
and 480 at 32k, 85.9 GB GTT; tool call, JSON schema, photo caption and screenshot OCR pass.
Still open: perplexity, prefix reuse, slot save/restore, the 60-minute soak.

§3.1. On the box, through the debug token: the Flash-Next plan's F2 checks at the new pin — first
decode, decode at 512 / 8k / 32k (watching #33682's depth effect against §3a's numbers), prefix
reuse, perplexity (vs 3.42 ± 0.05), tool call, JSON, vision through the PWA — plus slot
save/restore with the sidecar patch and the 60-minute soak. **Exit:** no regression beyond noise
against the Flash-Next plan's §3a; F2's soak closed. Fail → revert the pin; the plan parks with
the numbers.

### Q1b — second pin bump, for Qwen4 decode on Vulkan ✅
**Built 2026-12-12** (owner, after a community Strix Halo report of Qwen4 at ~100 tok/s on a
custom Vulkan branch): pin `882b189482d5af48c62cda25280992001f4b3720`, master of 2026-12-11,
two commits short of #34268's image-decoder swap. What it brings to this box is Vulkan-side:
#33710 re-fuses qwen4exp's sigmoid/scale/hc_post chain (three dispatches per layer since
#31028), #33170 (topk_moe in registers), #33704, plus #33853 (qwen4exp fused QKV), #33779 and
#34092, and #34101 (old context checkpoints thinned by min-step). The two upstream depth fixes
do **not** reach Vulkan: #33682 is CUDA-only and #33007's QSA row lists fall back to the mask
path without a Vulkan `top_k_rows` (a load logs that K/V-rows attention is disabled; expected).
#33377 drops mtmd's Qwen-VL image ceiling from 4096 tokens to the 2116-token warmup, so the
flash renderer now passes `--image-max-tokens 4096` and images encode as before; the warmup
then reserves the full vision buffer at load rather than on the first large image. Both patch scripts apply once and re-run as no-ops, the
server's flag surface is unchanged against 4066b9d, and `llama-server` builds with the patches
applied (CPU build; the Vulkan build is the image's).

**On the box** (debug token, after Ops → Update), for both models, since Flash-Next runs the
same engine and qwen4exp code: decode at short / 8k / 32k (Qwen4 against Q3's 47 / 43 / 39,
Flash-Next against Q1's 25 / 26 / 25), tool call, JSON, photo caption, screenshot OCR, and the
slot probe (`POST /llm/slot-probe`), since #34101 changes which checkpoints a slot keeps; then
Q4's MTP re-measure on Qwen4 at `--spec-draft-n-max 3` with the 2026-12-07 head. **Exit:** no
regression; else revert to 4066b9d.

**Measured on the box 2026-12-12**, before and after the Update, on `qwen4-35b-a3b-q8e` at its 2M x 14
pool. Same harness both times: the debug console's streaming `complete` on `agent.turn`, temperature
0, 800 output tokens, decode = (output tokens - 1) / (client wall - server first token), so every row
carries the same tunnel round trip. Medians of the warm runs in tok/s:

| | code, short | prose, short | code after 8k | code after 32k | prefill 8k / 32k |
|---|---|---|---|---|---|
| 4066b9d, MTP off | 63 | 54 | 62 | 62 | 819 / 925 |
| 882b189, MTP off | 59 | 53 | 63 | 59 | 841 / 970 |
| 882b189, MTP n-max 3 | 60 | 46 | 48 | (errors) | |
| 882b189, MTP n-max 2 | 58 | 45 | 57 | | |

Decode shows no clear change with the bump (the post-bump runs were noisier, 55-62 on short code);
prefill gained ~3-5%. MTP is level on short code and a loss on prose and after an 8k prompt, at 48%
acceptance (n-max 3) and 52% (n-max 2), even with the 2026-12-07 head and greedy sampling. The slot probe passed (`restore_gate: passed`, sidecar written) and a JSON-schema call
parses. Q1b's exit is met (no regression), and MTP was switched back off (`extra-args` cleared).

### Q2 — The engine serves a selected model; Qwen4 in the catalog 🟡
**Built 2026-12-05**, backend and PWA: the Ops → Engine *Model* row and sheet (owner picked
mock A, `../mocks/flash-model/`). Tests in
`backend/tests/unit/test_flash_model_select.py`.

§3.2. **Tests:** a stale flash name remaps to the selected model; the smoke test picks the
selected model; with two flash models installed the render names only one and residency admits
only it; effort levels, jcode and debug perplexity follow the selection; canvas/grounding and
GrowBot follow the served model; the model-change orchestration rolls back on a failed smoke; the
revision stamp mismatch re-pulls; a box with only Flash-Next installed is byte-identical in its
rendered config. **Docs reconciled in the same PR:** `reference/SERVICES.md`,
`reference/PROMPT_CACHE.md`, `runbooks/DEBUG_ACCESS.md`, and the Flash-Next plan's §4c ("single
model"). **Exit:** CI green; nothing changes for a box that never installs Qwen4.

### Q3 — Qwen4 qualified on the box 🟡
**Partly measured 2026-12-05** with the same harness as Q1 (UD-Q4_K_XL, 1M pool, 11 slots): the
model change took 34 s with all three smoke probes passing; GTT 44.5 GB at a 1M pool, under the
catalog's 49.5 GB load estimate (§3.2's ~37 GiB table is at 512k; 1M adds ~11.7 GiB of KV,
so the measurement sits a little below it); decode 47 / 43 / 39 tok/s at short / 8k / 32k, about 1.7× Flash-Next;
prefill 1,200 tok/s at 8k and 1,000 at 32k, about 2×; tool call, JSON schema, photo caption and
screenshot OCR match Flash-Next. Qwen4 reasons longer: a 600-token cap on OCR returned only
reasoning, so callers with tight `max_tokens` need headroom. The owner kept Qwen4 serving for
real use. Still open: 128k decode, perplexity, the GrowBot 256 floor, grounding, video,
prefix reuse and slot restore, the soak, and the default-model decision.

Install UD-Q4_K_XL (and UD-Q8_K_XL) from the PWA, select it, then the F2 harness: cold-load GTT
and host free memory against §3.2; decode at 512 / 8k / 32k / 128k; prefill at 8k / 32k;
perplexity, Q4 vs Q8 vs ggml-org's Q8_0 (no published reference); tool-call round-trip; JSON
mode; vision at the 2048 floor and the GrowBot 256 floor; `POST /api/debug/grounding` for photo
markup; a short video (sets `supports_video` or leaves it off); prefix reuse and slot restore;
effort levels and `preserve_thinking` on the served template; the Q8_0 engram table on UD-Q4_K_XL
(Unsloth's ~6% KLD gain, file-backed cost only); whether `-ot per_layer_token_embd=CPU` still
matters at the new pin; 60-minute soak. **Exit:** every check passes; measured footprint
replaces the derived one; owner picks the default quant and whether Qwen4 becomes the default
flash model.

### Q4 — MTP with the slot pool 🟡
**Spike switch built 2026-12-05**, simpler than §3.3's separate settings key: on a pooled model the
renderer now keeps an OPERATOR's `--spec-*` (the existing extra-args route, so
`debug-connect.sh extra-args qwen4-35b-a3b --spec-type draft-mtp --spec-draft-n-max 2`, and no
args to clear) and still drops the catalog's. A pool's slot count was never the operator's to
trade, so the "a second slot drops speculation" rule had nothing to protect there. Not yet
charged in the load estimate (`MTP_OVERHEAD_GB` reads catalog flags); the footprint watchdog
logs the drift, and the measurement sets the per-entry figure.

**Measured 2026-12-05** on Qwen4 UD-Q4_K_XL, 2M pool, `--spec-draft-n-max 2`: the MTP draft
context loads from shard 1's `blk.40.nextn` and costs **+18.7 GB** (61.8 -> 80.5 GB GTT), far
above the plan's 2-4 GB estimate. An 800-token reply took 7.6 s against 9.7 s without (code) and
7.9 s against 9.9 s (8k prompt), **1.28x and 1.25x**; 46% draft acceptance, 1.86 tokens per step. Slot
save/restore works (the draft state is appended to the slot file, 110 MiB). Cross-slot check:
a temperature-0 answer is identical run to run alone, and shifts when two other slots decode at
once, by the same amount with MTP off, so it is batch-size numerics, not #28286's
contamination. **Gate: not met** (under 1.3x, and the 32k, agent-turn, prose, tool and JSON
checks are not run), so the rule stays unchanged and no catalog entry adopts it; the owner chose
to keep it running through the operator override anyway (2M with MTP, "sounds good",
2026-12-05). The remaining checks are pending; the +2.6-3.3 GB MTP column in §3.2 and §5's MTP
row are superseded by the +18.7 GB measured here.

**Official MTP update, 2026-12-07.** Qwen re-released the MTP weights and Unsloth re-published
every quant's shard 1 with them (commit `400b9113`; only `blk.40.*` bytes change, ~0.59 GB of
24.7 GB, same size; the engram tables and the projector are byte-identical). Unsloth measures
mean accepted length 2.51 -> 3.07 at 3 draft tokens, the gain all in drafts 2 and 3, so it
applies at our `--spec-draft-n-max 2`. The catalog now pins `400b9113` (fresh installs) and
names the first pin as `mtp_graft_from`: the model sync never re-hashes a present shard, so
`deploy/mtpgraft/graft.py` patches the MTP range in place on Ops → Update, writing only once
the hash of the file with the new range equals the new release's sha256 (from Hugging Face), so
a graft interrupted mid-write heals on the next run. It runs only while no engine is up (a PWA
install's sync defers it to the next update); a verified file costs no hash and no network
call; a refusal leaves the head on disk serving and is logged as `MTP GRAFT REFUSED`. Saved slot files keep the old head's draft state, which
costs acceptance only until the slot is re-primed (the main model verifies every draft).

**Re-measured 2026-12-12** at the 882b189 pin with the new head (Q1b's table): n-max 3 and n-max 2 both
fail to beat MTP off on Qwen4 Q8-engram: level on short code (60 and 58 vs 59), slower on prose (46 vs
53) and after an 8k prompt (48 and 57 vs 63), at 48-52% acceptance. The gate stays not met and the override is
cleared on the box. A community Strix Halo report gets 84% acceptance and 1.7x with `--parallel 1`,
f16 KV and Q8_0 weights; our pool, q8_0 KV and Q4 weights are the differences to test before
trying again.

§3.3, both models. **Adopt only if:** no contamination, save/restore intact, the measured
overhead fits, tool-call and JSON checks still pass, and decode at 8k and 32k improves ≥ 1.3× on
**code and agent turns** with **no regression on prose**. (Prose gains are expected to be small,
~1.05× on Qwen4 per Unsloth, so a prose ≥ 1.3× gate would reject MTP for the wrong reason.)
Fail → recorded, rule unchanged.

## 5. Expected speed (*estimate*)

Decode on this box is not purely bandwidth-bound: Flash-Next's measured 23.5 tok/s is ~85 GB/s
effective, about a third of the SoC's ~256 GB/s. Scaling by weight bytes per token is therefore
optimistic, but an outside ratio agrees: on DGX Spark, Flash-Next base was 28.4 tok/s (#29761)
and Qwen4 UD-Q4_K_XL 62.8 (Unsloth), 2.2×. ±30%; the 32k column depends on #33682.

| | Short | ~32k |
|---|---|---|
| Flash-Next today | 23.5 (measured) | ~16 |
| Qwen4 UD-Q8_K_XL | 25–30 | 18–21 |
| Qwen4 UD-Q4_K_XL | 40–50 | 28–32 |
| With MTP, if Q4 adopts it | code ×1.3–2; prose ~×1.05 | |

**Measured 2026-12-05** (Q1, Q3; same prompts, 1M pool, at the new pin): Flash-Next 25 short and
25 at ~32k; Qwen4 UD-Q4_K_XL 47 short and 39 at ~32k. The pin bump removed most of the depth
penalty the ~32k column assumed, so the measured ratio is ~1.6-1.9×, inside the short-prompt
estimate.

## 6. Risks

- **Day-old model.** No benchmarks; GGUF re-uploads (revision pin + stamp); `qwen4` fixes still
  landing (#33682, #33685) — Q1's pin may need a second bump before Q3.
- **Vision and video on mainline Vulkan are unproven for Qwen4.** Images should work via the
  Qwen3-VL ViT path; video has only a template placeholder. While Qwen4 is selected every local
  call — vision included — remaps to it, so an image failure blocks selecting it; a video failure
  only leaves `supports_video` off. *Settled 2026-12-16:* a 13 s, 1.2 MB phone clip sent to the
  q8e build at one frame a second answered accurately in 44 s (11.6k prompt tokens), so Qwen4's
  entries declare `supports_video` and inherit Flash-Next's `--video-fps 1`.
- **The pin bump re-rolls Flash-Next**, which the box runs today. Q1 is gated on its own
  re-qualification and reverts cleanly.
- **Quantized KV.** #33682 (decode slows with depth under quantized KV) and drluoto's report that
  quantized KV hurt tool calling both touch our q8_0 KV. Our F2 tool-call check passed with q8_0;
  Q1 and Q3 repeat it and measure depth. f16 KV is the lever if either bites (+~2× KV).
- **MTP and the pool** may not hold (§3.3; #28286 is unfixed). Then MTP stays off and the plan
  still delivers Qwen4.

## 7. Decisions for the owner

1. ~~Approve scheduling~~ — approved 2026-12-05.
2. After Q3: Qwen4's default quant, and whether Qwen4 becomes the default flash model.
3. After Q4: MTP on for one model, both, or neither.

## 8. Not in scope

Renaming the engine's service/image/identifiers; gufo and other custom engines (Flash-Next plan
F5); vLLM/FP8; a 1M cap for the background slots (ingest, workshop, pet, small, browse, GrowBot keep
Flash-Next's caps).

## 9. What the reviews changed (2026-12-04)

- **Codebase review:** a model change cannot ride `engine_switch` (early return, never renders);
  `remap_for_engine` passes stale Flash-Next names through; the smoke test picks the smallest
  model, not the selected one; `sole_model` is sync and catalog-only, so its signature changes;
  hardcoded ids in canvas/grounding/GrowBot; `serves_speculative` and `MTP_OVERHEAD_GB` also gate
  MTP; the catalog field list (restore patch, checkpoints, sampling, GiB sizes, the 262k cap); the
  revision pin needs a stamp because the sync never re-pulls; both `LLAMA_CPP_COMMIT` lines;
  overlap with F2's soak; settings-key naming and the no-RLS-test note; docs to reconcile.
- **Upstream review:** the contamination bug is #28286 (not #27836, the MTP draft PR); MTP's
  rollback reserve is recurrent state, not pool cells, so the budget gained an MTP column; 3B
  active, not 3.8B; MTP gains are code-heavy, so Q4's gate is split by workload; open follow-ups
  #33682 / #33685 / #33673; video is a placeholder only; `preserve_thinking` default; corrected
  community citations; the speed table's bandwidth caveat and outside 2.2× ratio.
