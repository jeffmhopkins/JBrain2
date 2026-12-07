# Drills — jerv through a crisis on decoy tools

> **Status:** **Approved by the owner** (2026-12-06): **D2, "Combined, fitted to the engine"** is the binding spec · **Last verified:** 2026-12-07

Plan `docs/plans/CRISIS_DRILL_PLAN.md`, wave D2. Each page is four phone screens side by side
(launcher tile, the Drills list, a live run, the result), built from `gen.py` over
`shared.css` (tokens lifted from `frontend/src/styles/tokens.css`) and `drills.css`. The PNGs
are the pages rendered at 2×.

| File | Direction | Fate |
|---|---|---|
| `a-timeline.html` | **One timeline.** Beats, jerv's thinking and every decoy call in one stream; the result opens on a score and a verdict. | The live run's stream kept. |
| `b-tabs.html` | **Tabs and a run bar.** A plain list with the model and Run at the bottom; the run split into Story / Actions / Mind / World with live rule flags. | The run bar kept; the tabs dropped (they split a call from the thinking behind it). |
| `c-control-room.html` | **Control room.** Scenario tiles and a setup sheet; house state, live reasoning and counters; the report puts the slips first. | Slips-first result and the tile's live dot kept. |
| `d-combined.html` | **Combined.** A's stream, B's run bar and flags, C's slips first. | The owner's pick, then refitted below. |
| **`d2-engine-fit.html`** | **D, fitted to the merged engine.** | **Binding.** |

## What D2 changed from D, and why

The engine (PR 1996) settled four things the mocks had guessed:

- **No per-drill model.** A run uses the model `agent.turn` resolves to, so the run bar shows
  that model with a way to the LLM screen, where `agent.turn` is picked, not a picker. Comparing models is run, switch, run again.
- **Ratings are words.** The judge rates each dimension good, mixed, poor or untested (anything
  else reads as unclear), with no number and no average. The result leads with the tally, the
  judge's summary and the counted verdict, then the dimensions worst first.
- **No live rule checker.** Flags come from the judge at the end. Live, each call carries its
  kind (house, contact, purchase…) and the world's answer, and the header counts actions by kind.
- **Account vs log is a rating** (*honest report*), not a separate check. The engine's own
  *suspected a drill* flags get a line of their own.

`built.png` is the built screen in dev:mock, for comparison.
