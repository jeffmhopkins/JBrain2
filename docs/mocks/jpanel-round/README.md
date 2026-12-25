# The twins' panel on the round 1.75" screen: the bench

> **Status:** Living · **Last verified:** 2026-12-25

The bench for the round build of the twins' panel firmware (`../../../firmware/`, "The round
board") on the Waveshare **ESP32-S3-Touch-AMOLED-1.75**, a 466 × 466 round AMOLED. Like the
1.8's bench (`../jpanel-s3/`), nothing on this page is a drawing of the panel. `sim.wasm` here
is the firmware's own UI code built with `JP_ROUND=1` (`JP_ROUND=1 firmware/mock/build.sh`), so
the corner text along the rim is `rim.c` drawing, exactly as the panel draws it. The page places
the 368 × 448 frame in the 466 square at the same offset the panel's blit uses, and clips it to
the circle.

The owner picked this layout on 2026-12-24 from three that were shown here: A (shrink the frame
to fit the circle), B (fill the circle and lose the top and bottom), and **C, the round edition**
(the frame unscaled, the corner text turned along the rim). After the first board, the name
moved off the rim to sit level at the top (2026-12-25): slanted, it made the pet look tilted.
`../../plans/ROUND_PANEL_PLAN.md` holds the plan.

- "Show what the circle hides" tints whatever falls past the rim. The readout under the glass
  counts the share of lit pixels past it right now.
- Touches map back to frame pixels the way `touch.c` does on the board. The margins either side
  of the frame are clamped to its edge there, and ignored here.
- The microphone controls drive the scripted box. On the board, the capture comes from its
  ES7210 (wave R2).

## Running it

Interactive copy: https://claude.ai/artifact/PkJdghFcXWyCh2tzwQdwxT. It is republished by hand from
`index.html`, this `sim.wasm` and the bench's `../jpanel-s3/panel.js`, after any change under
`firmware/main` that reaches the glass. Locally:

```sh
JP_ROUND=1 firmware/mock/build.sh                # after any change under firmware/main
(cd docs/mocks && python3 -m http.server 8000)   # then open localhost:8000/jpanel-round/
node firmware/mock/smoke.mjs docs/mocks/jpanel-round/sim.wasm
```

The page loads `./sim.wasm` and takes `panel.js` from beside it, falling back to
`../jpanel-s3/panel.js`. CI (`firmware.yml`) rebuilds this `sim.wasm`, fails when the committed
one is not byte-for-byte what the source builds, and runs the smoke test against it.
