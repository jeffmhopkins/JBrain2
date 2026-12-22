# Warm slot pool — Live slots mocks

> **Status:** Superseded · **Last verified:** 2026-12-22 — the release queue served the retired Pooled engine's floating slots, and its code, the idle timeout (`llm_slot_idle_timeout_min`) and the slot fields it read are deleted (`../../plans/GUFO_ONLY_ENGINE_PLAN.md` W2); Gufo's Context sheet is `../context-sheet/` as `../../reference/DESIGN.md` "Conversation-surface foot" describes it. Kept as the record, since `../../plans/WARM_SLOT_POOL_PLAN.md` and `../context-sheet/README.md` cite it.

GUI gate for `docs/plans/WARM_SLOT_POOL_PLAN.md` S2: the Context sheet's Live slots tab for
20 floating slots (warm prefixes, conversations released oldest first, free slots) and the
idle-timeout control. Three directions over the same data (`shared.js`):

- `a-grouped.html` — one list in three groups: conversations newest first, warm and ready, free.
- `b-grid.html` — all 20 slots as a 5 x 4 grid, tap one for its detail.
- `c-queue.html` — the release queue itself, oldest at the top, with each idle conversation's
  time left before the timeout.

Status: the owner chose **C, the release queue** (2026-12-06), and it is **built** (S2,
2026-12-07): `frontend/src/components/ContextSheet.tsx` (`PoolView`, `QueueRow`), fed by
`GET /api/sessions/{id}/context` (`agent/context_view.py`), whose pool now also carries
`idle_timeout_s`, the server clock `now`, and each conversation slot's chat `title`. Its
timeout control offers 6, 12 and 24 hours (default 12) and writes `llm_slot_idle_timeout_min`.

As built, against the mock: a row's name is its chat's title, or its role's label for a
caller that names no chat yet (plan steps and sub-agents get their own keys in S1b); the
detail's disk line is the slot's last save or restore with its size and time; a timeout set
outside the three choices shows as itself; and an idle conversation past its timeout reads
*due now* until the keeper's next tick frees it.
