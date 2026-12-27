# Widgets: the widget card, the watch, the Tasks page

> **Status:** Living, card B and controls C picked 2026-12-26, Tasks tab layout A and watch Rows A, the watch button, the chats pill and Library B (without its Add) picked 2026-12-27 · **Last verified:** 2026-12-27

The mocks for `docs/plans/WIDGETS_PLAN.md`. `gen.py` builds `mock.html` over the real tokens
(`tokens.css`, copied from `../future-tasks/`). `render.js` screenshots each phone at 390x844,
2x, with Playwright (`node docs/mocks/widgets/render.js`). Every detail is made up.

## Screens

- `card-a-footer.png`: **Card A, footer bar.** The picture, then a row with the data's own time,
  the watch line, and a 44px Refresh.
- `card-b-corner.png`: **Card B, corner chip.** Only the picture, with a time chip on it that
  refreshes when tapped. Least chrome, smallest target.
- `card-c-header.png`: **Card C, header and values.** The widget's name, Pause and Refresh above
  the picture, and the script's values as chips below it.
- `controls-a-inline.png`: **Controls A, inline.** The widget's inputs (a radius stepper, a
  *Show* choice) and buttons (*Refresh*, *Ask Dave*) always under the card.
- `controls-b-drawer.png`: **Controls B, folded.** A *Controls* row that opens them; the footer
  names the current values.
- `controls-c-sheet.png`: **Controls C, sheet.** A *Controls* chip on the picture opens a bottom
  sheet.
- `card-stale.png`: **Stale and failing**, drawn on A. The picture greys, the line says stale, and
  the error says why.
- `watch-receipt.png`: **The watch receipt.** Cadence, expiry, what pushes, what wakes Dave, and
  the fire-once rule, with Pause and Stop.
- `approve-sources.png`: **Asks first.** A turn the owner didn't start wants a new source; the
  card lists the exact addresses the widget will fetch.
- `push.png`: **The push.** Words from the widget's template, no model in the loop.
- `woken-turn.png`: **The woken turn.** Dave gets what changed since the last run and updates the
  card.
- `tasks-a-section.png`: **Tasks A, a Watching section** above Upcoming, with a Watching chip.
- `tasks-b-tab.png`: **Tasks B, its own tab** (Standing · Upcoming · Watching); ended watches
  stay a day with *Again*.
- `tasks-c-running.png`: **Tasks C, one Running now card** at the top, compact rows.

## Interactive

`interactive.html` (built by `gen_interactive.py`, which reuses `gen.py`'s chrome) is a
clickable version of Controls A, B and C on the chosen card B, and of Tasks A, B and C: the
stepper redraws the radius ring, Show filters, Labels hides tags, Refresh restamps, Ask Dave shows
its filled message before sending, and the Tasks switches pause, Stop asks twice, chips and tabs
filter.

`tasks-tab.html` (built by `gen_tasks_tab.py`, which reuses `gen_interactive.py`) is W4's
clickable mock of the chat panel's **Tasks** tab, beside Artifacts, Settings and Sub agents, in
three layouts: A grouped (Watching, Upcoming, Widgets), B one card per widget with its watch, and
C a now-and-next timeline. Pause, Stop, Cancel and Run respond.

`watch-layouts.html` (built by `gen_watch_layouts.py`, which reuses `gen_interactive.py`) is the
watch UI after the first real watch (2026-12-27): three takes on the Tasks tab's watch rows (A a
card per watch like the receipt, B one line with a ring, C picture first), the floating watch
button (f1 one watch, f2 after a push, f3 several with one failing) and the chats list's watch
pill (cl). Picked and built: Rows A, the bubble and the pill (`../../plans/WIDGETS_PLAN.md` §7).

`library.html` (built by `gen_library.py`, which reuses `gen_interactive.py` and
`gen_watch_layouts.py`) is the box-wide widget library: three ways to browse it (A a picture grid,
B a list with Add on each row, C a sheet inside a chat), the card Dave shows when saving one, and a
widget's page. Picked and built: **Library B**, the save card and the widget's page
(`../../plans/WIDGETS_PLAN.md` §7b). The owner picked the C sheet too, then dropped it and every
Add in the mock (each row's, the page's *Add to a chat…* and its chat picker) the same day
(2026-12-27, *"Agent should be the one to add"*): the built page browses and Dave adds. The mock
is kept as he saw it.
