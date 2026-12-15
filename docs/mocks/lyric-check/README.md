# Lyric check: which lines a sung track sang (mock gate)

Three interactive directions for showing the lyric check (`docs/plans/MUSIC_GEN_PLAN.md`,
"Lyric check") on the `generated_music` chat card, and under the Music launcher's player. Each
is self-contained HTML (inline CSS and JS), tokens-only, phone-framed at 390 px, with ≥ 44 px
targets and the music accent `--teal`. The dashed **mock state** strip (Checking / Lines
skipped / All sung / Failed) is not part of the design; `?state=` opens a state. There is no
real audio: play animates the playhead.

**Owner's pick (2026-12-15): A, Lyric sheet.** It is the binding spec in `DESIGN.md`,
"`generated_music` tool-view", and is built as `screens/LyricSheet.tsx`.

| File | Direction |
|---|---|
| `lyric-check-a-sheet.html` | **A. Lyric sheet.** A Lyrics chip with the share of lines sung (amber with the skipped count, teal when all were sung) opens a timed line list that follows the playhead; a changed line shows what was heard, a skipped line is struck through, a tap seeks; skipped lines add a New seed strip. |
| `lyric-check-b-waveform.html` | **B. Marked waveform.** Ticks under the waveform where lines start, amber notches where skipped lines belonged, and the line being sung under the player. |
| `lyric-check-c-karaoke.html` | **C. Karaoke.** The lyrics light up word by word from the heard words' times, dimmer where unsure, with skipped lines as amber gaps. |

A keeps the card compact until it is opened and makes the skipped lines easiest to find. B is
the most glanceable but hides the words; C is the richest to watch but the tallest.
