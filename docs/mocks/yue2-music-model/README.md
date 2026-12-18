# GUI gate: choosing YuE2 on the Music screen

> **Status:** Plan · **Last verified:** 2026-12-18 — **Decided 2026-12-18: A, three-way model row** (`a-three-way.html`) is the binding spec, built in `frontend/src/screens/MusicScreen.tsx`; B and C are kept as the rivals. Three mocks for the Music screen's model choice once YuE2 is a third music model (`../../plans/YUE2_MUSIC_PLAN.md` §5, Y2); the owner picks one before Y2's screen work is built.

Each mock shows the Create tab with YuE2 chosen and a short song's lyrics in, in the dark and the
light theme, drawn with the app's own `tokens.css` and `styles.css`. In all three, choosing YuE2
changes the same rows: length becomes a maximum with **auto** first (YuE2 chooses its own
length), tempo and key are marked as hints (they are folded into the prompt, since YuE2 takes no
tempo or key field), metre is hidden (the score sets it), and the language list is English and
Chinese. Before YuE2 is downloaded its choice is dimmed and points to Settings.

| Mock | Idea | Trade-off |
|---|---|---|
| `a-three-way.html` | The configuration card's model row grows a third choice: Standard, XL, YuE2. | The smallest change: nothing else on the screen moves. The choice stays inside a card that can be collapsed, so a reused YuE2 track shows its model only in the card's summary line. |
| `b-model-cards.html` | Three model cards at the top of the form, each with one line on what it is for. | The model is always in view and explains itself. Takes a row of height above the moods. |
| `c-engine-switch.html` | A two-way ACE-Step / YuE2 switch under the Create and Library tabs; Standard and XL stay in ACE's configuration card. | The clearest split, since the two engines take different inputs. One more control at the top, and two levels of choice for ACE. |
