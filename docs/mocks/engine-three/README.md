# GUI gate: three-engine selector (Gufo engine G2)

> **Status:** Plan · **Last verified:** 2026-12-22 — **Gufo is now the only engine** (owner 2026-12-21, `../../plans/GUFO_ONLY_ENGINE_PLAN.md`): C stays binding for the Engine row, the Sheet, the memory bar and the confirm, but its Standard and Pooled radios, and every scenario that switches between engines or rolls back to another one, no longer apply; the Sheet holds Gufo's models alone (`../../reference/DESIGN.md`, "Ops Engine page"). Prior: **Decided 2026-12-18: C, one Engine row and a Sheet** (`c-engine-sheet.html`) is the binding spec; A and B are kept as the rivals. Three mocks for picking among the Standard, Pooled and Gufo engines on **Ops → Engine**, with Gufo's pool and K/V cache type (q8_0 default, f16).

Behavior source: `../../plans/GUFO_ENGINE_PLAN.md` (G2, the PWA row of §4). They grow the
binding Model-row mock (`../flash-model/a-model-row-sheet.html`) and reuse the retired engine
switch's confirm, guard, progress and rollback registers (`../engine-switch/`). Each has a
scenario panel: idle on Pooled or Gufo, a switch to Gufo through its stages, a failed smoke
rolling back, Gufo not installed, the nightly guard, and a K/V or pool change while Gufo serves.
Loaded sizes are the backend's own pricing (Gufo at 1M / 1.5M / 2M: q8_0 40.3 / 46.5 / 52.7 GB,
f16 50.6 / 61.9 / 73.3 GB; Pooled's Qwen4 q8e at 2M 62.3 GB). Speeds, pause lengths and the
rollback reason are illustrative.

| Mock | Idea | Trade-off |
|---|---|---|
| `a-segmented-three.html` | The Engine row is a Standard \| Pooled \| Gufo segmented control; tapping one arms the inline confirm. The Model row's Sheet holds Gufo's pool and K/V. | Closest to the 2026-10-02 pick and cheapest to build; a light control for a minutes-long switch, and Gufo's settings change only while it serves. |
| `b-engine-rows.html` | The three engines as stacked rows (model, loaded GB, state chip); a row expands in place with its settings and *Switch to {engine}*. | Everything about each engine at a glance; the page grows long and the switch sits beside the settings. |
| `c-engine-sheet.html` | Today's calm label rows; the Engine row's *Change* opens one Sheet with the engines as radios, Gufo's pool and K/V and a memory bar; *Continue* arms the confirm on the page. | The page stays calm and every choice is in one place; the three-engine picture shows only while the Sheet is open. |
