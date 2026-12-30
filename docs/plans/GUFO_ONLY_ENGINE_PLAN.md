# Gufo only: retire the Standard and Pooled engines

> **Status:** In progress · **Last verified:** 2026-12-30 · **Waves:** W1✅ W2✅ W3◻️

The owner decided on 2026-12-21: "there's no point maintaining the other engines besides
gufo. Let's go ahead and deprecate those now", and then, of the models: "We should only
maintain the flash and Qwen 4 at this point." Gufo (`GUFO_ENGINE_PLAN.md`) had by then
served Qwen4 and Flash-Next on the box faster than llama.cpp did, so the two llama.cpp engines
were kept only as a fallback nobody chose.

This plan supersedes `../archive/FLASH_NEXT_ENGINE_PLAN.md` (the Pooled engine) and
`../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md` (Qwen4 on the Pooled engine). Their open waves
(F2's soak, F3b's re-measure, F4's on-box check, F5, Q1-Q4's remaining measurements) are
dropped, not carried: each measured or tuned an engine that no longer exists.

## 1. What remains

One on-box LLM engine, Gufo, with one model:

| Model | Served name |
|---|---|
| Qwen4-35B-A3B, Unsloth's v3.5 Q4 + Q8 engram | `qwen4-35b-a3b-v35-gufo` (jcode's default) |

On 2026-12-30 the owner asked to "reduce engines and models all to our current": the box served
the v3.5 build, so the older Qwen4 Q4 (`qwen4-35b-a3b-q8e-gufo`), the Q8 weights
(`qwen4-35b-a3b-q8-gufo`) and both Flash-Next builds (`qwen3.8-flash-next-gufo`,
`qwen3.8-flash-next-q8e-gufo`, neither installed) joined `RETIRED_IDS`. The next update prunes
their weights, and every update, the no-change one included, removes each folder of Gufo's
prompt cache whose model is not kept (`<gufo_cache>/prompt/<id>`, up to 32 GiB each;
`retire_prompt_caches` in `deploy/local-models-sync.sh`).

The engine's model choice, the install queues and residency still handle more than one Gufo
entry. Their unit tests run against test-only entries (`backend/tests/alt_gufo.py`): a pair
shaped like the retired Flash-Next builds, present in every backend test, and a Qwen4 copy that a
test asks for (`alt_gufo_model`). The Gufo patches written for Flash-Next's shape
(`deploy/patches/gufo/0006-flash-next-options.patch` among them) stay with the engine build.

`qwen4-35b-a3b-q8e` stays in the catalog only as the hidden weights base that Gufo's Qwen4
reads through `weights_from`. It cannot be selected or served. It is installed and kept only
with an entry that reads it: a box that holds it (as the old Pooled engine's Qwen4) with no
such reader installed or queued has it uninstalled and pruned on the next update
(`local_catalog.orphaned_bases`, read by `deploy/local-models-sync.sh`).

## 2. What was given up

- **A fallback engine.** If Gufo fails to start, no other local engine takes over. The update
  log and Ops → Engine say so. A box with no Gufo model installed runs no local LLM.
- **The small Qwen3.5 models** (`qwen3.5-0.8b`, `qwen3.5-4b`), along with the llama.cpp
  builds of Flash-Next (`qwen3.8-flash-next`) and Qwen4 (`qwen4-35b-a3b`). All four are in
  `RETIRED_IDS`, so the next update uninstalls them and prunes their weights.
- **The llama.cpp builds**: `Dockerfile.local-llm`, `Dockerfile.flash-next`, the carried
  llama.cpp patches and image floor, the chat templates, and the build-tools step.
- **The tooling that existed only for those engines**: the WikiText-2 perplexity job and its
  debug routes, the standard smoke test, the standard engine's auto-update and its
  patch-restore CLI.

## 3. Waves

### W1 — Gufo is the only engine ✅
Shipped in the PR that adds this plan.
- The `local-llm` (Standard, llama-server) and `flash-next` (Pooled) compose services are
  removed, along with their Dockerfiles, llama.cpp patches, chat templates, the perplexity job,
  the standard smoke test, auto-update and the patch-restore CLI.
- `engine.SELECTABLE` holds Gufo alone. A stored engine setting naming a retired engine
  normalizes to `gufo`. The retired names stayed in `ENGINES` so old rows still parsed, until W2.
- The catalog retires the four models in §2 (`RETIRED_IDS`, pruned on the next update).
  jcode's default model was `qwen4-35b-a3b-q8e-gufo` (since 2026-12-30, `qwen4-35b-a3b-v35-gufo`).
- Ops → Update removes leftover `local-llm` / `flash-next` containers and images
  (`local_engine_retire` in `deploy/local-engine.sh`). The supervisor refuses to start,
  restart, refresh or rebuild either retired service.
- The first update after this lands runs the PREVIOUS `update-inner.sh` (sh keeps the old file
  open across the pull) against the new library and compose file. The library kept every call
  that script made: `local_engine_start` also took its two-argument shape (engine, ready) and
  still required readiness, and `local_engine_unload_for_update` removed the retired engines and
  Gufo itself, since the old script's own `rm -sf local-llm flash-next gufo` failed on the
  missing services. W3 dropped both once the owner's box had taken that update (2026-12-22).
- `scripts/local-llm-setup.sh` installs each model's `weights_from` base with it and renders
  Gufo's own config, as the model sync does; with nothing recommended it asks for an id.
- The egress proxies denied `flash-next` and `gufo-probe-llama` by name until W3, while a box
  might still run their leftover containers.
- No fallback: if Gufo fails to start, the box runs no local engine.
- Ops → Engine is Gufo-only. Its model choices are `GufoModelOptions.tsx` (formerly
  `FlashModelSheet.tsx`).

### W2 — Delete the remaining llama.cpp-only code ✅
Code that W1 left in place because nothing reaches it once Gufo is the only engine. Deleted:
- slot pinning and the slot-file prompt cache: `kv_prefix`, `kv_conversation`,
  `kv_pool_guard`, `slot_map`, `slot_broker`, `slot_probe`, `pin_audit`, GrowBot's pinned
  prefix, and the warm keeper's slot work; the router's `chat_key`, the `kv_pool_busy` stop
  reason, the `/internal/llm/slots/*` broker routes and the debug routes `/llm/kv-prefix*`,
  `/llm/slot-pin-leaks` and `/llm/slot-probe`;
- llama-server command rendering in `llama_swap_config`, which now renders Gufo's config alone
  (`--engine gufo`), and the GGUF tensor-range reader behind the weights' partial page-cache drop;
- the Pooled engine's model-selection plumbing (`flash_model`, `flash_models`,
  `perplexity_running` on the engine state; `EngineModelOut` replaces `FlashModelOut`);
  `engine.ENGINES` is `("gufo",)`, and any other stored name reads as Gufo;
- the `legacy_engines` / `legacy_models` test fixtures, the standard engine's golden config and
  the Flash-Next and Qwen4 trial tests;
- earlyoom's `--prefer ^llama-server$` (now `^[.]?gufo`, which also matches the `.gufo-wrapped` process the Nix wrapper starts), `RECORD_MODEL` in
  `deploy/coder/record_tools.py`, and the retired served names in `CANVAS_MODELS` and grounding;
- the settings keys `local_llm_auto_update`, `local_llm_patch_restore_checkpoint`,
  `llm_kv_prefix_budget_gb`, `llm_kv_conversation_cache`, `llm_slot_idle_timeout_min` and
  `llm_kv_restore_gate`, and the Context view's slot and disk fields;
- the model sync's `.kvslots` chown, replaced by `retire_kvslots`, which removes the folder.

Kept, because Gufo reaches it: the `cache_ram: false` opt-out, the warm keeper's re-read and
persona priming, `gufo_cache`, the RAM cache's choices, Gufo's disk tier, `slot_roles`' role
caps (`admit`, `cap`, `pool_of`), `RETIRED_IDS` and `orphaned_bases`.

### W3 — Compatibility and dead branches ◻️
- ✅ The two-argument `local_engine_start`, the retired-engine removal in
  `local_engine_unload_for_update`, and the retired names in the egress proxies'
  `compose_services` (dropped 2026-12-22, after the owner's box took its first update past W1).
- Branches that only one engine leaves unreachable: `launch_flags`' llama.cpp allowlist and
  `_refuse_unbudgeted_vision`, the image-min-tokens floor, `slots_drop_disk_cache`, the router's
  `_local_windows_loader` branch, the prefill `/slots` poller and `slots_probe`, residency's
  multi-model eviction (Gufo keeps one model resident), GrowBot's unpooled branch, the weights
  drop's whole-file branch, `engine_efforts`' `engine != active` test, the engine switch's
  "both engines up" path, `HOLD_RESTORE_LABEL`, the `llamacpp:` metrics reads, the
  `ctx_checkpoints` and `CACHE_RAM_GB` cost terms, and `fallback_reason` (always null).
- `ContextPoolOut.pins_slots` (always false), once the PWA stops reading it.

**Exit:** no code path names `local-llm`, `flash-next`, llama-server or a retired model
except the retirement itself (`RETIRED_IDS`, `local_engine_retire`, the supervisor's refusal),
and `GUFO_ENGINE_PLAN.md`'s G6 is judged against Gufo's own published gap rather than a
llama.cpp reference run on the box.
