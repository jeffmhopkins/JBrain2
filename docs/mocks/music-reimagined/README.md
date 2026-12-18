# GUI gate: the Music screen reimagined for YuE2

> **Status:** Plan · **Last verified:** 2026-12-18 — **Decided 2026-12-18: A with B's ask bar** (`a-song-workspace.html` plus the ask bar of `b-ask-bar.html`) is the binding spec; C is kept as the rival, and its lanes may return as the Stems tab's own view. The owner asked for a review of the Music screen now that YuE2 adds a score, sections, versions, stems and edits (owner, 2026-12-18: "see if we need to update ours now that we have so much extra stuff. Kinda leaning to maybe needing a full re imagining"). There are three directions; the owner picks one before the screen work in `../../plans/YUE2_MUSIC_PLAN.md` Y3, Y5 and Y6 is built.

Every mock merges Generate and Library into **Create | Songs**, and opening a song gives it its own page. Section bands come from the lyric check's line times. The mocks use the app's own `tokens.css` and `styles.css`, and the notation is abcjs's own SVG.

| Mock | Idea | Trade-off |
|---|---|---|
| `a-song-workspace.html` | Section bands under the waveform with per-section actions; tools in tabs (Score, Lyrics, Stems, Versions, More); model cards and Sketch the score on Create. | Every feature has a home. Two levels: the section, then the tool. |
| `b-ask-bar.html` | One ask bar ("remove the drums"); jerv plans it and you apply it; tools as chips. | The fewest controls, and new tricks need no new buttons. Depends on jerv getting the plan right. |
| `c-studio-lanes.html` | Transport bar, then section, chord and stem lanes; select a range across lanes, then Redo, Mute, Extend or Loop. | The most direct. Busy on a phone, and the lanes need stems (Y5). |
