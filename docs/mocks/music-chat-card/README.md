# Music chat card: jerv's `generate_music` result (mock gate)

Three interactive directions for the `generated_music` tool-view, the card jerv shows in chat
after `generate_music` (`docs/plans/MUSIC_GEN_PLAN.md`, M5). Each is self-contained HTML
(inline CSS and JS), tokens-only, phone-framed at 390 px, with ≥ 44 px targets and the music
accent `--teal` the launcher settled (`../music-launcher/README.md`). The dashed **mock state**
strip (Rendering / Result / No room) is not part of the design; `?state=` opens a state. There
is no real audio: play animates the playhead, the waveform scrubs, Loop wraps at the end.

**Owner's pick (2026-12-14): A, Player row.** It is the binding spec in `DESIGN.md`,
"`generated_music` tool-view".

| File | Direction |
|---|---|
| `music-card-a-player-row.html` | **A. Player row.** The launcher's own player (play, waveform scrubber, times), one meta line, Loop and Download chips, details (prompt, seed, model, render time) behind a chevron. |
| `music-card-b-sleeve.html` | **B. Sleeve.** A teal record-sleeve header: the first tags as the title, the next as chips, a big play button; waveform below, Loop and Download as icons. |
| `music-card-c-compact.html` | **C. Compact strip.** One slim row with play, title, Loop and Download, a hairline playhead; tap the title to open the waveform and details. |

A won because it reuses the launcher's player as it is, so a track looks and works the same in
chat and on the Music screen. B reads better when a chat holds many tracks; C is the lowest
chrome but hides the scrubber. While a track renders, all three use the chat's existing live
status line (label plus a step bar), since a track has no preview frame.
