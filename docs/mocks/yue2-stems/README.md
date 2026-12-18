# GUI gate: the song page's Stems tab (YuE2 Y5)

> **Status:** Plan · **Last verified:** 2026-12-18 — awaiting the owner's pick; the tab is built on A, the recommended one, meanwhile. Three layouts for the Stems tab of the song page (`../music-reimagined/`, A with B's ask bar), built in `../../plans/YUE2_MUSIC_PLAN.md` §6b and wave Y5. The owner picks one before the tab is built.

Every mock splits the take once into vocals, drums, bass and other, plays the mix live while the song plays, and renders nothing until Save, which stores the mix as a new version of the same take (a `generated_music` row linked by `source_id`). The ask bar's "remove the drums" ends at the same save. The mocks use the app's own `tokens.css` and `styles.css`, with `../music-reimagined/frame.css` and `stems.css`.

| Mock | Idea | Trade-off |
|---|---|---|
| `a-mixer-strips.html` | One row per stem (mute, solo, level), four presets above (Full song, Karaoke, Vocals only, Custom), Save. Also shows the first-open "Split into stems" state. | Every control in plain sight, one level deep. No picture of where each stem plays. |
| `b-stem-lanes.html` | Each stem as a waveform lane under one playhead; tap a name to mute, hold a lane for its level, solo and "only this". | Shows where the drums come in. Levels need a long press, and lanes need peaks computed per stem. |
| `c-one-tap.html` | Cards for the four common versions (without drums, without bass, karaoke, vocals only), each with Hear and Make; a custom mixer behind them. | The fewest taps for the common asks. Mute and level are a level deeper. |
