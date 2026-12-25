#pragma once

#include <stdbool.h>
#include <stdint.h>

/* THE CORNERS THE ROUND GLASS CANNOT SHOW, TURNED TO FOLLOW ITS RIM.
 *
 * On the round 1.75 the 368x448 frame sits whole inside the 466 square (board.h), and a circle
 * loses only its top corners: the name and the game score top-left, LISTENING and the game's
 * BEST/LEVEL top-right. Each corner is a BAND, a rectangle of the frame. A caller draws into the
 * band's own scratch buffer in frame coordinates, exactly as it would have drawn into the frame,
 * and `rim_end` lays the band along the rim at 45 degrees, just inside it. The geometry is the
 * approved mock's (docs/mocks/jpanel-round/, layout C), so the bench and the glass agree.
 *
 * Pure C, no ESP dependencies: the host suite pins the placement, and the browser bench draws it.
 * On the 1.8 the bands are never used and nothing here runs. */

typedef enum {
    RIM_TOP_LEFT,  /* the name, the game score */
    RIM_TOP_RIGHT, /* LISTENING and its dot, BEST/LEVEL */
    RIM_BANDS,
} rim_band_t;

typedef struct {
    int sx, sy, sw, sh; /* the band, in frame coordinates */
    int cx, cy;         /* where its centre lands, in frame coordinates */
    int rot_deg;        /* its turn, clockwise on the glass */
} rim_geom_t;

const rim_geom_t *rim_geom(rim_band_t b);

/* The band's scratch, cleared to black, `sw` x `sh`. Draw into it at (x - sx, y - sy). */
uint16_t *rim_begin(rim_band_t b);

/* Lays the band's lit pixels into `fb` (FACE_W x FACE_H), turned, `dy` lower than its place
   (the square's top when the panel is on its side). Black stays transparent, so the pet behind
   shows through between the letters. */
void rim_end(uint16_t *fb, rim_band_t b, int dy);

/* Text in one call: `font_draw` at frame (x, y), through the band. */
void rim_text(uint16_t *fb, rim_band_t b, int dy, int x, int y, int scale, const char *s,
              uint16_t colour);

/* Whether frame point (fx, fy) is on the band as the glass shows it, padded by `pad` px. */
bool rim_hit(rim_band_t b, int dy, int fx, int fy, int pad);

/* THE NAME, LEVEL, AT THE TOP OF THE CIRCLE. Along the rim it read as the way up, and a pet
   standing straight under a slanted word looked tilted (owner, 2026-12-25). Centred at frame row
   `RIM_LEVEL_Y` the glass is ~218 px wide, room for 16 letters at scale 2, and the pet's crest
   starts well below. Drawn straight into `fb`, `dy` lower, as the corner text is. */
#define RIM_LEVEL_Y 18
void rim_level_text(uint16_t *fb, int dy, int scale, const char *s, uint16_t colour);

/* Whether frame point (fx, fy) is on that level text, `s` at `scale`, padded by `pad` px. */
bool rim_level_hit(int dy, int fx, int fy, int pad, int scale, const char *s);
