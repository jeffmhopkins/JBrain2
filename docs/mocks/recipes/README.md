# Recipes: the recipe card, the watch, the Tasks page

> **Status:** Living, awaiting the owner's pick (one card layout, one Tasks layout) · **Last verified:** 2026-12-26

The mocks for `docs/plans/RECIPES_PLAN.md`. `gen.py` builds `mock.html` over the real tokens
(`tokens.css`, copied from `../future-tasks/`). `render.js` screenshots each phone at 390x844,
2x, with Playwright (`node docs/mocks/recipes/render.js`). Every detail is made up.

## Screens

- `card-a-footer.png`: **Card A, footer bar.** The picture, then a row with the data's own time,
  the watch line, and a 44px Refresh.
- `card-b-corner.png`: **Card B, corner chip.** Only the picture, with a time chip on it that
  refreshes when tapped. Least chrome, smallest target.
- `card-c-header.png`: **Card C, header and values.** The recipe's name, Pause and Refresh above
  the picture, and the script's values as chips below it.
- `card-stale.png`: **Stale and failing**, drawn on A. The picture greys, the line says stale, and
  the error says why.
- `watch-receipt.png`: **The watch receipt.** Cadence, expiry, what pushes, what wakes Dave, and
  the fire-once rule, with Pause and Stop.
- `approve-sources.png`: **Asks first.** A turn the owner didn't start wants a new source; the
  card lists the exact addresses the recipe will fetch.
- `push.png`: **The push.** Words from the recipe's template, no model in the loop.
- `woken-turn.png`: **The woken turn.** Dave gets what changed since the last run and updates the
  card.
- `tasks-a-section.png`: **Tasks A, a Watching section** above Upcoming, with a Watching chip.
- `tasks-b-tab.png`: **Tasks B, its own tab** (Standing · Upcoming · Watching); ended watches
  stay a day with *Again*.
- `tasks-c-running.png`: **Tasks C, one Running now card** at the top, compact rows.
