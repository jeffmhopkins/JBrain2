# The twins' panel on the round 1.75" screen: three layouts

> **Status:** Plan (mock set, awaiting the owner's pick) · **Last verified:** 2026-12-24

The GUI gate for porting the twins' panel firmware (`../../../firmware/`) to the Waveshare
**ESP32-S3-Touch-AMOLED-1.75**, a 466 × 466 round AMOLED in an aluminium puck. Like the bench
(`../jpanel-s3/`), nothing on this page is a drawing of the panel. It loads the bench's own
`sim.wasm` and `panel.js`, so the pet, the overlays, the cues and the state machine are the
firmware's. The page only moves the 368 × 448 frame onto the circle, three ways:

- **A · Shrink to fit.** Scaled by 466 / √(368² + 448²) ≈ 0.80, so the frame's corners touch the
  rim. Nothing is lost. Everything is a fifth smaller, including the 112 px touch buttons.
- **B · Fill the circle.** Scaled by 466 / 368 ≈ 1.27. The pet is biggest, but the name,
  LISTENING, the game score and the bottom row of buttons go past the rim.
  "Show what the circle hides" tints what is lost.
- **C · Round edition.** Unscaled, so each panel pixel is one glass pixel and the blit stays a
  straight copy. On a circle, the only things past the rim are the two top corners' text: the
  name and the game score top-left, LISTENING and BEST/LEVEL top-right. The page lifts those
  pixels out and turns them to follow the rim at 45°. That move is a preview of the firmware
  change C would need. The firmware does not draw it that way yet.

The readout under the glass counts the share of lit pixels that fall past the rim right now, by
sampling the live frame.

## Why the port is small

The 1.75 is the 1.8's own family: the same ESP32-S3R8 with 8 MB PSRAM and 16 MB flash, the same
AXP2101, QMI8658, PCF85063 and TCA9554, the same I2C pins (15/14), the same QSPI data pins (4-7)
and CS (12), and an ES8311 speaker on the same I2S pins and PA enable (46), per the vendor's
`examples/arduino/libraries/board_config/pin_config.h`
(github.com/waveshareteam/ESP32-S3-Touch-AMOLED-1.75). What differs:

| | 1.8 (twins' panels today) | 1.75 round |
| --- | --- | --- |
| Glass | 368 × 448, CO5300 (V2; V1 is SH8601) | 466 × 466 round, CO5300 |
| QSPI clock | GPIO 11 | GPIO 38 |
| Panel reset | none (expander) | GPIO 39 |
| Touch | CST820 at 0x15 (V2; V1 is FT3168) | CST9217 at 0x5A, INT 11, RST 40 |
| Microphone | analogue into the ES8311 | two, on an ES7210 |

So it is a second board in `firmware/`, not a new project. The work is a board switch for the
pins and the glass size, a CST9217 read in `touch.c`, the ES7210 for capture, the chosen layout,
and a third entry in `backend/src/jbrain/api/endpoint.py`'s `BOARDS` so the box can flash it over
USB from the PWA and serve it its own OTA manifest.

## Running it

Interactive copy: https://claude.ai/artifact/PkJdghFcXWyCh2tzwQdwxT, republished by hand from
`index.html` plus the bench's `panel.js` and `sim.wasm`. Locally:

```sh
(cd docs/mocks && python3 -m http.server 8000)   # then open localhost:8000/jpanel-round/
```

The page fetches `./sim.wasm` first and falls back to `../jpanel-s3/sim.wasm`, so a copy
published on its own carries `sim.wasm` and `panel.js` beside it.
