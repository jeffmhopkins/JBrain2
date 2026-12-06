# Warm slot pool — Live slots mocks

GUI gate for `docs/plans/WARM_SLOT_POOL_PLAN.md` S2: the Context sheet's Live slots tab for
20 floating slots (warm prefixes, conversations released oldest first, free slots) and the
idle-timeout control. Three directions over the same data (`shared.js`):

- `a-grouped.html` — one list in three groups: conversations newest first, warm and ready, free.
- `b-grid.html` — all 20 slots as a 5 x 4 grid, tap one for its detail.
- `c-queue.html` — the release queue itself, oldest at the top, with each idle conversation's
  time left before the timeout.

Status: the owner chose **C, the release queue** (2026-12-06). It is the binding spec for S2;
its timeout control offers 6, 12 and 24 hours (default 12).
