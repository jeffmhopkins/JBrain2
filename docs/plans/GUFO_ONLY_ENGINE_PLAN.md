# Gufo only: retire the Standard and Pooled engines

> **Status:** In progress · **Last verified:** 2026-12-22 · **Waves:** W1✅ W2◻️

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

One on-box LLM engine, Gufo, with these models:

| Model | Served name |
|---|---|
| Qwen4-35B-A3B, Q4 weights + Q8 engram | `qwen4-35b-a3b-q8e-gufo` (jcode's default) |
| Qwen4-35B-A3B, Q8 weights | `qwen4-35b-a3b-q8-gufo` |
| Qwen3.8-Flash-Next, Q4 | `qwen3.8-flash-next-gufo` |
| Qwen3.8-Flash-Next, Q4 + Q8 engram | `qwen3.8-flash-next-q8e-gufo` |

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
  normalises to `gufo`. The retired names stay in `ENGINES` only so old rows still parse.
- The catalog retires the four models in §2 (`RETIRED_IDS`, pruned on the next update).
  jcode's default model is `qwen4-35b-a3b-q8e-gufo`.
- Ops → Update removes leftover `local-llm` / `flash-next` containers and images
  (`local_engine_retire` in `deploy/local-engine.sh`). The supervisor refuses to start,
  restart, refresh or rebuild either retired service.
- The first update after this lands runs the PREVIOUS `update-inner.sh` (sh keeps the old file
  open across the pull) against the new library and compose file. The library keeps every call
  that script makes: `local_engine_start` also takes its two-argument shape (engine, ready) and
  still requires readiness, and `local_engine_unload_for_update` removes the retired engines and
  Gufo itself, since the old script's own `rm -sf local-llm flash-next gufo` fails on the
  missing services. The calls are vendored as a supervisor test fixture.
- `scripts/local-llm-setup.sh` installs each model's `weights_from` base with it and renders
  Gufo's own config, as the model sync does; with nothing recommended it asks for an id.
- The egress proxies keep denying `flash-next` and `gufo-probe-llama` by name while a box
  may still run their leftover containers.
- No fallback: if Gufo fails to start, the box runs no local engine.
- Ops → Engine is Gufo-only. Its model choices are `GufoModelOptions.tsx` (formerly
  `FlashModelSheet.tsx`).

### W2 — Delete the remaining llama.cpp-only code ◻️
Code that W1 left in place because nothing reaches it once Gufo is the only engine:
- slot pinning, `kv_prefix` slot files, and the warm keeper's slot work;
- llama-server command rendering in `llama_swap_config`;
- the Pooled engine's model-selection plumbing;
- the `legacy_engines` / `legacy_models` test fixtures;
- earlyoom's `--prefer ^llama-server$`;
- the `LOCAL_LLM_AUTO_UPDATE` / patch-restore settings keys and their PWA settings;
- `RECORD_MODEL` in `deploy/coder/record_tools.py`;
- the retired served names in `CANVAS_MODELS` and grounding;
- the two-argument `local_engine_start` and the removal in `local_engine_unload_for_update`
  (once every box has taken one update past W1), and the retired names in the egress
  proxies' `compose_services`.

**Exit:** no code path names `local-llm`, `flash-next`, llama-server or a retired model
except the retirement itself (`RETIRED_IDS`, `local_engine_retire`, the supervisor's refusal),
and `GUFO_ENGINE_PLAN.md`'s G6 is judged against Gufo's own published gap rather than a
llama.cpp reference run on the box.
