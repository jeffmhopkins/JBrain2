# Gufo engine: Qwen4-35B-A3B on a Strix Halo engine, with a patched shared pool

> **Status:** Scheduled · **Last verified:** 2026-12-17 · **Waves:** G0◻️ G1◻️ G2◻️ G3◻️ G4◻️ G5◻️ G6◻️

The owner asked on 2026-12-17, after a day of slow full-page rewrites and a 226k-token chat
that took minutes to re-read, whether Qwen4 should move to [Gufo](https://github.com/gufo-org/gufo).
The research reply recommended it as a switchable engine rather than a straight swap. The owner
then asked for this plan: "make a plan to build an engine around this", and "I think I would
want to see if we could patch the 2M pool into it". It is the evidence the Flash-Next plan's F5
("custom engine track, evidence-gated", `FLASH_NEXT_ENGINE_PLAN.md` §6) was waiting for, and
it replaces F5 for Qwen4. Flash-Next stays on llama.cpp.

Figures are marked as Gufo's published numbers, our measurements, or *estimates*. References
into Gufo's source are to commit `f3ed1488` (v0.43.0 plus a day). G0 replaces the published
numbers and the estimates with measurements from the box before the engine is built.

## 1. What Gufo is

An MIT-licensed C++/HIP inference server for one machine, Strix Halo (`gfx1151`, 128 GB), by
the author of the kyuz0 toolbox our flash-next image builds on (the repo moved from
`kyuz0/gufo` to `gufo-org/gufo`). It now ships tagged releases (v0.43.0 on 2026-12-17) under
semver before 1.0, so a minor release may break the command line. It serves Qwen4-35B-A3B from
the Unsloth GGUF release we pin (`unsloth/Qwen4-35B-A3B-GGUF` UD-Q4_K_XL at revision
`400b9113`, our `_QWEN4_HF_REVISION`; Gufo's `src/models/qwen4_35b_a3b/models.lock.json`
carries the file hashes) and speaks the OpenAI API plus llama-server's `/slots`, `/metrics`,
`/props` and `/tokenize`. It runs behind llama-swap with `/ready` as the check.

### What it would buy (Gufo's published numbers against ours)

| | Ours, llama.cpp Vulkan, `qwen4-35b-a3b-q8e`, 2M x 14 (measured 2026-12-12) | Gufo Q4 (published, ROCm) |
|---|---|---|
| Prefill | 820-970 tok/s at 8k-32k | 3,300-3,640 tok/s at 0-32k |
| Decode, one user, no speculation | 53-63 tok/s | 57-60 tok/s |
| Decode, one user, speculation | MTP a loss (45-60, 48-52% acceptance) | MTP 125, DFlash2 135; 4.0-4.5 tokens per step |
| Decode, 8 users together | not measured | MTP 220, DFlash2 242 |

Prefill is the 226k chat (*estimate*, extrapolated from the 32k rates: about 4 minutes on ours,
about 75 s on Gufo; neither engine has been measured that deep). Speculative decode is the
full-page rewrite. Gufo checks greedy speculative output token for token against plain
decoding, so the gain is not paid for in output quality. Gufo has published no Qwen4 run above
262,144 tokens, so the 1M context is a G0 check.

Sources: Gufo's `docs/models/qwen4-35b-a3b.md` and
`docs/internal/models/qwen4-35b-a3b/BENCHMARKS.md` (2026-12-07 and 2026-12-13 runs); ours,
`FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q1b.

### How it differs from what we built around llama-server

| Our machinery (llama.cpp) | Gufo | Consequence |
|---|---|---|
| One `--kv-unified` 2M-cell pool shared by 14 slots | `--sessions N --context C`, one context for every session. A session's K/V lives in demand-mapped regions: a virtual range for the full context, backed by 2 MiB pages only as rows are written (Gufo `docs/internal/state-memory.md`). When N sessions do not all fit at full context, they **share** the K/V memory of those that do (`mem::FitSessions`, `src/runtime/mem/account.cpp`): admission reserves prompt + 8,192 output tokens, reclaim drops idle sessions' frontiers cheapest-first, then requests queue | The pool exists for K/V. Two things stop it being our 2M pool: its size comes from device memory free at load, and some per-session state that grows with the context is reserved for every session up front instead of shared (§3) |
| Role-pinned slots by `id_slot`, a router placer, a pool guard that erases slots | No slot pinning. Any session serves any request; the cache restores the longest exact prefix checkpoint into whichever session takes it | Our placer, guard, keeper and prefix store are switched off on this engine, not ported |
| `KvPrefixStore`: a warm prefix per role, conversations saved to disk through slot save/restore and a carried patch | A RAM cache of prefix checkpoints (`--cache-ram-bytes`; a checkpoint shares pages with the live session rather than copying them) and a disk tier (`--cache-disk`, `--cache-disk-bytes`, `--cache-disk-max-age`) that survives restarts | Same outcome, its own way; the owner's disk budget maps to `--cache-disk-bytes` |
| q8_0 K/V | F16 K/V only (`executor.cpp` `DeclareSessionState`) | 2M tokens of K/V cost about 44 GiB, against about 35 GB for our q8_0 pool (measured 1M→2M growth, `local_catalog._QWEN4_KV_GB_PER_128K`) |
| `qwen4-35b-a3b-q8e`: Q4 GPU weights with the Q8_0 engram table (`--ple`) | UD-Q4_K_XL or UD-Q8_K_XL, each with its own table, read from the model file per token (not GPU-resident) | Back to the shipped IQ4_NL table on Q4 (Unsloth KLD 0.0375 against 0.0352). Shard 2 must be on disk |
| Vulkan, `/dev/dri` | ROCm 10.1/HIP: `/dev/kfd` and `/dev/dri`, video/render groups, unlimited memlock; `/dev/accel/accel0` only for `--npu`, which we do not use | ComfyUI already runs on ROCm beside it |
| Unknown request fields | Ignored silently; only a short list (`logit_bias`, `samplers`, `draft_*`, `xtc_*`, `dry_*`, `n` ≠ 1, `ignore_eos`) is rejected (`src/serving/text/sampling_request.hpp`, `src/protocol/chat_request/src/chat.rs`) | `id_slot` is harmless; `reasoning_budget_message` is dropped without an error. Our checks test behavior, not just status codes |

## 2. Decisions

| Decision | Choice |
|---|---|
| Engine shape | A **third engine**, `gufo`, beside `standard` and `flash-next`: its own compose service and profile, its own image, its own llama-swap config, chosen in Ops → Engine. The switch (drain → stop → start → smoke → rollback, `engine_switch.py`) is reused, after its flash-next-only model pick is generalized to "an engine with a sole model" (§4). Never co-resident with either other engine. |
| Model | Qwen4-35B-A3B UD-Q4_K_XL, a new catalog entry `qwen4-35b-a3b-gufo` with `engine="gufo"` and a `weights_from="qwen4-35b-a3b"` link: it reuses that entry's folder (shard 1 and the IQ4_NL table) and adds the BF16 projector and the drafter in its own folder. Installing it installs the base entry too, and pruning keeps the base while the gufo entry is installed. On a box that serves only `q8e`, that is an 11.5 GB download for shard 2. Q8_K_XL later, if G6 asks for it. |
| Fallback | The llama.cpp pooled engine and every one of its settings stay as they are. The owner switches back in Ops → Engine with no deploy. |
| Image | Gufo **built from source at a pinned commit** in `deploy/Dockerfile.gufo` on ROCm 10.1 / GCC 16.2 (Gufo's toolchain), with `-DGUFO_EXTENSIONS_FROM_LOCK=ON`, Gufo's ROCm queue-residency patch (`.devops/nix/patches/rocr-fixed-cwsr-rocm10.patch`, which keeps GPU queues resident under memory pressure, the ComfyUI case) and our pool patches (§3), plus llama-swap at the flash-next pin. Not the upstream `gufo-runtime:latest`: we carry patches and pin everything. |
| Pool | The owner's 2M, over 14 sessions at a 1M context, once the G1 patches land. As a setting, the pool size is 1M / 1.5M / 2M in the PWA, because at F16 the pool is the largest memory cost on the box (§3). |
| Images | On, through the BF16 projector. Gufo loads a projector it finds in the shard's folder or its parent even without `--mmproj` (`src/families/qwen/vision/encoder.hip`), so the projector lives in the gufo entry's own folder, never the shared one. |
| Speculation | MTP from the model's own head first (no extra file). DFlash2 (a 240 MB drafter from `gufo-org/Qwen4-35B-A3B-DFlash2-GGUF`) in G5, once a catalog entry can take a file from a second repository. |
| Upstream | The pool patches are written to land upstream (core memory work, which Gufo's CONTRIBUTING.md welcomes). Opening the PR on `gufo-org/gufo` is an outside post, so it waits for the owner's yes; until a release carries the patches, our image applies them from `deploy/patches/gufo/`. |
| Dev setup | None. Gufo builds only inside the image on the box; CI builds no engine image, and no local toolchain is added, so `scripts/dev-setup.sh` and `deploy/ensure-build-tools.sh` do not change. |

## 3. The 2M pool

### What exists

For Qwen4 the runner (`src/families/qwen/qwen4exp_engine/runner.cpp` `ResourceClaim`) reports
a session's bytes, the demand-mapped part of them, and a **capacity**: device memory free at
load less deferred scratch. `FitSessions` gives N sessions a shared cap of
`full_sessions x session_bytes - N x fixed`, with `full_sessions = capacity / session_bytes`,
and returns early with no sharing when all N fit. Everything in a session's bytes that is not
demand-mapped counts as **fixed**, reserved for every session at creation.

### Why 14 x 1M does not load today (*estimates* from the source)

| Per session at a 1M context | Shared? | GiB |
|---|---|---|
| K/V: 10 attention layers x 2 heads x 256 x F16 x (K + V) = 20 KiB/token, + 2 KiB for the MTP layer when speculating | yes, demand-mapped | 22 |
| Vision rows: context x (hidden 2048 x 4 B + 12 B) = 8 KiB/token, whenever the projector is loaded (`engine.cpp` `Model::SessionBytes`) | **no** | 8.0 |
| Pooled indexer keys (`block_k`, backed whole at creation): (1M / 4) x 128 x F16 x 11 layers | **no** | 0.7 |
| Indexer ring, recurrent and convolution state, speculative rollback rows | no | ~0.2 |

So each session holds about **8.9 GiB fixed** at 1M with images on (about 0.9 GiB with images
off). Fourteen of them need about 125 GiB before any K/V, and the load is refused.

### The patches (G1)

- **P1, fix the pool's size.** A server option, `--shared-state-tokens T`, so the shared cap is
  T tokens of demand-mapped state, computed from the runner's claim (`demand_bytes x T /
  context`, rounded up to pages) before any session exists. It applies even when all sessions
  would fit (today's early return), is refused if `N x fixed` plus the cap exceeds capacity,
  and also caps the other places that size from free memory: Qwen4's copy-verification width
  (its own `FitSessions` call in `runner.cpp`/`runner.hpp`) and the n-gram table placement.
  It adds a `gufo_shared_state_mapped_bytes` gauge, so the vitals can show how much of the cap
  is backed. Plumbing: the Rust CLI (`src/cli/dispatch`), `serve_request.cpp`,
  `text_serve_launch`, the backend load and the `TextRunnerPool` constructor.
- **P2, share what grows with the context.** Move the vision rows and the pooled indexer keys
  from per-session fixed state into demand-mapped regions charged to the same session account,
  so they grow with the tokens written and come out of the shared cap. Fixed state falls to
  about 0.2 GiB a session, and a 2M pool means 2M tokens of everything, not 2M of K/V plus 14
  full contexts of the rest. The pooled keys are already a region (`kWhole`), so that half is a
  kind change and its restore path; the vision rows need the same treatment in the vision path.
  P2 is the larger change, and Gufo's Qwen4 greedy output checks must stay identical.

*Estimate* of size: P1 a few hundred lines with tests, P2 larger. The accounting side lives in
`src/runtime/mem`, which is HIP-free, so those unit tests run in the image build.

### What the pool costs after G1 (*estimates*)

With P2, a token in the pool costs about 22 KiB (K/V) + 8 KiB (vision rows) + 0.7 KiB (pooled
keys), about **31 KiB, so 2M is about 59 GiB**. With images off it would be 23 KiB and 44 GiB.

| Gufo Q4, images on, 14 sessions, GiB | 2M | 1.5M | 1M |
|---|---|---|---|
| Resident weights (shard 1 with the MTP head; the 10.7 GiB n-gram table is read from the SSD) | 23.0 | 23.0 | 23.0 |
| Projector, drafter | 1.1 | 1.1 | 1.1 |
| Shared pool | 59 | 44 | 30 |
| Fixed state (14 x ~0.2), deferred scratch | ~4 | ~4 | ~4 |
| RAM prefix cache (owner-set; a checkpoint of a live session shares its pages, a cold one is up to ~31 GiB at 1M) | 16 | 16 | 16 |
| **Total** | **~103** | **~88** | **~74** |

The GPU can map about 108 GiB on this box (MemTotal less the 16 GiB host reserve,
`docs/runbooks/STRIX_HALO_SETUP.md`). Today's `qwen4-35b-a3b-q8e` at 2M x 14 measured 87 GB of
GTT. So: **at F16, a 2M pool with images on uses nearly the whole box**, and klein (25 GiB
co-load) fits only beside the 1M pool. The 2M pool and klein together need a quantized K/V cache
in Gufo (§6), which is not in this plan. The pool picker shows what each size leaves for
ComfyUI, and the owner chooses.

### ComfyUI beside a demand-mapped pool

Pages the pool has promised but not yet backed look free to the kernel, and ComfyUI's admission
(`image_gen/render.py` `_admit`) measures free memory. If a render takes them, Gufo refuses new
requests with 503 `insufficient_memory`, and a running request that cannot back its next page
fails with "state memory exhausted" (`src/runtime/hip/state_region.cpp`). So on this engine,
render admission takes the smaller of measured free memory and what the residency ledger leaves,
where Gufo is booked at its full footprint including the whole cap. Model loads already work this
way (`llm/admission.py` `_available_gb`); renders gain it on this engine.

## 4. Seams in this repo

Paths are under `backend/src/jbrain` unless shown otherwise.

| Seam | Today | On the gufo engine |
|---|---|---|
| Engine identity | `llm/engine.py` `Engine`, `SERVICE`, `CONFIG_FILE`, `LABEL`; `supervisor/.../gateway.py` `ENGINE_SERVICES`; `app.py` one-engine guard; `coder_host.py` `SMOKE_TARGET_SERVICES`; `frontend/src/api/client.ts` `EngineId` | `gufo` added to each; the guard covers three |
| Sole model and switch | `local_catalog.flash_models`, `served_flash_model`, `sole_model`, `remap_for_engine`, `load_blocked_reason` assume every non-standard engine is flash-next; `engine_switch.py` branches on `FLASH_NEXT` for the model pick, the installed check and `llm_local_flash_model`; `engine_effort.levels_for` | Generalized to "engines with a sole model", each with its own selected-model setting; the switch picks, checks and remaps per engine |
| Per-engine effort | Migration `0220_llm_engine_effort` constrains `engine IN ('flash-next')` | A migration widening the check to `gufo`, with its RLS test as the table rule requires |
| Compose and image | `deploy/docker-compose.yml` `flash-next` service; `deploy/Dockerfile.flash-next` | A `gufo` service and profile: `/dev/kfd` + `/dev/dri`, video/render groups, `memlock: -1`, `restart: on-failure` (Gufo exits 75 on a GPU reset), weights read-only, a writable cache-disk volume. `deploy/Dockerfile.gufo` (§2) |
| Selecting, building, stopping | `deploy/local-engine.sh`; `update-inner.sh` (including its hardcoded `rm -sf local-llm flash-next`); `local-models-sync.sh` (`for svc in local-llm flash-next`, `--engine`); `rebuild-inner.sh` and `refresh-inner.sh` (`local-llm\|flash-next)` cases) | Each learns the third engine, so a gufo rebuild never starts beside a live engine. Ops → Update builds the image when a gufo entry is installed or queued |
| Launch line | `llm/llama_swap_config.py` `render()`, plus `launch_line`, `served_shape_from_config` and `served_pool_cells_from_config` (read by `cli.py`), all llama-server flags | A `gufo` branch: `gufo serve --host 127.0.0.1 --port ${PORT} llm --model <shard 1> --served-model-name … --sessions 14 --context 1048576 --shared-state-tokens … --mmproj … --speculative mtp --cache-ram-bytes … --cache-disk … --cache-disk-bytes …`, `checkEndpoint: /ready`, a long `healthCheckTimeout`; the readers parse it; a golden file pins it |
| Operator flags | `llm/launch_flags.py` `EXTRA_ARG_FLAGS` (llama-server only) | A separate gufo allowlist with bounds: `--speculative`, `--reasoning-budget`, `--max-pending`, `--stall-timeout-ms`, the cache flags |
| Catalog and memory | `llm/local_catalog.py` `_qwen4`, `footprint_gb`, `load_footprint_gb`, `declared_gb`; `llm/residency.py` | `qwen4-35b-a3b-gufo` with footprint terms from §3 (weights, pool, fixed per session, cache RAM, projector); no checkpoint or `-cram` terms |
| Weights | `download-local-weights.sh` takes every file from one `hf_repo`; `resolve_weight`, `unresolved_ids`; `local_weights.weights_size_gb`; `prune-local-weights.sh` keeps installed ids | `weights_from` honored by the sync, the resolver, the size and the prune keep-set; G5 adds a second source for the drafter |
| Pool shape and pinning | `local_catalog.pool_of`/`effective_pool` give the `KvPool` that the router (`_place`), `openai_compat._apply_slot`, `local_gateway.slot_for`, `openai_slot_fit` and the pool-size routes all use | The gufo entry **keeps a `KvPool`** (Qwen4's roles, caps and the 2M size, so role caps, `openai_slot_fit` and the size picker keep working) with a new catalog flag, `pins_slots=False`. Pinning (`_apply_slot`, `slot_for`, `_place`), the guard and slot erase are gated on `pins_slots`, not on `pool_of` |
| Prefix store and keeper | `llm/kv_prefix.py` `_eligible` gates on catalog restore flags, not the pool; `warm_keeper.py` calls `restore_if_lost`; the F4 conversation save; `slot_probe.py` | All gated on `pins_slots` too, so nothing calls slot save, restore or erase on Gufo; a test asserts no `/slots/{id}?action=` request reaches it |
| Role caps | `slot_roles.admit` under a pool | Unchanged, and the gateway also refuses a prompt above `/props` `max_prompt_tokens` before sending it |
| Request fields | Effort via `chat_template_kwargs` (`apply_local_reasoning`, with `QWEN4_EFFORT_LEVELS`), `preserve_thinking`, `reasoning_budget_tokens`, `response_format` json_schema strict | Gufo reads all of these (`src/protocol/chat_request/src/reasoning.rs`); `reasoning_budget_message` is ignored, so it is not sent |
| Errors | `llm/retry.py` retries every status ≥ 500 | On gufo: retry 429 and 503 (`memory_pressure`, `insufficient_memory`, loading, `device_lost`) with backoff; never retry 507 `insufficient_memory_permanent` or 413 |
| Vitals and meters | `llm/prefill.py` reads the first busy slot when nothing is pinned; `prefill_meter.py` matches `id_task`; `parse_spec_counters` reads `llamacpp:*` including `n_decode_total`; `api/engine.py` reads `llamacpp:predicted_tokens_seconds` | Prefill progress matched by `id_task`, never "first busy"; tokens per step from Gufo's speculative counters (it exports no `n_decode_total`); the `gufo_slot_*` per-session rates and `gufo_shared_state_*` gauges on the vitals and the pool sheet |
| Model-id allowlists | `agent/readtools.py` `CANVAS_MODELS`, `agent/grounding.py`, `growbot/server/serve.py`, `deploy/coder/record_tools.py` | Derived from the catalog's Qwen4 family instead of listed ids, so the new id keeps canvas tools and grounding |
| Debug routes | `api/debug.py` engine, load, extra-args, slot-probe, kv-prefix, perplexity | Engine switch gains an owner-token fault injection (`fail_smoke`) so rollback can be proven from the console; perplexity stays on the llama.cpp image as the quality reference |
| PWA | `LocalEngineCard`, `FlashModelSheet`, `KvPoolSheet`, `EngineBanner`; `frontend/src/engineState.ts` `OTHER_ENGINE` is a two-way toggle bound to `docs/mocks/engine-switch/a-segmented-toggle.html` | A three-engine selector, mocked first per `docs/reference/DESIGN.md`; the pool size picker showing what each size leaves for ComfyUI; the cache budgets |

## 5. Waves

### G0 — Measure on the box ◻️
A small PR, then a run from the debug console. The PR adds a supervisor one-shot beside the
perplexity job: under the engine-switch hold it stops the pooled engine, pulls Gufo's runtime
image by a digest allowlisted in code (the supervisor pulls it, no terminal), runs it against
the installed Qwen4 files, and restarts the previous engine. An owner-token debug route starts it
and returns its log; tests cover the route, the allowlist and the hold.

The run records: `gufo diagnose` (kernel, firmware, GTT, memlock; any host gap is reported to
the owner as a gap, per CLAUDE.md rule 10); both shards' SHA-256 against Gufo's lock (the box may
hold an MTP-grafted shard 1 and no shard 2, in which case G0 installs `qwen4-35b-a3b` first);
`gufo bench` prefill and decode at depth 0 / 8k / 32k, with and without MTP; a `gufo serve` load
at 1M context with the projector, at the largest session count that fits, reading per-session
and shared state from its load log; one request longer than 262,144 tokens; the same load with
klein resident. **Exit:** prefill at least 2x ours at 32k, speculative decode at least 1.5x ours
on short code, a 1M request completes correctly, and the logged per-token and per-session state
is within 15% of §3. Otherwise the plan stops here and records why.

### G1 — The pool patches ◻️
P1 and P2 (§3) with unit tests in Gufo's `src/runtime/mem` tests, and Gufo's Qwen4 greedy
output checks unchanged, carried in `deploy/patches/gufo/` with an apply-once script like
`apply-llama-patches.sh`. Offered upstream once the owner agrees. **Exit:** the patches apply to
the pinned commit and their HIP-free tests pass in the image build stage; the on-box proof is
G2's.

### G2 — Image, engine and catalog ◻️
`Dockerfile.gufo`, the compose service, the third engine everywhere §4 lists it (identity, sole
model and switch, deploy scripts, effort migration), the `render()` branch and its golden file,
the gufo flag allowlist, the catalog entry with `weights_from` and `pins_slots=False`, its
footprint, the model-id allowlists, the `fail_smoke` debug fault injection, and the
three-engine PWA selector from its new mock. **Exit**, from the PWA and the debug console:
Ops → Engine switches to Gufo and back; a forced smoke failure rolls back; the patched engine
loads 2M x 14 x 1M with the projector, and `/props` reports `max_prompt_tokens`.

### G3 — Requests and routing ◻️
Pinning, the guard, the prefix store, the keeper and the slot probe off under `pins_slots`; the
request-field shaping; the error mapping; the prefill meter by `id_task`; render admission
from the ledger. Unit tests for each, plus an owner-token debug probe that sends every request
shape we build to the live engine and checks behavior: effort changes the reasoning length,
thinking off returns none, a JSON-schema answer parses, a tool call round-trips, an image is
described. **Exit:** a jerv chat, a plan run, ingest, research and jcode complete on Gufo with
no 4xx in the gateway log, and a klein render beside a long chat on the 1M pool fails neither.

### G4 — Cache and Ops ◻️
`--cache-ram-bytes` and `--cache-disk-bytes` as owner settings (the disk one reuses the F4
conversation budget, default 40 GB), the pool size picker, and the shared-state and cache gauges
on the vitals and the pool sheet. **Exit:** a 200k-token chat reopened after an engine restart
reports `cache_n` close to its prompt, and the second turn of a long chat starts writing within
a few seconds; the startup log carries no `ram_budget_below_context` warning at the chosen size,
or the owner has accepted it.

### G5 — Speculation ◻️
MTP is on from G2. This wave adds DFlash2: a second weight source on a catalog entry
(downloader, `resolve_weight`, `weights_size_gb`, the renderer), the drafter at its pinned
revision, and an Ops switch between `mtp` and `dflash2`. **Exit:** both measured on the box on
short code, prose, an 8k and a 32k prompt, and the faster one becomes the default.

### G6 — Qualify, then make it the default ◻️
The quality checks from `FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q3 on Gufo against the llama.cpp
reference: tool-call round trip, JSON schema, photo caption, screenshot OCR, needle in a
haystack at 128k and 1M, the existing ingest and analysis evals, a 60-minute soak with klein
renders interleaved. **Exit:** quality within noise of the reference, no crash in the soak, and
the owner picks Gufo as the default engine for Qwen4. The llama.cpp engine stays installed as
the fallback.

## 6. Risks

- **The 2M pool at F16 is nearly the whole box.** With images on it is about 103 GiB. If that
  leaves too little, the owner runs 1.5M or 1M. The real fix is a quantized K/V cache in Gufo
  (q8 K/V would bring 2M to about 40 GiB with P2), a larger upstream change than P1 and P2,
  proposed separately if G6 wants 2M beside ComfyUI.
- **P2 is real engine work.** If it does not hold Gufo's quality bar, the fallback is P1 alone
  with a smaller per-session context or fewer sessions (G0 measures which shapes load), or
  images off on this engine.
- **Pre-1.0 churn.** Gufo ships often and may break flags in a minor release. We pin a commit;
  the render golden file and the switch's smoke test catch a broken flag before the owner sees it.
- **Carried patches.** Until upstream takes them, every pin bump rebases P1 and P2.
- **ROCm on this box.** G0's `gufo diagnose` and the G6 soak are the checks, and the llama.cpp
  engine is one switch away. Gufo wants a GTT of MemTotal less 4 GiB for its RAM cache to borrow
  pages; ours is less 16. If that matters, it is a host step the PWA cannot do, so it is raised
  with the owner as a gap, not worked around.
- **Lost features.** The Q8 engram table and per-role slot pinning go away on this engine. The
  first is a small quality gain; the second is a cache strategy Gufo replaces.
- **Video input** is no better or worse: neither engine accepts native video for Qwen4.

## 7. Not in this plan

Flash-Next on Gufo, Gufo's other services (speech, image, embeddings, reranking), two machines
over USB4, text LoRA adapters, and a quantized K/V cache in Gufo. Each is a later decision once
Qwen4 runs well here.
