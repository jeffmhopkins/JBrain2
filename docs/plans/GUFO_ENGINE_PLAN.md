# Gufo engine: Qwen4-35B-A3B on a Strix Halo engine, with a patched shared pool and the Q8 engram

> **Status:** Scheduled · **Last verified:** 2026-12-17 · **Waves:** G0◻️ G1◻️ G2◻️ G3◻️ G4◻️ G5◻️ G6◻️

The owner asked on 2026-12-17, after a day of slow full-page rewrites and a 226k-token chat
that took minutes to re-read, whether Qwen4 should move to [Gufo](https://github.com/gufo-org/gufo).
The research reply recommended it as a switchable engine rather than a straight swap. The owner
then asked for this plan: "make a plan to build an engine around this", "I think I would want
to see if we could patch the 2M pool into it", and "I want to do the engrams the same way too":
keep serving the Q8_0 engram table beside the Q4 weights, as `qwen4-35b-a3b-q8e` does today.
It is the evidence the Flash-Next plan's F5 ("custom engine track, evidence-gated",
`FLASH_NEXT_ENGINE_PLAN.md` §6) was waiting for, and it replaces F5 for Qwen4. Flash-Next stays
on llama.cpp.

Figures are marked as Gufo's published numbers, our measurements, or *estimates*. "M" tokens
are binary (1M = 1,048,576, our pool's 2M = 2,097,152). Gufo source paths are relative to its
repository at commit `f3ed1488` (v0.43.0 plus a day), written as `gufo:path`. G0 replaces the
published numbers and the estimates with measurements from the box before the engine is built.

## 1. What Gufo is

An MIT-licensed C++/HIP inference server for one machine, Strix Halo (`gfx1151`, 128 GB), by
the author of the kyuz0 toolbox our flash-next image builds on (the repo moved from
`kyuz0/gufo` to `gufo-org/gufo`). It now ships tagged releases (v0.43.0 on 2026-12-17) under
semver before 1.0, so a minor release may break the command line. It serves Qwen4-35B-A3B from
the Unsloth GGUF release we pin (`unsloth/Qwen4-35B-A3B-GGUF` UD-Q4_K_XL at revision
`400b9113`, our `_QWEN4_HF_REVISION`; `gufo:src/models/qwen4_35b_a3b/models.lock.json` carries
the file hashes) and speaks the OpenAI API plus llama-server's `/slots`, `/metrics`, `/props`
and `/tokenize`. It runs behind llama-swap with `/ready` as the check.

### What it would buy (Gufo's published numbers against ours)

| | Ours, llama.cpp Vulkan, `qwen4-35b-a3b-q8e`, 2M x 14 (measured 2026-12-12) | Gufo Q4 (published, ROCm) |
|---|---|---|
| Prefill | 820-970 tok/s at 8k-32k | 3,300-3,640 tok/s at 0-32k |
| Decode, one user, no speculation | 53-63 tok/s | 57-60 tok/s |
| Decode, one user, speculation | MTP a loss (45-60, 48-52% acceptance) | MTP 125, DFlash2 135; 4.0-4.5 tokens per step |
| Decode, 8 users together | not measured | MTP 220, DFlash2 242 |

So prefill is about 3.5-4x ours, and speculative decode about 2x. Prefill is the 226k chat
(*estimate*, extrapolated from the 32k rates: about 4 minutes on ours, about 75 s on Gufo;
neither engine has been measured that deep). Speculative decode is the full-page rewrite. Gufo
checks greedy speculative output token for token against plain decoding, so the gain is not
paid for in output quality.

Sources: Gufo's
[model page](https://github.com/gufo-org/gufo/blob/f3ed1488037064e961a484f3bed72d3aa7d779d5/docs/models/qwen4-35b-a3b.md)
and [benchmarks](https://github.com/gufo-org/gufo/blob/f3ed1488037064e961a484f3bed72d3aa7d779d5/docs/internal/models/qwen4-35b-a3b/BENCHMARKS.md)
(2026-12-07 and 2026-12-13 runs); ours, `FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q1b.

### How it differs from what we built around llama-server

| Our machinery (llama.cpp) | Gufo | Consequence |
|---|---|---|
| One `--kv-unified` 2M-cell pool shared by 14 slots | `--sessions N --context C`, one context for every session. A session's K/V lives in demand-mapped regions: a virtual range for the full context, backed by 2 MiB pages only as rows are written (`gufo:docs/internal/state-memory.md`). When N sessions do not all fit at full context they **share** the K/V memory (`gufo:src/runtime/mem/account.cpp` `FitSessions`): admission reserves prompt + 8,192 output tokens, reclaim drops idle sessions' frontiers cheapest-first, then requests queue | The pool exists for K/V. Two things stop it being our 2M pool: its size comes from device memory free at load, and two kinds of per-session state are reserved for every session up front instead of shared (§3) |
| Role-pinned slots by `id_slot`, a router placer, a pool guard that erases slots | No slot pinning. Any session serves any request; the cache restores the longest exact prefix checkpoint into whichever session takes it | Our pinning, guard, keeper and prefix store are switched off on this engine, not ported |
| `KvPrefixStore`: a warm prefix per role, conversations saved to disk through slot save/restore and a carried patch | A RAM cache of prefix checkpoints (`--cache-ram-bytes`) and a disk tier (`--cache-disk`, `--cache-disk-bytes`, `--cache-disk-max-age`) that survives restarts | Same outcome, its own way; the owner's disk budget maps to `--cache-disk-bytes` |
| q8_0 K/V | F16 K/V only (`gufo:src/families/qwen/qwen4exp_engine/rocm/executor.cpp` `DeclareSessionState`) | 2M tokens of K/V cost about 44 GiB, against about 35 GB for our q8_0 pool (measured 1M→2M growth, `local_catalog._QWEN4_KV_GB_PER_128K`) |
| `qwen4-35b-a3b-q8e`: Q4 GPU weights with the Q8_0 engram table through `--ple` | UD-Q4_K_XL with its IQ4_NL table, or UD-Q8_K_XL with its Q8_0 table, each read from its own model file. The table kernel already reads IQ4_NL, Q8_0 and BF16 (`gufo:src/families/qwen/qwen4exp_model/weights.cpp`), but there is no option to take the table from another file | Patch P3 (§3) adds that option, so the Q8 engram carries over |
| A 1M context served as the GGUF declares it | Qwen4's pretraining context is 262,144 (`gufo:src/families/qwen/qwen4exp_model/rope_scaling.hpp`); a larger `--context` is refused without `--enable-yarn`, which applies static YaRN (factor 4 at 1M), and a session re-rotates its cached keys as it crosses 262k, 524k and 786k (`executor.cpp`) | Our 1M runs on Gufo only with YaRN. Gufo measured its accuracy at factors 1.5625-3.875, not 4, so long-context quality is a G0 and G6 gate |
| Vulkan, `/dev/dri` | ROCm 10.1/HIP: `/dev/kfd` and `/dev/dri`, video/render groups, unlimited memlock; `/dev/accel/accel0` only for `--npu`, which we do not use | ComfyUI already runs on ROCm beside it |
| Unknown request fields | Ignored silently. Rejected: settings that would change decoding in ways Gufo does not support (for example `logit_bias`, `samplers`, draft or speculative fields, turned-on `mirostat`/`xtc`/`dry`), `n` ≠ 1, non-text `modalities`, and an unserved model name (`gufo:src/serving/text/sampling_request.hpp`, `gufo:src/protocol/chat_request/src/chat.rs`) | `id_slot` is harmless; `reasoning_budget_message` is dropped without an error. Our checks test behavior, not just status codes |

## 2. Decisions

| Decision | Choice |
|---|---|
| Engine shape | A **third engine**, `gufo`, beside `standard` and `flash-next`: its own compose service and profile, its own image, its own llama-swap config, chosen in Ops → Engine. The switch (drain → stop → start → smoke → rollback, `engine_switch.py`) is reused, after its flash-next-only model pick is generalized to "an engine with a sole model" (§4). Never co-resident with either other engine. |
| Model and weights | A new catalog entry `qwen4-35b-a3b-q8e-gufo` with `engine="gufo"` and `weights_from="qwen4-35b-a3b-q8e"`: it serves the files the box already holds for q8e (Q4 shard 1 and the Q8_0 engram file) and adds only the BF16 projector, in its own folder. Installing it installs q8e too, and pruning keeps q8e while it is installed. A plain-Q4 entry (`weights_from="qwen4-35b-a3b"`, its own IQ4_NL table) is a one-line sibling if G6 wants it. |
| Fallback | The llama.cpp pooled engine and every one of its settings stay as they are. The owner switches back in Ops → Engine with no deploy. |
| Image | Gufo **built from source at a pinned commit with our patches**. Gufo's release build applies a patch to ROCm's own runtime (`gufo:.devops/nix/patches/rocr-fixed-cwsr-rocm10.patch`, keeping GPU queues resident under memory pressure, the ComfyUI case) through its Nix flake, so `deploy/Dockerfile.gufo` builds with that flake in a Nix builder stage (the patched ROCm runtime included), limited to the Qwen4 extension (`-DGUFO_EXTENSIONS`), and copies the result into the runtime stage with llama-swap at the flash-next pin. G1 measures the build on the box; if a Nix build there proves impractical, the fallback is Gufo's runtime image pinned by digest with only the `gufo` binary rebuilt from our patched source against the same ROCm. Never `:latest`. |
| Pool | The owner's 2M, over 14 sessions at a 1M context with YaRN, once the patches land. As an owner setting the pool is 1M / 1.5M / 2M, because at F16 the pool is the largest memory cost on the box (§3). |
| Images | On, through the BF16 projector passed with `--mmproj`, which takes precedence over Gufo's own lookup (it searches the shard's folder and its parent for `mmproj-BF16.gguf`, `gufo:src/families/qwen/vision/encoder.hip`). BF16 because it is the file Gufo's lock pins and its quality report covers; our F16 file is untested there. |
| Speculation | MTP from the model's own head first (no extra file). DFlash2 (a 240 MB drafter from `gufo-org/Qwen4-35B-A3B-DFlash2-GGUF`) in G5, once a catalog entry can take a file from a second repository. |
| Upstream | The patches are written to land upstream (core memory and model-loading work, which Gufo's CONTRIBUTING.md welcomes). Opening a PR on `gufo-org/gufo` is an outside post, so it waits for the owner's yes; until a release carries them, our image applies them from `deploy/patches/gufo/`. |
| Dev setup | No local toolchain is added: Gufo builds only inside the image on the box. CI gains one step that checks the carried patches apply to the pinned commit (`git apply --check`), which needs only git, so `scripts/dev-setup.sh` and `deploy/ensure-build-tools.sh` do not change. |

## 3. The pool and the engram

### What exists

For Qwen4 the runner (`gufo:src/families/qwen/qwen4exp_engine/runner.cpp` `ResourceClaim`)
reports a session's bytes, the demand-mapped part of them, and a **capacity**: device memory
free at load less deferred scratch. `FitSessions` returns early with no sharing when all N
sessions fit at full context. Otherwise it refuses the load if `N > capacity / fixed` or if the
fixed state of all N plus one full context's demand-mapped state exceeds capacity; else it gives
the sessions a shared cap of `max(full_sessions x session_bytes - N x fixed, demand_bytes)`,
with `full_sessions = capacity / session_bytes`. Everything in a session's bytes that is not
demand-mapped counts as **fixed**, reserved for every session at creation.

### Why 14 x 1M does not load today (*estimates* from the source)

| Per session at a 1M context | Shared? | GiB |
|---|---|---|
| K/V: 10 attention layers x 2 heads x 256 x F16 x (K + V) = 20 KiB/token, + 2 KiB for the MTP layer when speculating | yes, demand-mapped | 22 |
| Vision rows: counted as context x (hidden 2048 x 4 B + 12 B) whenever the projector is loaded (`gufo:src/families/qwen/qwen4exp_engine/engine.cpp` `Model::SessionBytes`). The real storage is allocated per image, sized to that image (`gufo:src/families/qwen/vision/device_input.hip`), so this is a worst-case claim, not memory in use | claimed as fixed | 8.0 |
| Pooled indexer keys (`block_k`, backed whole at creation): (1M / 4) x 128 x F16 x 11 layers | no | 0.7 |
| Indexer ring, recurrent and convolution state, speculative rollback rows, the DFlash2 ring | no | ~0.2 |

Each session claims about **8.9 GiB fixed** at 1M with images on (about 0.9 GiB with images
off). Fourteen of them claim about 125 GiB before any K/V, and the load is refused.

### The patches (G1)

- **P1, fix the pool's size.** A server option, `--shared-state-tokens T`, so the shared cap is
  T tokens of demand-mapped state, computed from the runner's claim (`demand_bytes x T /
  context`, rounded up to pages) before any session exists. It applies even when all sessions
  would fit (today's early return), is refused if `N x fixed` plus the cap exceeds capacity,
  and also caps Qwen4's copy-verification width, which runs its own `FitSessions` against free
  memory inside the extension's `CreateRunner`. Since the extension only sees
  `ext::TextRunnerOptions` (`gufo:src/ext/text.hpp`), the option is added there, with the
  extension-API change record Gufo's `tools/ci/check-extension-api.py` requires. Plumbing:
  the Rust CLI (`gufo:src/cli/dispatch`), `serve_request.cpp`, `text_serve_launch`, the backend
  load and the `TextRunnerPool` constructor. The existing `gufo_shared_state_charged_bytes` and
  `_reclaimable_bytes` gauges become visible once sharing is forced, so no new gauge is needed.
  The n-gram table placement, which copies the table into RAM only on slow storage, is left
  alone: on the SSD it stays read from the file.
- **P2, stop reserving what a session may never use.**
  - *Vision rows:* take the worst-case vision term out of the per-session claim, and charge each
    image's actual embedding bytes against the shared cap when the image is admitted (a ledger
    reservation like admission's), so an image-heavy prompt waits for room instead of running
    out of memory. Accounting work, not new regions.
  - *Pooled indexer keys:* change `block_k` from a whole region to a demand-mapped one
    (`kContext`, `tokens_per_row = compress_ratio`), including `EnsureKv`, which today backs
    pooled keys whole after a restore (`executor.cpp`). The restore path already shares pooled
    pages (`gufo:src/families/qwen/qwen4exp_engine/continuation_adapter.cpp`).
  - Fixed state falls to about 0.2 GiB a session. Gufo's Qwen4 greedy output checks must stay
    identical.
- **P3, the Q8 engram table.** A model option, `--ngram-table PATH`, that binds
  `per_layer_token_embd.weight` from a separate GGUF in place of the one in shard 2: the reader
  maps the file as one more region, so the disk reader addresses its rows the same way as a
  shard's, and the binder keeps today's checks (row count covers every head, type IQ4_NL, Q8_0
  or BF16). Shard 2 is then not needed at all. It goes through `ext::TextRunnerOptions` with
  its own change record, like P1. G0 first confirms Unsloth's `engram/…-Q8_0.gguf_file` is a
  GGUF that holds that tensor (llama.cpp's `--ple` reads it as one).

*Estimate* of size: P1 and P3 a few hundred lines each with tests, P2 larger. The accounting
lives in `gufo:src/runtime/mem`, which is HIP-free, so those unit tests run in the image build.

### What it costs after G1 (*estimates*)

With P2, a token in the pool costs about 22 KiB (K/V) + 0.7 KiB (pooled keys), **22.7 KiB, so
2M is about 45 GiB**. Images take memory only for images actually in a prompt, from the same cap.

The RAM cache matters more than its size suggests. Gufo lends idle cache pages to sessions, and
lets a checkpoint share a live session's pages instead of copying them, only when the GPU heap
covers host memory less at most 8 GiB (`gufo:src/runtime/mem/ledger.cpp`). This box's GTT is
MemTotal less 16 GiB (`docs/runbooks/STRIX_HALO_SETUP.md`), so checkpoints are copies: a cold
1M checkpoint is about 23 GiB, and the cache is booked at its full size.

| Gufo, Q4 + Q8 engram, images on, 14 sessions, GiB | 2M | 1.5M | 1M |
|---|---|---|---|
| Resident weights (shard 1 with the MTP head; the ~20 GiB Q8 table is read from the SSD) | 23.0 | 23.0 | 23.0 |
| Projector | 0.9 | 0.9 | 0.9 |
| Shared pool | 45 | 34 | 23 |
| Fixed state (14 x ~0.2), deferred scratch | ~4 | ~4 | ~4 |
| RAM prefix cache (owner-set; copies, see above) | 16 | 16 | 16 |
| **Total** | **~89** | **~78** | **~67** |

Today's `qwen4-35b-a3b-q8e` at 2M x 14 measured 87 GB of GTT, about 81 GiB. The GPU can map
about 108 GiB (MemTotal less the 16 GiB reserve). So a 2M Gufo pool costs about 8 GiB more than
today, almost all of it the RAM cache, and **klein (25 GiB co-load) fits beside the 1.5M pool
but not the 2M one**; klein and music together want the 1M pool. A smaller cache moves each line
by its size. The pool picker shows what each size leaves for ComfyUI, and the owner chooses. The
DFlash2 drafter adds about 0.3 GiB from G5.

### ComfyUI beside a demand-mapped pool

Pages the pool has promised but not yet backed look free to the kernel, and ComfyUI's admission
(`image_gen/render.py` `_admit`) measures free memory. If a render takes them, Gufo does not stop
running requests for it, but a request that then cannot get its next page fails with "state
memory exhausted" (`gufo:src/runtime/hip/state_region.cpp`), and with lending off nothing can be
borrowed to cover it. New requests are refused with 503 `insufficient_memory` only once
MemAvailable falls more than 2 GiB below Gufo's host reserve. So on this engine, render admission
takes the smaller of measured free memory and what the residency ledger leaves, where Gufo is
booked at its full footprint including the whole cap. Model loads already work this way
(`llm/admission.py` `_available_gb`); renders gain it on this engine.

## 4. Seams in this repo

Paths are under `backend/src/jbrain` unless shown otherwise.

| Seam | Today | On the gufo engine |
|---|---|---|
| Engine identity | `llm/engine.py` `Engine`, `SERVICE`, `CONFIG_FILE`, `LABEL`; `supervisor/.../gateway.py` `ENGINE_SERVICES`; `app.py` one-engine guard; `coder_host.py` `SMOKE_TARGET_SERVICES`; `cli.py` engine `choices` (used by `local-engine.sh` `set-local-engine-effective`); `frontend/src/api/client.ts` `EngineId`; `frontend/src/screens/OpsScreen.tsx` service list and labels | `gufo` added to each; the guard covers three |
| Two-engine assumptions | `llm/residency.py` (`next(e for e in ENGINES if e != own)`), `api/llm_settings.py` `_remap_note`, `llm/smoketest.py` branching on `FLASH_NEXT` | Rewritten for three engines |
| Sole model and switch | `local_catalog.flash_models`, `served_flash_model`, `sole_model`, `remap_for_engine`, `load_blocked_reason` assume every non-standard engine is flash-next; `engine_switch.py` branches on `FLASH_NEXT` for the model pick, the installed check and `llm_local_flash_model`; `engine_effort.levels_for` | Generalized to "engines with a sole model", each with its own selected-model setting; the switch picks, checks and remaps per engine |
| Per-engine effort | Migration `0220_llm_engine_effort` constrains `engine IN ('flash-next')` | A migration widening the check to `gufo`, with its RLS test as the table rule requires |
| Compose and image | `deploy/docker-compose.yml` `flash-next` service; `deploy/Dockerfile.flash-next` | A `gufo` service and profile: `/dev/kfd` + `/dev/dri`, video/render groups, `memlock: -1`, `restart: unless-stopped` like every service (Gufo exits 75 on a GPU reset, and it must come back after a reboot), weights read-only, a writable cache-disk volume. `deploy/Dockerfile.gufo` (§2) |
| Selecting, building, stopping | `deploy/local-engine.sh`; `update-inner.sh` (including its hardcoded `rm -sf local-llm flash-next`); `local-models-sync.sh` (`for svc in local-llm flash-next`, `--engine`); `rebuild-inner.sh` and `refresh-inner.sh` (`local-llm\|flash-next)` cases) | Each learns the third engine, so a gufo rebuild never starts beside a live engine. Ops → Update builds the image when a gufo entry is installed or queued |
| Launch line | `llm/llama_swap_config.py` `render()`, plus `launch_line`, `served_shape_from_config` and `served_pool_cells_from_config` (read by `cli.py`), all llama-server flags | A `gufo` branch: `gufo serve --host 127.0.0.1 --port ${PORT} llm --model <shard 1> --ngram-table <Q8_0 engram> --served-model-name … --sessions 14 --context 1048576 --enable-yarn --shared-state-tokens … --mmproj <BF16> --speculative mtp --cache-ram-bytes … --cache-disk … --cache-disk-bytes …`, `checkEndpoint: /ready`, a long `healthCheckTimeout`; the readers parse it; a golden file pins it |
| Operator flags | `llm/launch_flags.py` `EXTRA_ARG_FLAGS` (llama-server only) | A separate gufo allowlist with bounds: `--speculative`, `--reasoning-budget`, `--max-pending`, `--stall-timeout-ms`, the cache flags |
| Catalog and memory | `llm/local_catalog.py` `_qwen4`, `footprint_gb`, `load_footprint_gb`, `declared_gb`; `llm/residency.py` | `qwen4-35b-a3b-q8e-gufo` with footprint terms from §3 (weights, pool, fixed per session, cache RAM, projector); no checkpoint or `-cram` terms |
| Weights | `download-local-weights.sh` writes each entry id to its own folder from one `hf_repo`; `resolve_weight`, `unresolved_ids`; `local_weights.weights_size_gb`; `prune-local-weights.sh` keeps installed ids | `weights_from` honored by the sync (install the base, add only the entry's own files), the resolver, the size and the prune keep-set; G5 adds a second source for the drafter |
| Pool shape | `local_catalog.pool_of`/`effective_pool` give a `KvPool`; `QWEN4_POOL_CELLS` offers only 2M, deliberately (`slot_roles.py`: an unsaved smaller pool would be priced at the context window) | The gufo entry gets its **own** `KvPool`, with Qwen4's roles and caps, cell choices 1M / 1.5M / 2M and 2M as the default, priced at the chosen size; role caps, `openai_slot_fit` and the size picker keep working |
| Slot pinning (gated on a new catalog flag, `pins_slots=False`, not on `pool_of`) | `openai_compat._apply_slot`; `local_gateway.slot_for`; router `_place`; `openai_slot_fit.pinned_request` (used by `api/external_llm.py`, `api/jcode_llm.py`, `api/growbot_llm.py`, `growbot/prefix.py`); `coder/llm_route.py`, which refuses a model without a pool, raises Busy without a pinned jcode slot and sets `id_slot` itself; `llm/slot_broker.py` `_take` and `api/llm_internal.py` `/slots/place` | Each sends the request unpinned when `pins_slots` is false; jcode's route accepts an unpinned model instead of refusing or waiting for a slot; a test asserts no request to a gufo entry carries `id_slot` |
| Slot work | `llm/kv_prefix.py` `_eligible` (gates on catalog restore flags); `warm_keeper.py` (gates on `pool_of`, then `restore_if_lost`); the F4 conversation save; `kv_pool_guard.py` and its erase; `slot_probe.py`; `growbot/prefix.py` `pooled()` | All gated on `pins_slots`, so nothing calls slot save, restore or erase on Gufo; a test asserts no `/slots/{id}?action=` request reaches it |
| Role caps | `slot_roles.admit` under a pool | Unchanged, and the gateway also refuses a prompt above `/props` `max_prompt_tokens` before sending it |
| Request fields | Effort via `chat_template_kwargs` (`apply_local_reasoning`, with `QWEN4_EFFORT_LEVELS`), `preserve_thinking`, `reasoning_budget_tokens`, `response_format` json_schema strict | Gufo reads all of these (`gufo:src/protocol/chat_request/src/reasoning.rs`); `reasoning_budget_message` is ignored, so it is not sent |
| Errors | `llm/retry.py` retries 429 and every status ≥ 500 | On gufo: retry 429 and 503 `memory_pressure` / `insufficient_memory` / loading with backoff; never retry 507 `insufficient_memory_permanent` or 413; treat 503 `device_lost` as the engine down, retried only once llama-swap has restarted it |
| `/slots` readers | The switch's drain (`engine_switch.py` reads `is_processing`), `prefill_meter.py` (`id_task`), `slot_map` busy reads, `agent/context_view.py` slot fill, `api/ops.py` warmup, `api/llm_settings.py` speculation flag | G0 checks Gufo's `/slots` returns each field these read; the drain is the switch's safety check |
| Vitals and meters | `llm/prefill.py` reads the first busy slot when nothing is pinned; `parse_spec_counters` reads `llamacpp:*` including `n_decode_total`; `api/engine.py` reads `llamacpp:predicted_tokens_seconds` | Prefill progress matched by `id_task`, never "first busy"; tokens per step from Gufo's speculative counters (it exports no `n_decode_total`); the `gufo_slot_*` per-session rates and `gufo_shared_state_*` gauges on the vitals and the pool sheet |
| Model-id allowlists | `agent/readtools.py` `CANVAS_MODELS`, `agent/grounding.py`; `growbot/server/serve.py` (stdlib only) and `deploy/coder/record_tools.py` (no backend imports) | The first two derived from the catalog's Qwen4 family; the last two edited by hand, with a test that each lists every Qwen4 entry |
| Debug routes | `api/debug.py` engine, load, extra-args, slot-probe, kv-prefix, perplexity | The G0 one-shot route; an owner-token fault injection on the switch (`fail_smoke`) so rollback can be proven from the console; the G3 request probe. Perplexity stays on the llama.cpp image as the quality reference |
| PWA | `LocalEngineCard`, `FlashModelSheet`, `KvPoolSheet`, `EngineBanner`; `frontend/src/engineState.ts` `OTHER_ENGINE` is a two-way toggle bound to `docs/mocks/engine-switch/a-segmented-toggle.html` | A three-engine selector, mocked first per `docs/reference/DESIGN.md`; the pool size picker showing what each size leaves for ComfyUI; the cache budgets |
| Docs | `docs/runbooks/DEBUG_ACCESS.md`, `docs/runbooks/STRIX_HALO_SETUP.md` | The new owner-token routes in the first, in the wave that adds each; the gufo engine and its ROCm needs in the second |

## 5. Waves

### G0 — Measure on the box ◻️
A small PR, then a run from the debug console. The PR adds a supervisor one-shot beside the
perplexity job: under the engine-switch hold it stops the pooled engine, pulls Gufo's runtime
image by a digest allowlisted in code (the supervisor pulls it, no terminal), runs it against
the installed q8e files, and restarts the previous engine. An owner-token debug route starts it
and returns its log; tests cover the route, the allowlist and the hold; `DEBUG_ACCESS.md` gains
the route.

The run records:
- `gufo diagnose` (kernel, firmware, GTT, memlock). A host gap, such as the GTT that turns off
  cache lending, is reported to the owner as a gap, per CLAUDE.md rule 10.
- Shard 1's SHA-256 against Gufo's lock (the box's copy may be MTP-grafted), and whether the
  Q8_0 engram file holds `per_layer_token_embd.weight` with the shape Gufo checks.
- `gufo bench` prefill and decode at depth 0 / 8k / 32k, with and without MTP, on the stock Q4
  files (unpatched Gufo needs shard 2; G0 fetches it into a scratch folder and deletes it after).
- A `gufo serve` load at 1M context with `--enable-yarn` and the projector, at the largest
  session count that fits, reading per-session and shared state from its load log, and the same
  load with klein resident.
- One request longer than 262,144 tokens, and a needle at 1M, compared with today's engine.
- Gufo's `/slots` fields against the readers in §4.

**Exit:** prefill at least 2x ours at 32k, speculative decode at least 1.5x ours on short code,
the needle found at 1M, and the logged per-token and per-session state within 15% of §3.
Otherwise the plan stops here and records why.

### G1 — The patches and the image ◻️
P1, P2 and P3 (§3) with unit tests beside Gufo's own `src/runtime/mem` and weight-binding tests,
carried in `deploy/patches/gufo/` with an apply-once script like `apply-llama-patches.sh`, and
`deploy/Dockerfile.gufo`, whose build stage applies them and runs those tests. CI checks the
patches apply to the pinned commit. The G0 one-shot learns to build this image and run it in
place of the upstream one. Offered upstream once the owner agrees. **Exit**, from the debug
console: the image builds on the box with its tests passing, and the patched engine loads
2M x 14 x 1M with YaRN, the projector and the Q8 engram, and serves a request.

### G2 — The engine, with slot work off ◻️
The compose service, the third engine everywhere §4 lists it (identity, two-engine
assumptions, sole model and switch, deploy scripts, the effort migration), the `render()`
branch and its golden file, the gufo flag allowlist, the catalog entry with `weights_from`, its
own `KvPool` and `pins_slots=False`, its footprint, the model-id allowlists, and every pinning
and slot-work gate from §4, all before the engine can be selected. Then the `fail_smoke` fault
injection and the three-engine PWA selector from its new mock; `STRIX_HALO_SETUP.md` gains the
engine. **Exit**, from the PWA and the debug console: Ops → Engine switches to Gufo and back;
a forced smoke failure rolls back; while Gufo serves, its log shows no `id_slot` and no
`/slots/{id}?action=` request.

### G3 — Requests, errors and meters ◻️
The request-field shaping, the error mapping, the prefill meter by `id_task`, the
`max_prompt_tokens` check, and render admission from the ledger. Unit tests for each, plus an
owner-token debug probe that sends every request shape we build to the live engine and checks
behavior: effort changes the reasoning length, thinking off returns none, a JSON-schema answer
parses, a tool call round-trips, an image is described. **Exit:** a jerv chat, a plan run,
ingest, research and jcode complete on Gufo with no 4xx in the gateway log, and, with the pool
set to 1M through the debug pool-size route, a klein render beside a long chat fails neither.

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
revision and its footprint, and an Ops switch between `mtp` and `dflash2`. **Exit:** both
measured on the box on short code, prose, an 8k and a 32k prompt, and the faster one becomes the
default.

### G6 — Qualify, then make it the default ◻️
The quality checks from `FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q3 on Gufo against the llama.cpp
q8e reference: tool-call round trip, JSON schema, photo caption, screenshot OCR, token
agreement on fixed prompts (Gufo's own reports do not cover the Q8 engram pairing), needle in a
haystack at 128k, 512k and 1M (YaRN factor 4), the existing ingest and analysis evals, and a
60-minute soak with klein renders interleaved. **Exit:** quality within noise of the reference,
no crash in the soak, and the owner picks Gufo as the default engine for Qwen4. The llama.cpp
engine stays installed as the fallback.

## 6. Risks

- **The 2M pool at F16 crowds ComfyUI out.** About 89 GiB with a 16 GiB cache. If that leaves
  too little, the owner runs 1.5M or 1M, or a smaller cache. The real fix is a quantized K/V
  cache in Gufo (q8 K/V would bring 2M to about 24 GiB), a larger upstream change than these
  patches, proposed separately if G6 wants 2M beside ComfyUI.
- **1M needs YaRN on Gufo.** Factor 4 is past what Gufo measured. If the 1M needle fails, the
  context drops to 512k (factor 2) and the chat role's cap with it, which is an owner decision.
- **P2 is real engine work.** If it does not hold Gufo's quality bar, the fallback is P1 with a
  smaller per-session context or fewer sessions (G0 measures which shapes load), or images off.
- **Cache lending is off with our GTT.** Checkpoints are copies, so the cache costs its full
  size. Raising the GTT is a host step the PWA cannot do; G0 reports it to the owner as a gap
  rather than working around it.
- **Pre-1.0 churn and carried patches.** Gufo ships often and may break flags in a minor
  release, and every pin bump rebases three patches. We pin a commit; the CI apply check, the
  render golden file and the switch's smoke test catch a break before the owner sees it.
- **ROCm on this box.** G0's `gufo diagnose` and the G6 soak are the checks, and the llama.cpp
  engine is one switch away.
- **Lost feature.** Per-role slot pinning goes away on this engine; it is a cache strategy that
  Gufo's own cache replaces.
- **Video input** is no better or worse: neither engine accepts native video for Qwen4.

## 7. Not in this plan

Flash-Next on Gufo, Gufo's other services (speech, image, embeddings, reranking), two machines
over USB4, text LoRA adapters, and a quantized K/V cache in Gufo. Each is a later decision once
Qwen4 runs well here.
