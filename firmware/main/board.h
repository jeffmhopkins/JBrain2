#pragma once

/* WHICH GLASS THIS IMAGE DRAWS ON. One source, two boards: the twins' ESP32-S3-Touch-AMOLED-1.8
 * (368x448, the default) and the round ESP32-S3-Touch-AMOLED-1.75 (466x466), which is the 1.8's
 * own family with a different panel, touch chip and microphones (docs/plans/ROUND_PANEL_PLAN.md).
 *
 * The round build sets CONFIG_JP_BOARD_ROUND (`sdkconfig.round`). The pure-C files never see
 * sdkconfig.h on the host or in the browser bench, so there `-DJP_ROUND=1` picks the round
 * drawing instead, and the same switch reaches both. */
#if defined(__has_include)
#if __has_include("sdkconfig.h")
#include "sdkconfig.h"
#endif
#endif

#ifndef JP_ROUND
#if defined(CONFIG_JP_BOARD_ROUND) && CONFIG_JP_BOARD_ROUND
#define JP_ROUND 1
#else
#define JP_ROUND 0
#endif
#endif

/* THE ROUND EDITION DRAWS THE SAME 368x448 FRAME, PIXEL FOR PIXEL, in the middle of the 466 square
 * (owner's pick, 2026-12-24: layout C of docs/mocks/jpanel-round/). The frame fits the square with
 * 49 px either side and 9 above and below, so the blit is a straight copy at an offset, and the
 * only things the circle hides are the frame's top corners: those are moved by `rim.c`. */
#define GLASS_ROUND_SIDE 466
#define GLASS_ROUND_OX ((GLASS_ROUND_SIDE - 368) / 2)
#define GLASS_ROUND_OY ((GLASS_ROUND_SIDE - 448) / 2)

/* The `?board=` the box files this panel's firmware under (backend/src/jbrain/api/endpoint.py
   BOARDS). Absent is the 1.8, which every panel built before there was a second kind sends. */
#define BOARD_ROUND_ID "s3-amoled-175"

/* TWO ROUND BOARDS, ONE NAME, AND THE MASTER CLOCK IS WHERE THEY DIFFER. Waveshare sells the
   ESP32-S3-Touch-AMOLED-1.75 and the 1.75C; same glass, same codecs, same I2S data lines, but
   the 1.75 takes MCLK on GPIO42 and the 1.75C on GPIO16 (waveshare_boards 0.4.1,
   esp32_s3_touch_amoled_1_75 and _1_75c board_peripherals.yaml). The first unit here answered
   with no expander at 0x20 and no RTC, which is the 1.75C, and with MCLK driven to 42 both chips
   took every setting and ran on no clock: silent speaker, exact-zero microphone. The 1.75 carries
   a TCA9554 at 0x20 and the 1.75C carries none, so the bus says which board this is. */
#define BOARD_ROUND_EXPANDER_ADDR 0x20

static inline int board_round_mclk_gpio(int expander_present)
{
    return expander_present ? 42 : 16;
}
