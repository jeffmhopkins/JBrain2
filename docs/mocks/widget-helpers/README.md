# Widget helpers: the helper on the card, the ask, and its settings

> **Status:** Living, card A, ask A and sheet A picked 2026-12-30 · **Last verified:** 2026-12-30

The mocks for `docs/plans/WIDGET_HELPERS_PLAN.md` W2, drawn before any of the helper's UI is
built: three layouts each for three surfaces. The owner picked **A** for all three on 2026-12-30:
the chip in the bottom row, today's ask card plus a helper block, and a Helper tab in the sheet. `gen.py` builds
`mock.html` over the real tokens (`tokens.css`, copied from `../widgets/`). `render.js`
screenshots each phone at 390x844, 2x, with Playwright (`node docs/mocks/widget-helpers/render.js`).
Every detail is made up. The card is card B as built (`../widgets/card-b-corner.png`), the
sheet is Controls C as built.

## 1. The helper on the card

Each phone shows a running card above a failed or idle one. Model text only shows as live
deltas (`docs/reference/DEVELOPMENT.md` rule 4); a status line is the box's own words.

- `chip-a-row.png`: **A, a chip in the bottom row.** A violet chip beside the time chip,
  *Researching · reuters.com*, then *research 7:02 AM*, amber when stale. Tap: Update now,
  Watch it work.
- `chip-b-strip.png`: **B, a strip above the picture, with live text.** The helper's own words
  stream under the picture while it runs; idle, the strip says when it last and next runs.
- `chip-c-lane.png`: **C, a helper lane.** The lane a chat helper already gets
  (`frontend/src/agent/HelperLanes.tsx`): glyph, newest step, step bar; tap opens its session.

## 2. Asking to add a helper

- `ask-a-block.png`: **A, today's card plus a helper block.** The addresses (with what each
  answered on the save's try), then a violet block: when, what it searches, what it returns,
  what it can't see.
- `ask-b-list.png`: **B, can and can't.** A list of what the helper does and never touches.
- `ask-c-sentence.png`: **C, one plain sentence.** The helper in words; the address as fine print.

## 3. The helper in the Controls sheet

- `sheet-a-tabs.png`: **A, a Helper tab** beside Controls: brief, schedule switch, last and next
  run, Update now, Watch it work, Remove.
- `sheet-b-section.png`: **B, a section with recent runs** under the controls.
- `sheet-c-row.png`: **C, a row that opens its own sheet**, beside one for a watch.
