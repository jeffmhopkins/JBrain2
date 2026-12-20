# GUI gate: a YuE2 track's score

> **Status:** Plan · **Last verified:** 2026-12-18 — **Decided 2026-12-18: A, the sheet over Playback** (`a-score-sheet.html`), then folded into the reimagined song page the same day (`../music-reimagined/`, A with B's ask bar): its notation, text and style field are the song page's Score tab. B and C are kept as the rivals. Three mocks of the Score view that `../../plans/YUE2_MUSIC_PLAN.md` §6 (Y3) needs. The owner picks one before Y3's screen work is built.

Each mock shows a YuE2 track's score on Playback in the dark and the light theme, drawn with the app's own `tokens.css` and `styles.css`. The notation is abcjs's own SVG, rendered once and inlined. All three have the same parts:
- the notation, read-only and redrawn as the text changes;
- the ABC text, which is where edits happen, with an edited line marked in amber;
- the style field, where an instrument change such as "no drums" goes (owner, 2026-12-18: "remove the drums");
- *Render from this score*, which makes a new take from the same seed, linked to its source.

| Mock | Idea | Trade-off |
|---|---|---|
| `a-score-sheet.html` | A Score action opens a sheet over Playback. | The player stays in view, so you can listen while you edit. A tall score scrolls inside the sheet. |
| `b-score-inline.html` | The score is a section of Playback, and the text folds open in place. | Nothing pops over, and the notation is always in view for a YuE2 track. Playback gets long. |
| `c-score-page.html` | Score opens its own page with Notation and Text tabs and a fixed foot. | Each view gets the full screen. You can't see the notation while you type. |
