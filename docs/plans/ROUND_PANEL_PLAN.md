# The twins' panel on the round 1.75" board

> **Status:** In progress · **Last verified:** 2026-12-25 · **Waves:** R1✅ R2🟡 R3🟡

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
| Panel reset | expander pins 0-2 | GPIO 39 on the 1.75; the 1.75C's is GPIO 1, not yet driven (its power-on reset does the job) |
| Touch | CST820 at 0x15 (V2; V1 is FT3168) | CST9217 at 0x5A, INT 11, RST 40 (GPIO 2 on the 1.75C, not yet driven), both axes mirrored |
| I2S MCLK | GPIO 16 | GPIO 42 on the 1.75, GPIO 16 on the 1.75C (chosen at boot by whether an expander answers at 0x20) |
| Microphones | one, analogue into the ES8311 | two, on an ES7210 on DIN 10 (plain I2S with two mics selected) |
| Expander | panel reset and enable lines | 1.75: TCA9554 at 0x20, PWR sense on pin 4; 1.75C: none |

So the round board is the same firmware with a board switch (`firmware/main/board.h`,
`CONFIG_JP_BOARD_ROUND` from `firmware/sdkconfig.round`), built into `firmware/build-round/` and
shipped from `firmware/dist-round/`. Both builds share `firmware/version.txt`, so every firmware
release rebuilds both. That is the cost of one source, and it is the point: a fix for the
twins reaches the round boards in the same release.

## The round edition (layout C)

The 368 × 448 frame is drawn **pixel for pixel**, centred in the 466 square: 49 px of margin
either side and 9 above and below, so the blit is a straight copy at an offset and nothing is
resampled. A circle hides only the frame's top corners, and `rim.c` moves what sits there. The
game score sits top-left, LISTENING (and its dot) and BEST/LEVEL sit top-right. Each
is drawn into a band and laid along the rim at the tangent, at the outermost spot where the turned band
is both on the circle and inside the frame the blit sends. The name was one of them until the
first board; it is now level, top left (`rim_level_text`), so the pet does not look tilted. The bottom buttons, the notice, the
who-menu and the pet all fit unmoved.

## Waves

- **R1 — the round build** ✅ *(merged 2026-12-24, #2819)*. The board switch,
  the 1.75's panel bring-up (pins, init sequence, gap 6, the offset blit and a black clear of the
  margins), the CST9217 read, MCLK on 42, no expander writes, the rim bands, and the
  `?board=s3-amoled-175` the OTA and settings polls send. On the box, an `s3-amoled-175` entry in
  `BOARDS` (`backend/src/jbrain/api/endpoint.py`) serves `firmware/dist-round/` to the Flash tab,
  the manifest and the image route. The round copy of the browser bench, CI building and
  byte-comparing both images and both benches, and the host suites run under both boards.
  R1 alone left the round board's microphone reading a silent line, which R2 replaces.
- **R2 — the microphones** 🟡 *(built 2026-12-24, awaiting the first board)*. The ES7210 as its
  own input device on the shared I2S port, with the ES8311 opened as the speaker alone, exactly
  as Waveshare's `esp32_s3_touch_amoled_1_75` BSP 3.0.2 does (`bsp_audio_codec_microphone_init`):
  one standard-mode config for both chips, MIC1 and MIC2 selected (plain I2S, not TDM), and
  MIC1, the left slot, read as the existing 16 kHz mono capture. The mic gain controls set the
  ES7210, which steps by 3 dB to 30 and then 34.5, 36 and 37.5; the panel clamps a higher
  ask to 37 and reports that. A missing ES7210 leaves the capture silent and the speaker working. The ES8311 ALC does not apply on this board and telemetry says
  `none-es7210`. No echo cancellation yet: MIC2 or a playback reference would be the next step.
- **R3 — proved on the board** 🟡 *(first unit flashed 2026-12-24)*. Found so far: the flash from
  the box and the touch mapping work; the IMU's Y axis is mirrored (fixed in `imu.c`); sound and
  microphone were both dead with every setter reporting success. Starting the I2S clocks before
  the codecs (0.4.25) did not fix it: its boot self-check still read exact zeros with the
  registers correct. The cause is the board: the unit is the 1.75C (no expander at 0x20, no RTC
  on the bus), whose MCLK is GPIO 16, not the 1.75's 42, so both codecs ran unclocked. 0.4.26
  picks the pin from the bus (`board.h`'s `board_round_mclk_gpio`); PWR is the
  top side button and needs no firmware. Added at the owner's ask: on battery it dims at 5
  minutes and switches off at 7 (the AXP2101's software off, PWR to start), on USB never, and
  holding BOOT now switches it off the same way. Sound and microphone confirmed working on
  0.4.26. From the owner's first look: the name slanted along the rim made the pet look tilted,
  so 0.4.27 draws it level, top left, inside the glass, above the head at rest and behind
  the pet when a jump or a tilt reaches it. Still
  to read off the board: centring, brightness, and whether a power-off on USB cuts the rails. The rest, as
  planned: The facts the documents cannot settle, read off the first
  unit: four corner taps for the touch mirroring (the C6's CST9220 needed a different mapping
  than the vendor's), the image sitting centred (the gap), runtime brightness, the PWR button
  (AXP PEK, or expander pin 4), and the IMU's axes for the lean and the games. Then this plan
  archives.
