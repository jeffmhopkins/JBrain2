# The twins' panel on the round 1.75" board

> **Status:** In progress · **Last verified:** 2026-12-24 · **Waves:** R1🟡 R2◻️ R3◻️

The owner has several Waveshare **ESP32-S3-Touch-AMOLED-1.75** boards (a 466 × 466 round AMOLED
in an aluminium puck) and wants the twins' panel software on them, flashed the way the twins'
panels are: plugged into the box's USB and flashed from the PWA's Flash tab, then kept current
over the air. The owner picked the round layout on 2026-12-24: layout **C, "Round edition"**, of
`../mocks/jpanel-round/`.

## Why this is a build of `firmware/`, not a new project

The 1.75 is the 1.8's own family. Per Waveshare's board files (`waveshare/waveshare_boards`
0.4.1, `boards/esp32_s3_touch_amoled_1_75/`), it has the same ESP32-S3R8 with 8 MB PSRAM and 16 MB
flash. The AXP2101, QMI8658, PCF85063 and TCA9554 are the same, on the same I2C pins (15/14).
The QSPI data pins (4-7) and CS (12) match, and the ES8311 speaker sits on the same I2S pins and
PA enable (46). What differs:

| | 1.8 (twins' panels) | 1.75 round |
| --- | --- | --- |
| Glass | 368 × 448, CO5300 (V2; V1 is SH8601), column gap 16 on V2 | 466 × 466 round, CO5300, column gap 6, its own init trim |
| QSPI clock | GPIO 11 | GPIO 38 |
| Panel reset | expander pins 0-2 | GPIO 39 |
| Touch | CST820 at 0x15 (V2; V1 is FT3168) | CST9217 at 0x5A, INT 11, RST 40, both axes mirrored |
| I2S MCLK | GPIO 16 | GPIO 42 |
| Microphones | one, analogue into the ES8311 | two, on an ES7210 (TDM on DIN 10) |
| Expander | panel reset and enable lines | PWR sense on pin 4, others unknown |

So the round board is the same firmware with a board switch (`firmware/main/board.h`,
`CONFIG_JP_BOARD_ROUND` from `firmware/sdkconfig.round`), built into `firmware/build-round/` and
shipped from `firmware/dist-round/`. Both builds share `firmware/version.txt`, so every firmware
release rebuilds both. That is the cost of one source, and it is the point: a fix for the
twins reaches the round boards in the same release.

## The round edition (layout C)

The 368 × 448 frame is drawn **pixel for pixel**, centred in the 466 square: 49 px of margin
either side and 9 above and below, so the blit is a straight copy at an offset and nothing is
resampled. A circle hides only the frame's top corners, and `rim.c` moves what sits there. The
name and the game score sit top-left, LISTENING (and its dot) and BEST/LEVEL sit top-right. Each
is drawn into a band and laid along the rim at the tangent, at the outermost spot where the turned band
is both on the circle and inside the frame the blit sends. The bottom buttons, the notice, the
who-menu and the pet all fit unmoved.

## Waves

- **R1 — the round build** 🟡 *(built 2026-12-24, awaiting the first board)*. The board switch,
  the 1.75's panel bring-up (pins, init sequence, gap 6, the offset blit and a black clear of the
  margins), the CST9217 read, MCLK on 42, no expander writes, the rim bands, and the
  `?board=s3-amoled-175` the OTA and settings polls send. On the box, an `s3-amoled-175` entry in
  `BOARDS` (`backend/src/jbrain/api/endpoint.py`) serves `firmware/dist-round/` to the Flash tab,
  the manifest and the image route. The round copy of the browser bench, CI building and
  byte-comparing both images and both benches, and the host suites run under both boards.
  Until R2, the round board's microphone reads a silent line: wake words, talk and replies hear
  nothing and end as they do in a quiet room. Messages play, and the pet, games and the
  who-menu work.
- **R2 — the microphones** ◻️. The ES7210 on the shared I2S port (TDM receive beside the
  ES8311's standard transmit, as Waveshare's `bsp_extra_codec_set_voice_fs` does), its first mic
  slot fed to the existing 16 kHz mono capture, and the mic gain controls pointed at it. The
  ES8311 ALC settings do not apply on this board and say so.
- **R3 — proved on the board** ◻️. The facts the documents cannot settle, read off the first
  unit: four corner taps for the touch mirroring (the C6's CST9220 needed a different mapping
  than the vendor's), the image sitting centred (the gap), runtime brightness, the PWR button
  (AXP PEK, or expander pin 4), and the IMU's axes for the lean and the games. Then this plan
  archives.
