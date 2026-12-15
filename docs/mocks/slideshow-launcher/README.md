# Slideshow launcher (mock gate)

Two directions for the Slideshow screen in `docs/plans/SLIDESHOW_VIDEO_PLAN.md` §5: still pictures with slow
pans, music timed in bars, and Kokoro narration. Per `docs/reference/PROCESS.md` the owner picks one, and the pick
becomes the binding spec in `DESIGN.md`. **No code until the owner picks.**

Both files are self-contained HTML (inline CSS and JS) and tokens only (the token block mirrors
`frontend/src/styles/tokens.css`, dark), phone-framed at 390 px with targets of 44 px or more, and both honor
`prefers-reduced-motion`. A dashed **mock state** strip switches states and is not part of the design; `?state=`
opens one directly. The pictures are token gradients standing in for real stills. Stills use `--violet` (the
image hue) and the track uses `--teal` (the music hue), so the timeline reads as pictures over music.

| File | Direction |
|---|---|
| `slideshow-a-strip-over-music.html` | **A. Strip over the music.** A live preview monitor on top, then the track's waveform with bar lines and the stills laid along it at their lengths, narration as a lane under them. A tap on a still opens its sheet: focus point, length in bars, motion, amount, narration line. States: `edit`, `sheet`, `render`, `library`. |
| `slideshow-c-music-first.html` | **C. Music first.** Three steps: pick the track, tap along while it plays (taps snap to beat, bar or 4 bars), then drop pictures into the spans in order. States: `pick`, `tap`, `laid`, `render`. |

The video defaults to 16:9 (owner, 2026-12-14).
