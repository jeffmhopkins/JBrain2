#include "rim.h"

#include <assert.h>
#include <math.h>
#include <string.h>

#ifdef ESP_PLATFORM
#include "esp_attr.h"
#endif
#ifndef EXT_RAM_BSS_ATTR
#define EXT_RAM_BSS_ATTR
#endif

#include "board.h"
#include "face.h"
#include "font.h"

/* Polar placements on the glass, from the glass's centre: the angle of the band's centre, its
   distance, and its turn (the tangent there). Each is the outermost spot where all four of the
   turned band's corners are both on the circle (radius 233, 2 px spare) and inside the frame the
   blit sends (49..417 x 9..457 of the glass): the frame's side edge, not the rim, is what stops a
   45 degree band, so both sit a little higher than 45. Found by search over the angle and
   radius; `test_rim_bands_sit_inside_the_circle` holds them to it. */
#define ROUND_R (GLASS_ROUND_SIDE / 2)

typedef struct {
    int sx, sy, sw, sh;
    int at_deg, r, rot_deg;
} rim_spec_t;

static const rim_spec_t SPEC[RIM_BANDS] = {
    [RIM_TOP_LEFT] = {4, 4, 116, 34, -128, 206, -38},
    [RIM_TOP_RIGHT] = {240, 4, 128, 70, -60, 186, 30},
};

/* In PSRAM on the panel: 18 KB of statics in internal RAM would break the DIRAM budget the
   firmware workflow holds every build to, and the 1.8 never touches it. */
#define SCRATCH_MAX (128 * 70)
EXT_RAM_BSS_ATTR static uint16_t s_scratch[SCRATCH_MAX];
static rim_geom_t s_geom[RIM_BANDS];
static bool s_ready;

static void ready(void)
{
    if (s_ready) return;
    for (int i = 0; i < RIM_BANDS; i++) {
        const rim_spec_t *p = &SPEC[i];
        /* The one scratch serves every band: a band grown past it would overrun it silently. */
        assert(p->sw * p->sh <= SCRATCH_MAX);
        const float a = (float)p->at_deg * (float)M_PI / 180.0f;
        s_geom[i] = (rim_geom_t){
            .sx = p->sx, .sy = p->sy, .sw = p->sw, .sh = p->sh,
            .cx = (int)lrintf(ROUND_R + p->r * cosf(a)) - GLASS_ROUND_OX,
            .cy = (int)lrintf(ROUND_R + p->r * sinf(a)) - GLASS_ROUND_OY,
            .rot_deg = p->rot_deg,
        };
    }
    s_ready = true;
}

const rim_geom_t *rim_geom(rim_band_t b)
{
    ready();
    return &s_geom[b];
}

uint16_t *rim_begin(rim_band_t b)
{
    const rim_geom_t *g = rim_geom(b);
    memset(s_scratch, 0, (size_t)g->sw * (size_t)g->sh * sizeof(uint16_t));
    return s_scratch;
}

void rim_end(uint16_t *fb, rim_band_t b, int dy)
{
    const rim_geom_t *g = rim_geom(b);
    const float a = (float)g->rot_deg * (float)M_PI / 180.0f;
    const float c = cosf(a), s = sinf(a);
    /* Half the turned band's bounding box: every destination pixel that could be lit. */
    const int ext = (int)ceilf(0.5f * (fabsf(c) * (float)g->sw + fabsf(s) * (float)g->sh)) + 1;
    const int eyt = (int)ceilf(0.5f * (fabsf(s) * (float)g->sw + fabsf(c) * (float)g->sh)) + 1;
    const int cy = g->cy + dy;
    /* Walked from the destination back to the source, nearest pixel: every glass pixel is
       written at most once and the letters have no holes, which a forward stamp would leave. */
    for (int y = cy - eyt; y <= cy + eyt; y++) {
        if (y < 0 || y >= FACE_H) continue;
        for (int x = g->cx - ext; x <= g->cx + ext; x++) {
            if (x < 0 || x >= FACE_W) continue;
            const float px = (float)(x - g->cx), py = (float)(y - cy);
            const int u = (int)floorf(px * c + py * s + 0.5f * (float)g->sw);
            const int v = (int)floorf(-px * s + py * c + 0.5f * (float)g->sh);
            if (u < 0 || u >= g->sw || v < 0 || v >= g->sh) continue;
            const uint16_t p = s_scratch[v * g->sw + u];
            if (p != 0) fb[y * FACE_W + x] = p;
        }
    }
}

void rim_text(uint16_t *fb, rim_band_t b, int dy, int x, int y, int scale, const char *s,
              uint16_t colour)
{
    const rim_geom_t *g = rim_geom(b);
    uint16_t *band = rim_begin(b);
    font_draw(band, g->sw, g->sh, x - g->sx, y - g->sy, scale, s, colour);
    rim_end(fb, b, dy);
}

bool rim_hit(rim_band_t b, int dy, int fx, int fy, int pad)
{
    const rim_geom_t *g = rim_geom(b);
    const float a = (float)g->rot_deg * (float)M_PI / 180.0f;
    const float px = (float)(fx - g->cx), py = (float)(fy - g->cy - dy);
    const float u = px * cosf(a) + py * sinf(a), v = -px * sinf(a) + py * cosf(a);
    return fabsf(u) <= 0.5f * (float)g->sw + (float)pad && fabsf(v) <= 0.5f * (float)g->sh + (float)pad;
}

/* The level text's left edge: 6 px inside the glass at its top row, the narrower of its two
   edge rows (it is above the circle's middle at any `dy` a panel uses). */
static int level_x(int dy)
{
    const float gy = (float)(RIM_LEVEL_Y + dy + GLASS_ROUND_OY) - (float)ROUND_R;
    const float hw = sqrtf((float)(ROUND_R * ROUND_R) - gy * gy);
    return (int)ceilf((float)ROUND_R - hw) - GLASS_ROUND_OX + 6;
}

void rim_level_text(uint16_t *fb, int dy, int scale, const char *s, uint16_t colour)
{
    /* BEHIND THE PET: a jump, a boing or a tilted head reaches up here, and the name painted
       over his head looks like damage. Drawn into the scratch and laid only on black, the
       background face_draw leaves, so he passes in front of it. */
    const int x0 = level_x(dy), y0 = RIM_LEVEL_Y + dy;
    const int w = font_text_w(s, scale), h = FONT_H * scale;
    if (w <= 0 || w * h > SCRATCH_MAX) return;
    memset(s_scratch, 0, (size_t)w * (size_t)h * sizeof(uint16_t));
    font_draw(s_scratch, w, h, 0, 0, scale, s, colour);
    for (int v = 0; v < h; v++) {
        const int y = y0 + v;
        if (y < 0 || y >= FACE_H) continue;
        for (int u = 0; u < w; u++) {
            const int x = x0 + u;
            if (x < 0 || x >= FACE_W) continue;
            const uint16_t p = s_scratch[v * w + u];
            if (p != 0 && fb[y * FACE_W + x] == 0) fb[y * FACE_W + x] = p;
        }
    }
}

bool rim_level_hit(int dy, int fx, int fy, int pad, int scale, const char *s)
{
    const int x0 = level_x(dy) - pad, x1 = level_x(dy) + font_text_w(s, scale) + pad;
    const int y0 = RIM_LEVEL_Y + dy - pad, y1 = RIM_LEVEL_Y + dy + FONT_H * scale + pad;
    return fx >= x0 && fx <= x1 && fy >= y0 && fy <= y1;
}
