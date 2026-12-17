# Gufo engine: Qwen4-35B-A3B on a Strix Halo engine, with the 2M pool

> **Status:** Scheduled · **Last verified:** 2026-12-17 · **Waves:** G0◻️ G1◻️ G2◻️ G3◻️ G4◻️ G5◻️ G6◻️

The owner asked on 2026-12-17, after a day of slow full-page rewrites and a 226k-token chat
that took minutes to re-read, whether Qwen4 should move to [Gufo](https://github.com/gufo-org/gufo).
The research reply recommended it as a switchable engine rather than a straight swap. The owner
then asked for this plan: "make a plan to build an engine around this", and "I think I would
want to see if we could patch the 2M pool into it". It is the evidence the Flash-Next plan's F5
("custom engine track, evidence-gated", `FLASH_NEXT_ENGINE_PLAN.md` §6) was waiting for, and
it replaces F5 for Qwen4. Flash-Next stays on llama.cpp.

Every figure below is marked as Gufo's published number, our measurement, or an *estimate*.
G0 replaces the published numbers and estimates with measurements from the box before any
product code depends on them.

## 1. What Gufo is

An MIT-licensed C++/HIP inference server for one machine, Strix Halo (`gfx1151`, 128 GB), by
the author of the kyuz0 toolbox our flash-next image builds on (the repo moved from
`kyuz0/gufo` to `gufo-org/gufo`). It now ships tagged releases (v0.43.0 on 2026-12-17) under
semver before 1.0, so a minor release may break the command line.
It serves Qwen4-35B-A3B from **the same Unsloth GGUF files we already pin**
(`unsloth/Qwen4-35B-A3B-GGUF` UD-Q4_K_XL at revision `400b9113`, which is our
`_QWEN4_HF_REVISION`) and speaks the OpenAI API plus llama-server's `/slots`, `/metrics`,
`/props` and `/tokenize`. It also works behind llama-swap with `/ready` as the check.

### What it would buy (Gufo's published numbers against ours)

| | Ours, llama.cpp Vulkan, `qwen4-35b-a3b-q8e`, 2M x 14 (measured 2026-12-12) | Gufo Q4 (published, ROCm) |
|---|---|---|
| Prefill | 820-970 tok/s at 8k-32k | 3,300-3,640 tok/s at 0-32k |
| Decode, one user, no speculation | 53-63 tok/s | 57-60 tok/s |
| Decode, one user, speculation | MTP a loss (45-60, 48-52% acceptance) | MTP 125, DFlash2 135; 4.0-4.5 tokens per step |
| Decode, 8 users together | not measured | MTP 220, DFlash2 242 |

Prefill is the 226k chat (about 4 minutes on ours, *estimate* about 75 s on Gufo). Speculative
decode is the full-page rewrite. Gufo checks greedy speculative output token for token
against plain decoding, so the gain is not paid for in output quality.

Sources: `docs/models/qwen4-35b-a3b.md` and
`docs/internal/models/qwen4-35b-a3b/BENCHMARKS.md` in the Gufo repo (2026-12-07 and
2026-12-13 runs); ours, `FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q1b.

### How it differs from what we built around llama-server

| Our machinery (llama.cpp) | Gufo | Consequence |
|---|---|---|
| One `--kv-unified` 2M-cell pool shared by 14 slots | `--sessions N --context C`. Each session's K/V is a demand-mapped region: a virtual range for the full context, backed by 2 MiB pages only as rows are written (`docs/internal/state-memory.md`). When N sessions do not all fit at full context, they **share** the memory of those that do (`mem::FitSessions`, Gufo #715): admission reserves prompt + 8,192 output tokens, reclaim drops idle sessions' frontiers cheapest-first, then requests queue | The pool already exists. What it lacks is a **size we choose**: the shared state is sized from device memory free at load, rounded to whole full contexts (§3) |
| Role-pinned slots by `id_slot`, a router placer, a pool guard that erases slots | No slot pinning. Any session serves any request; the cache restores the longest exact prefix checkpoint into whichever session takes it | Our placer, guard and warm keeper are bypassed on this engine, not ported |
| `KvPrefixStore`: one warm prefix per role, conversations saved to disk through the slot save/restore API and a carried patch | A RAM cache of prefix checkpoints (`--cache-ram-bytes`) and a disk tier (`--cache-disk`, `--cache-disk-bytes`, `--cache-disk-max-age`) that survives restarts. Shared system prompts and every conversation frontier are kept, without per-role bookkeeping | Same outcome, its own way; the owner's disk budget maps to `--cache-disk-bytes` |
| q8_0 K/V cache | F16 K/V only | A 2M pool costs about twice the memory (§3) |
| `qwen4-35b-a3b-q8e`: Q4 GPU weights with the Q8_0 engram table (`--ple`) | UD-Q4_K_XL or UD-Q8_K_XL, each with its own table; no table swap | Back to the shipped IQ4_NL table on Q4 (Unsloth KLD 0.0375 against 0.0352) |
| Vulkan, `/dev/dri` | ROCm/HIP: `/dev/kfd` and `/dev/dri`, unlimited memlock; `/dev/accel/accel0` only for `--npu`, which we do not use | ComfyUI already runs on ROCm beside it |

## 2. Decisions

| Decision | Choice |
|---|---|
| Engine shape | A **third engine**, `gufo`, beside `standard` and `flash-next`: its own compose service and profile, its own image, its own llama-swap config, chosen in Ops → Engine. The existing switch (drain → stop → start → smoke → rollback, `engine_switch.py`) runs unchanged. Never co-resident with either other engine. |
| Model | Qwen4-35B-A3B UD-Q4_K_XL, a new catalog entry `qwen4-35b-a3b-gufo` with `engine="gufo"` that **reuses the weights folder** of `qwen4-35b-a3b`, so installing it adds only the BF16 projector and the drafter, not 36 GB. Q8_K_XL later, if G6 asks for it. |
| Fallback | The llama.cpp pooled engine and every one of its settings stay as they are. The owner switches back in Ops → Engine with no deploy. |
| Image | Gufo **built from source at a pinned commit** in `deploy/Dockerfile.gufo` (our rule: sources pinned by commit; patches carried and applied once), with llama-swap at the same pin as flash-next. Not the upstream `gufo-runtime:latest`, because we carry the pool patch (§3) and pin everything. |
| Pool | 2,097,152 tokens of shared session state over 14 sessions at a 1M context, through the patch in §3. Selectable 1M / 1.5M / 2M in the PWA, since at F16 the pool is the largest memory cost on the box. |
| Speculation | MTP from the model's own head first (no extra file). DFlash2 (a 240 MB drafter from `gufo-org/Qwen4-35B-A3B-DFlash2-GGUF`) in G5, once the catalog can take a file from a second repository. |
| Upstream | The pool patch goes upstream as a PR to `gufo-org/gufo` (core memory, which CONTRIBUTING.md says is welcome) and stays carried in our image until a release includes it. |

## 3. The 2M pool

**What exists.** For Qwen4 the runner (`src/families/qwen/qwen4exp_engine/runner.cpp`,
`ResourceClaim`) reports a session's bytes, its demand-mapped part, and a **capacity** equal to
device memory free at load less deferred scratch. `FitSessions` (`src/runtime/mem/account.cpp`)
then gives N sessions a shared cap of `full_sessions x session_bytes - N x fixed`, where
`full_sessions = capacity / session_bytes`. The pool is therefore "as many whole 1M contexts
as happen to be free at load". It changes with whatever else is loaded (ComfyUI, music, a
Coder sandbox), and can grow past what the box can spare.

**The patch.** A server option, `--shared-state-tokens T`, that fixes the shared cap at T
tokens' worth of demand-mapped pages (the session account's own `BytesFor(T)`, so the count and
the pages charged cannot drift). The load is refused, with the same message shape as today's
refusal, if `N x fixed + BytesFor(T)` exceeds capacity; otherwise `FitSessions` returns
`kShared` with that cap even when the free-memory rule would give more. Everything downstream
(reclaim, queue, pause, preempt, `/props` `max_prompt_tokens`, the `gufo_shared_state_*` metrics)
already works from the cap. Scope: the option, `FitSessions` and its caller in
`src/serving/text/text_model_runner.cpp`, the CLI doc, and unit tests beside the existing
`FitSessions` tests. *Estimate*: under 150 lines with tests.

**What 2M costs.** *Estimate* from `Executor::DeclareSessionState`: 10 attention layers x 2 KV
heads x 256 x F16 x (K + V) = 20 KiB per token, plus 2 KiB for the MTP layer's K/V when
speculating, so 22 KiB per token, **about 44 GiB for 2M tokens** (our q8_0 pool holds the same
2M in about half that). Per-session fixed state (recurrent state, indexer ring, speculative rollback rows)
is *estimated* at 0.1-0.3 GiB per session (the recurrent state alone is about 63 MB). Demand mapping means only written rows take physical
pages, but the promise is what has to be safe, so admission budgets the whole cap.

| Gufo Q4, *estimate* | GiB |
|---|---|
| Resident weights (shard 1, MTP head included; the 10.7 GiB n-gram table is read from the SSD) | 23.0 |
| Vision projector BF16, drafter | 1.1 |
| Shared session state, 2M tokens / 1.5M / 1M | 44 / 33 / 22 |
| 14 sessions' fixed state and deferred scratch | ~2-4 |
| RAM prefix cache (`--cache-ram-bytes`, owner-set) | 8 |
| **Total at 2M / 1.5M / 1M** | **~78-80 / ~67-69 / ~56-58** |

Against today's 87 GiB measured for `qwen4-35b-a3b-q8e` at 2M x 14, the Gufo engine at 2M is
lighter. With klein loaded (25 GiB co-load) it comes to about 103-105 GiB of the ~108 the GPU can
map: it fits, with little margin. Klein and music together need the 1.5M pool or a smaller
cache. G0 measures the real numbers.

**ComfyUI beside a demand-mapped pool.** Pages the pool has promised but not yet written look
free to the kernel. ComfyUI's admission (`image_gen/render.py` `_admit`) measures free memory,
so it could take memory a long chat is about to grow into. Gufo reacts by waiting, pausing, or
stopping the newest request with 503 `memory_pressure`, never by crashing, but the chat would
stall. So render admission subtracts Gufo's outstanding promise
(`gufo_shared_state_bytes - gufo_shared_state_charged_bytes` from `/metrics`) on this engine,
just as it already keeps a floor.

## 4. Seams in this repo

Paths are under `backend/src/jbrain` unless shown otherwise.

| Seam | Today | On the gufo engine |
|---|---|---|
| Engine identity | `llm/engine.py` `Engine`, `SERVICE`, `CONFIG_FILE`, `LABEL`; `supervisor/.../gateway.py` `ENGINE_SERVICES`; `app.py` one-engine guard | Add `gufo` everywhere the two engines are listed; the guard covers three |
| Compose and image | `deploy/docker-compose.yml` `flash-next` service; `deploy/Dockerfile.flash-next` | New `gufo` service and profile: `/dev/kfd` + `/dev/dri`, `memlock: -1`, `restart: on-failure` (Gufo exits 75 on a GPU reset), weights read-only, a writable cache-disk volume. `deploy/Dockerfile.gufo` |
| Selecting and building | `deploy/local-engine.sh` (`local_engine_select`, `_rebuild`), `update-inner.sh`, `local-models-sync.sh --engine` | The same functions learn the third engine. Ops → Update builds the image when a gufo entry is installed or queued |
| Launch line | `llm/llama_swap_config.py` `render()`: llama-server flags | A `gufo` branch: `gufo serve --host 127.0.0.1 --port ${PORT} llm --model <shard 1> --served-model-name … --sessions 14 --context 1048576 --shared-state-tokens 2097152 --mmproj … --speculative mtp --cache-ram-bytes … --cache-disk … --cache-disk-bytes …`, `checkEndpoint: /ready`, a long `healthCheckTimeout` |
| Operator flags | `llm/launch_flags.py` `EXTRA_ARG_FLAGS` (llama-server only) | A separate gufo allowlist with bounds: `--speculative`, `--reasoning-budget`, `--max-pending`, `--stall-timeout-ms`, the cache flags |
| Catalog and memory | `llm/local_catalog.py` `_qwen4`, `footprint_gb`, `load_footprint_gb`, `declared_gb`; `llm/residency.py` | `qwen4-35b-a3b-gufo` with its own footprint terms from §3 (weights, shared state, fixed per session, cache RAM); no checkpoint or `-cram` terms |
| Weights | `download-local-weights.sh` takes every file from one `hf_repo` | A `weights_from` link to `qwen4-35b-a3b`'s folder; G5 adds a second source for the drafter |
| Slot pinning | `llm/openai_compat.py` `_apply_slot`, `local_gateway.py` `slot_for`, router `_place` / `_pinned`, `openai_slot_fit.py` | `local_catalog.pool_of` returns no pool for gufo entries, so nothing pins a slot, and the jcode proxy strips `id_slot` without re-pinning |
| Prefix store, guard, keeper | `llm/kv_prefix.py`, `kv_pool_guard.py`, `warm_keeper.py`, `slot_probe.py`, the F4 debug routes | Off on this engine (each already gates on the pool); the Ops prefix sheet shows Gufo's cache figures instead (G4) |
| Role caps | `slot_roles.admit` (`SlotCapError`) | Kept as the API-side prompt-size check, read against `/props` `max_prompt_tokens` |
| Request fields | Effort via `chat_template_kwargs` (`apply_local_reasoning`), `preserve_thinking`, `reasoning_budget_tokens`, `response_format` json_schema strict | Gufo reads all of these (`src/protocol/chat_request/src/reasoning.rs`). A contract test sends every request shape we build and fails on any 400 |
| Errors | llama-server's | Map 429 (queue full), 503 `memory_pressure` / `insufficient_memory` / `device_lost` (retryable) and 507 `insufficient_memory_permanent` (not) into the router's retry rules |
| Vitals and meters | `llm/prefill.py`, `prefill_meter.py` read `/slots`; `parse_spec_counters` and `api/engine.py` read `llamacpp:*` metrics | Gufo keeps those `/slots` fields and `llamacpp:*` counters; add `gufo_slot_*` per-session rates and the `gufo_shared_state_*` gauges to the vitals and the pool sheet |
| Perplexity job | Supervisor one-shot on the flash-next image | Stays on llama.cpp as the quality reference; G6 compares against it |
| PWA | `LocalEngineCard`, `FlashModelSheet`, `KvPoolSheet`, `EngineBanner` | A third engine option, the pool size picker (1M / 1.5M / 2M), the cache budgets, and the shared-state gauges |

## 5. Waves

### G0 — Measure on the box, before any product code ◻️
A supervisor one-shot, like the perplexity job: stop the pooled engine under the switch hold,
run Gufo from a pinned upstream image against the installed `qwen4-35b-a3b` files, restart the
previous engine. Driven from the debug console, no terminal. It runs `gufo bench` (prefill and
decode at depth 0 / 8k / 32k, with and without MTP), then `gufo serve` with 14 x 1M sessions to
read the shared-state size, device memory and load time from its log, then the same with klein
loaded. **Exit:** prefill at least 2x ours at 32k, speculative decode at least 1.5x ours on short
code, the 14 x 1M load succeeds, and the measured per-token state agrees with §3 within 15%.
Otherwise the plan stops here and records why.

### G1 — The pool patch ◻️
The `--shared-state-tokens` patch and its tests, in a fork branch built and tested in Gufo's own
CI shape, then a PR to `gufo-org/gufo`. Carried in `deploy/patches/gufo/` and applied by the
image build until a release contains it. **Exit:** on the box, a 2M cap over 14 sessions loads
with the same weights whether or not klein is resident, and `/props` reports
`max_prompt_tokens` at the per-session context.

### G2 — Image, engine and catalog ◻️
`Dockerfile.gufo` (Gufo at a pinned commit plus the carried patch, llama-swap at the flash-next
pin, a version check like flash-next's), the compose service, the third engine in
`engine.py`, the supervisor and the deploy scripts, the `render()` branch and its golden file,
the gufo flag allowlist, the catalog entry with `weights_from` and the BF16 projector, and its
footprint. The switch's smoke test (text, tool call, image) runs against it. **Exit:** from the
PWA, Ops → Engine switches to Gufo and back with rollback proven by a forced failed smoke.

### G3 — Requests and routing ◻️
No slot pinning on gufo entries; prefix store, guard, keeper and slot probe off; the field
contract test; the error mapping; role caps against `max_prompt_tokens`; render admission
subtracting Gufo's outstanding promise. **Exit:** a jerv chat, a plan run, ingest, research and
jcode all complete on Gufo with no 400 in the gateway log, and a klein render beside a long
chat neither crashes nor stalls the chat past its retry.

### G4 — Cache and Ops ◻️
`--cache-ram-bytes` and `--cache-disk-bytes` as owner settings (the disk one reuses the F4
conversation budget, default 40 GB), the pool size picker, and Gufo's cache and shared-state
gauges on the vitals and the pool sheet. **Exit:** a 200k-token chat reopened after an engine
restart reports `cache_n` close to its prompt, and the second turn of a long chat starts
writing within a few seconds.

### G5 — Speculation ◻️
MTP on by default from G2; this wave adds DFlash2: a second weight source on a catalog entry
(downloader, `resolve_weight`, `weights_size_gb`, the renderer), the drafter at its pinned
revision, and an effort-independent switch between `mtp` and `dflash2` in Ops. **Exit:** both
measured on the box on short code, prose, an 8k and a 32k prompt, and the faster one becomes the
default.

### G6 — Qualify, then make it the default ◻️
The quality checks from `FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q3 on Gufo against the llama.cpp
reference: tool-call round trip, JSON schema, photo caption, screenshot OCR, needle in a
haystack at 128k and 1M, the existing ingest and analysis evals, a 60-minute soak with klein
renders interleaved. **Exit:** quality within noise of the reference, no crash in the soak, and
the owner picks Gufo as the default engine for Qwen4. The llama.cpp engine stays installed as
the fallback.

## 6. Risks

- **Pre-1.0 churn.** Gufo ships often and may break flags in a minor release. We pin a commit,
  and the render golden file plus the switch's smoke test catch a broken flag before the owner
  sees it.
- **The patch is not merged upstream.** We carry it; it touches one function and one option, so
  a rebase is small. If upstream takes a different shape, we follow it.
- **F16 K/V doubles the pool's cost.** If 2M plus ComfyUI is too tight in G0, the owner picks
  1.5M, or we propose a K/V quantization upstream, which is a much larger change.
- **ROCm on this box.** Gufo's history includes HIP-only stalls on other engines. G0 and the G6
  soak are the checks, and the llama.cpp engine is one switch away.
- **Lost features.** The Q8 engram table and per-role slot pinning go away on this engine.
  Neither is a user-visible feature on its own: the first is a small quality gain, the second a
  cache strategy Gufo replaces.
- **Video input** is no better or worse: neither engine accepts native video for Qwen4.

## 7. Not in this plan

Flash-Next on Gufo, Gufo's other services (speech, image, embeddings, reranking), two machines
over USB4, and text LoRA adapters. Each is a later decision once Qwen4 runs well here.
