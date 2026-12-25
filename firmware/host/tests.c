/* Host tests for the firmware's pure-C modules.
 *
 * Mirrors `frontend/src/pet/{face,rig,variants}.test.ts`, because the panel runs a port of
 * those modules and a port that drifts from its reference is worse than no port. Each case
 * below asserts a property the source file's comments claim — not the values, which are
 * transcribed and would only be re-typed here, but the INVARIANTS, which are what a
 * transcription can silently break.
 */

#include <assert.h>
#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "jpanel_types.h"
#include "cadence.h"
#include "reach.h"
#include "calib.h"
#include "caption.h"
#include "confirm.h"
#include "emotion.h"
#include "face.h"
#include "font.h"
#include "gesture.h"
#include "orient.h"
#include "ring.h"
#include "poop.h"
#include "tickle.h"
#include "game.h"
#include "screen.h"
#include "rig.h"
#include "variants.h"
#include "cue.h"
#include "vocab.h"
#include "wsproto.h"
#include "board.h"
#include "rim.h"

static int checks;
#define CHECK(c, msg)                                            \
    do {                                                         \
        checks++;                                                \
        if (!(c)) {                                              \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, (msg)); \
            exit(1);                                             \
        }                                                        \
    } while (0)

/* ---- emotion ---------------------------------------------------------------------- */

static void test_emotion_mirror(void)
{
    face_params_t f;
    emotion_resolve(FACE_HAPPY, &f);
    /* A mirrored emotion flips the lid ANGLE and nothing else: flipping coverage too would
       undo the asymmetry that is the entire signal for curious and silly. */
    CHECK(f.l.ua == -f.r.ua, "happy mirrors the lid angle");
    CHECK(f.l.uy == f.r.uy, "happy does not mirror upper coverage");
    CHECK(f.l.ly == f.r.ly, "happy does not mirror lower coverage");
    CHECK(f.l.sx == f.r.sx, "happy does not mirror scale");
}

static void test_emotion_asymmetry(void)
{
    face_params_t c, s;
    emotion_resolve(FACE_CURIOUS, &c);
    emotion_resolve(FACE_SILLY, &s);
    /* Asymmetry IS the emotion here. If a refactor mirrors these, both stop reading. */
    CHECK(c.l.uy != c.r.uy, "curious is asymmetric in upper lid");
    CHECK(s.l.sx != s.r.sx, "silly is asymmetric in eye scale");
    CHECK(c.face_ang != 0.0f, "curious carries a head tilt");
}

static void test_emotion_distinct(void)
{
    /* Every face must differ from every other in GEOMETRY, because emotion is carried by lid
       geometry and never by colour (DESIGN.md). Two emotions that resolve to the same numbers
       are two names for one feeling. */
    face_params_t f[FACE_KEY_COUNT];
    for (int i = 0; i < FACE_KEY_COUNT; i++) emotion_resolve((face_key_t)i, &f[i]);
    for (int i = 0; i < FACE_KEY_COUNT; i++) {
        for (int j = i + 1; j < FACE_KEY_COUNT; j++) {
            CHECK(memcmp(&f[i], &f[j], sizeof(face_params_t)) != 0, "faces are distinct");
        }
    }
}

static void test_emotion_bad_key(void)
{
    face_params_t bad, happy;
    emotion_resolve((face_key_t)999, &bad);
    emotion_resolve(FACE_HAPPY, &happy);
    /* A panel that draws nothing is worse than one that smiles. */
    CHECK(memcmp(&bad, &happy, sizeof(face_params_t)) == 0, "unknown key falls back to happy");
    emotion_resolve(FACE_HAPPY, NULL); /* must not crash */
}

static void test_approach(void)
{
    float v = 0.0f;
    for (int i = 0; i < 40; i++) v = emotion_approach(v, 1.0f, 1.0f);
    CHECK(fabsf(v - 1.0f) < 0.001f, "approach converges");
    /* Clamped at 1, or a fast emotion would overshoot and ring. */
    float o = 0.0f;
    o = emotion_approach(o, 1.0f, 100.0f);
    CHECK(o == 1.0f, "approach never overshoots");
    float n = 0.5f;
    n = emotion_approach(n, 1.0f, -5.0f);
    CHECK(n == 0.5f, "a negative rate does not move backwards");
}

/* ---- rig -------------------------------------------------------------------------- */

static void test_idle_never_still(void)
{
    /* "A character that is ever perfectly still reads as dead." */
    rig_pose_t a, b;
    rig_for(ACT_NONE, 0.0f, 1.0f, 0, &a);
    rig_for(ACT_NONE, 0.0f, 1.0f, 2200, &b);
    CHECK(a.arm_l != b.arm_l, "the idle sway moves");

    figure_pose_t fa, fb;
    rig_figure(ACT_NONE, 0.0f, 1.0f, 0, 0.0f, &fa);
    rig_figure(ACT_NONE, 0.0f, 1.0f, 2200, 0.0f, &fb);
    CHECK(fa.sy != fb.sy, "breathing runs under the idle pose too");
}

static void test_gag_has_a_hold(void)
{
    /* The hold IS the punchline: anticipation, a short act, then a long hold. If the hold ever
       becomes shorter than the act, the pratfall becomes a twitch. */
    figure_pose_t f;
    int puff = 0, total = 0;
    for (int i = 0; i <= 100; i++) {
        rig_figure(ACT_FART, (float)i / 100.0f, 1.0f, 0, 0.0f, &f);
        if (f.extra == EXTRA_PUFF) puff++;
        total++;
    }
    CHECK(puff > total / 3, "the gag holds for a good fraction of its duration");
    rig_figure(ACT_FART, 0.05f, 1.0f, 0, 0.0f, &f);
    CHECK(f.extra == EXTRA_NONE, "the gag anticipates before it acts");
    CHECK(rig_spec(ACT_FART)->gag, "fart is a gag");
    CHECK(rig_spec(ACT_FART)->face == FACE_BEWILDERED, "gags resolve to bewildered");
}

static void test_peekaboo(void)
{
    /* Rise, hold, fall — and the hands must actually reach the eyes, or hide is the squat it
       used to be on the Wall. */
    rig_pose_t p;
    rig_for(ACT_HIDE, 0.0f, 1.0f, 0, &p);
    CHECK(p.hands_up < 0.05f, "hands start down");
    rig_for(ACT_HIDE, 0.4f, 1.0f, 0, &p);
    CHECK(p.hands_up > 0.99f, "hands are fully up in the middle");
    rig_for(ACT_HIDE, 1.0f, 1.0f, 0, &p);
    CHECK(p.hands_up < 0.05f, "hands come down again");
    for (int i = 0; i <= 100; i++) {
        rig_for(ACT_HIDE, (float)i / 100.0f, 1.0f, 0, &p);
        CHECK(p.hands_up >= 0.0f && p.hands_up <= 1.0f, "hands_up stays in range");
    }
}

static void test_every_action_moves(void)
{
    /* On a panel a child is holding, "nothing happened" is indistinguishable from "broken".
       Every action must differ from the idle pose somewhere in its run. */
    for (int a = ACT_NONE + 1; a < ACT_COUNT; a++) {
        int moved = 0;
        rig_pose_t idle, p;
        figure_pose_t fi, fp;
        for (int i = 1; i < 100 && !moved; i++) {
            const float q = (float)i / 100.0f;
            rig_for(ACT_NONE, q, 1.0f, 0, &idle);
            rig_for((action_t)a, q, 1.0f, 0, &p);
            rig_figure(ACT_NONE, q, 1.0f, 0, 0.0f, &fi);
            rig_figure((action_t)a, q, 1.0f, 0, 0.0f, &fp);
            if (memcmp(&idle, &p, sizeof(p)) != 0 || memcmp(&fi, &fp, sizeof(fp)) != 0) moved = 1;
        }
        CHECK(moved, "every action visibly differs from idle");
        CHECK(rig_spec((action_t)a)->dur_ms > 0, "every action has a duration");
    }
}

/* ---- variants --------------------------------------------------------------------- */

static void test_pick_always_answers(void)
{
    /* "It can never fail." Hammer one instant so every cooldown is live, and it must still
       hand back an action a child can see. */
    pool_memory_t mem;
    variants_reset(&mem);
    for (int i = 0; i < 400; i++) {
        const int a = variants_pick(POOL_POKE, &mem, 1000, (uint32_t)(i * 2654435761u));
        CHECK(a > ACT_NONE && a < ACT_COUNT, "pick returns a real action");
    }
}

static void test_cooldown_suppresses_recency(void)
{
    /* Recency is suppressed WITHIN a pool: poke twice in a row and you should not get the
       same reaction, because that is what makes the toy stop being interesting. */
    pool_memory_t mem;
    variants_reset(&mem);
    int same = 0;
    int prev = variants_pick(POOL_POKE, &mem, 1000, 7u);
    for (int i = 1; i < 6; i++) {
        const int a = variants_pick(POOL_POKE, &mem, (uint32_t)(1000 + i * 200), 7u + (uint32_t)i * 13u);
        if (a == prev) same++;
        prev = a;
    }
    CHECK(same == 0, "a rapid burst never repeats a cooling variant");
}

static void test_pool_spreads(void)
{
    /* Over a long run with cooldowns expiring, more than one variant must actually appear —
       a weighted table that always returns its first entry is a pool of one. */
    pool_memory_t mem;
    variants_reset(&mem);
    int seen[ACT_COUNT];
    memset(seen, 0, sizeof(seen));
    for (int i = 0; i < 300; i++) {
        const int a = variants_pick(POOL_POKE, &mem, (uint32_t)(i * 60000), (uint32_t)(i * 1103515245u + 12345u));
        seen[a] = 1;
    }
    int n = 0;
    for (int i = 0; i < ACT_COUNT; i++) n += seen[i];
    CHECK(n >= 4, "the pool spreads over several variants");
}

static void test_penalty(void)
{
    pool_memory_t mem;
    variants_reset(&mem);
    /* The first poke of a burst lands at full magnitude, even at t=0 — 0 ms is a real time on
       this device, and reading it as "12 seconds ago" would soften the very first reaction. */
    CHECK(variants_penalty(POOL_POKE, &mem, 0) == 1.0f, "the first firing is full magnitude");
    float last = 1.0f;
    for (int i = 1; i < 20; i++) {
        const float m = variants_penalty(POOL_POKE, &mem, (uint32_t)(i * 300));
        CHECK(m <= last + 1e-6f, "a burst decays monotonically");
        CHECK(m >= PENALTY_FLOOR - 1e-6f, "the penalty never goes below the floor");
        last = m;
    }
    CHECK(last <= PENALTY_FLOOR + 1e-6f, "a long burst reaches the floor");
    /* "Leave it alone for 12 s and it is fresh again." */
    const float fresh = variants_penalty(POOL_POKE, &mem, (uint32_t)(20 * 300 + PENALTY_RESET_MS + 1));
    CHECK(fresh == 1.0f, "the penalty resets after a quiet gap");
}

/* ---- face ------------------------------------------------------------------------- */

static uint16_t *fb;

static long non_black(void)
{
    long n = 0;
    for (long i = 0; i < (long)FACE_W * FACE_H; i++)
        if (fb[i] != 0) n++;
    return n;
}

static void test_the_default_form_is_the_ostrich(void)
{
    /* The twins asked for it, so it is what a panel shows out of the box. A regression here
       is silent — the robot draws perfectly well — which is exactly why it is asserted. */
    face_state_t st;
    face_rest(&st);
    CHECK(st.form == FORM_OSTRICH, "rest is the ostrich");
}

static void test_both_forms_draw_and_differ(void)
{
    /* Two forms that render identically would mean the switch does nothing, and nothing in
       the rest of the suite would notice. */
    face_state_t st;
    face_rest(&st);
    uint16_t *other = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(other != NULL, "scratch frame allocated");
    st.form = FORM_OSTRICH;
    face_draw(fb, 0, &st);
    const long ostrich_lit = non_black();
    memcpy(other, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    st.form = FORM_ROBOT;
    face_draw(fb, 0, &st);
    CHECK(ostrich_lit > 8000, "the ostrich covers a real part of the panel");
    CHECK(non_black() > 8000, "and so does the robot");
    CHECK(memcmp(other, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t)) != 0,
          "the two forms are not the same picture");
    free(other);
}

static void test_draw_produces_a_robot(void)
{
    face_state_t st;
    face_rest(&st);
    st.form = FORM_ROBOT;
    memset(fb, 0xAB, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    face_draw(fb, 0, &st);
    const long lit = non_black();
    CHECK(lit > 8000, "the robot covers a real part of the panel");
    CHECK(lit < (long)FACE_W * FACE_H, "the robot does not fill the whole panel");
}

static void test_every_face_and_action_draws(void)
{
    /* The renderer must survive every combination the rig can hand it. A NaN or a negative
       radius here is a panel that shows nothing, in a bedroom, with no console. */
    for (int k = 0; k < FACE_KEY_COUNT; k++) {
        for (int a = 0; a < ACT_COUNT; a++) {
            for (int step = 0; step <= 4; step++) {
                face_state_t st;
                face_rest(&st);
                emotion_resolve((face_key_t)k, &st.eyes);
                const float p = (float)step / 4.0f;
                rig_for((action_t)a, p, 1.0f, (uint32_t)(step * 400), &st.rig);
                rig_figure((action_t)a, p, 1.0f, (uint32_t)(step * 400), st.eyes.face_ang,
                           &st.fig);
                st.open = step == 2 ? 0.0f : 1.0f;
                st.startle = step == 1 ? 1.0f : 0.0f;
                for (int f = 0; f < FORM_COUNT; f++) {
                    st.form = (face_form_t)f;
                    face_draw(fb, k % face_colour_count(), &st);
                    CHECK(non_black() > 2000,
                          "every face/action/form combination draws something");
                }
            }
        }
    }
}

/* The renderer's own RGB565-byte-swapped packing, so the test can name a colour. Counting
   non-black pixels cannot see a blink at all: the eye is drawn OVER the head, so shutting it
   swaps one non-black colour for another and the silhouette is identical. */
#define CUE_RATE 16000

static uint16_t rgb565(uint8_t r, uint8_t g, uint8_t b)
{
    const uint16_t c = (uint16_t)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
    return (uint16_t)((c >> 8) | (c << 8));
}

/* The figure's extent on the panel. */
static void bbox(int *x0, int *x1, int *y0, int *y1)
{
    *x0 = FACE_W;
    *x1 = -1;
    *y0 = FACE_H;
    *y1 = -1;
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W; x++) {
            if (fb[y * FACE_W + x] == 0) continue;
            if (x < *x0) *x0 = x;
            if (x > *x1) *x1 = x;
            if (y < *y0) *y0 = y;
            if (y > *y1) *y1 = y;
        }
    }
}

static long count_colour(uint16_t want)
{
    long n = 0;
    for (long i = 0; i < (long)FACE_W * FACE_H; i++)
        if (fb[i] == want) n++;
    return n;
}

/* ---- what is actually ON THE GLASS -------------------------------------------------
 *
 * Everything above this line compares POSE STRUCTS, and that is how four shipped actions
 * came to draw nothing at all. `wave` moved one float, so `test_every_action_moves` passed
 * while the arm it posed was hidden behind a head 216 px wide. `blush` set `fig.extra`, so
 * the same test passed while the cheeks were painted over by the head drawn after them —
 * ZERO pixels changed on the robot. `hide` drove `hands_up` to 1.0 while the hands it aimed
 * at the eyes were too small to cover them and the ostrich's wing was drawn behind the head
 * it was meant to be hiding.
 *
 * So these tests render frames and compare PIXELS. That is the only probe that can see the
 * difference between posing an action and performing one. */

static long frame_delta(const uint16_t *a, const uint16_t *b)
{
    long n = 0;
    for (long i = 0; i < (long)FACE_W * FACE_H; i++)
        if (a[i] != b[i]) n++;
    return n;
}

static void test_every_action_changes_the_picture(void)
{
    /* The floor is deliberately low — `blush` is two 16 px discs and can never reach what a
       whole-figure squash reaches — but it is far above nothing, and the three broken
       actions scored 0, 0 and 1525 against it. */
    const long FLOOR = 900;
    uint16_t *idle = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(idle != NULL, "scratch frame allocated");

    for (int f = 0; f < FORM_COUNT; f++) {
        for (int a = ACT_NONE + 1; a < ACT_COUNT; a++) {
            long best = 0;
            for (int step = 0; step <= 20; step++) {
                const float q = (float)step / 20.0f;
                face_state_t st;
                face_rest(&st);
                st.form = (face_form_t)f;
                rig_for(ACT_NONE, q, 1.0f, 0, &st.rig);
                rig_figure(ACT_NONE, q, 1.0f, 0, 0.0f, &st.fig);
                face_draw(fb, 0, &st);
                memcpy(idle, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));

                rig_for((action_t)a, q, 1.0f, 0, &st.rig);
                rig_figure((action_t)a, q, 1.0f, 0, 0.0f, &st.fig);
                face_draw(fb, 0, &st);
                const long d = frame_delta(idle, fb);
                if (d > best) best = d;
            }
            CHECK(best >= FLOOR, "every action changes real pixels on both forms");
        }
    }
    free(idle);
}

/* ---- the bird's own motion ---------------------------------------------------------- */

/* Render `a` on `form` at progress `q` with the clock at `t_ms`, into `dst`. */
static void render_at(uint16_t *dst, face_form_t form, action_t a, float q, uint32_t t_ms)
{
    face_state_t st;
    face_rest(&st);
    st.form = form;
    rig_for(a, q, 1.0f, t_ms, &st.rig);
    rig_figure(a, q, 1.0f, t_ms, 0.0f, &st.fig);
    face_draw(dst, 0, &st);
}

static void test_the_bird_moves_between_frames(void)
{
    /* `test_every_action_changes_the_picture` asks whether an action differs from IDLE, which
       a single frozen pose satisfies. A child watching does not compare against an idle they
       never see — they see one frame after another, and a pose that holds still for a second
       reads as a hang. So this measures FRAME TO FRAME.

       The ostrich failed it badly before the bird channels: `wave` moved 999 px between its
       biggest consecutive frames and `blush` 465, because everything on this form was driven
       off arm angles a bird does not have. The floor is set under the weakest action that now
       passes (`blush`, 1712) and over the strongest that did not (`wave`, 999).

       THE BIRD ONLY, and the floor is why. The robot's `blush` moves 1146 px between frames —
       it is nearly all static pink over a breathing body, which is what that action IS on that
       form. Holding the robot to a number calibrated for the bird would mean either loosening
       the floor until the pre-fix ostrich slips under it, or changing an approved robot
       animation to satisfy a test about a different form. The robot is unchanged by this work
       and `test_every_action_changes_the_picture` still covers it. */
    const long FLOOR = 1400;
    uint16_t *prev = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(prev != NULL, "scratch frame allocated");

    {
        const int f = FORM_OSTRICH;
        for (int a = ACT_NONE + 1; a < ACT_COUNT; a++) {
            const int dur = rig_spec((action_t)a)->dur_ms;
            long best = 0;
            for (int step = 0; step <= 40; step++) {
                const float q = (float)step / 40.0f;
                const uint32_t t = (uint32_t)(q * (float)dur);
                render_at(fb, (face_form_t)f, (action_t)a, q, t);
                if (step > 1) {
                    const long d = frame_delta(prev, fb);
                    if (d > best) best = d;
                }
                memcpy(prev, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
            }
            CHECK(best >= FLOOR, "every action moves the bird between consecutive frames");
        }
    }
    free(prev);
}

static void test_the_three_dances_differ_on_the_bird(void)
{
    /* `dance`, `bop` and `shimmy` share one arm pose in `rig_for` — three names for one robot
       animation, which is a decision about the ROBOT. The ostrich has no arms, so inheriting
       it meant the bird performed the identical animation under three different words: at a
       matched clock the frames were byte-for-byte equal. They are separate cases in
       `bird_channels` now, and this is what stops them merging again. */
    uint16_t *other = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(other != NULL, "scratch frame allocated");
    const action_t DANCES[] = {ACT_DANCE, ACT_BOP, ACT_SHIMMY};

    for (unsigned i = 0; i < 3; i++) {
        for (unsigned j = i + 1; j < 3; j++) {
            long best = 0;
            for (int step = 0; step <= 20; step++) {
                const float q = (float)step / 20.0f;
                render_at(fb, FORM_OSTRICH, DANCES[i], q, (uint32_t)(step * 100));
                memcpy(other, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
                render_at(fb, FORM_OSTRICH, DANCES[j], q, (uint32_t)(step * 100));
                const long d = frame_delta(other, fb);
                if (d > best) best = d;
            }
            CHECK(best > 3000, "the bird's three dances are three different dances");
        }
    }
    free(other);
}

/* The lit span on one figure-space row, as [lo, hi]; hi < lo when the row is empty. */
static void lit_span(int dy, int *lo, int *hi)
{
    const int y = FACE_H / 2 + dy;
    *lo = FACE_W;
    *hi = -1;
    for (int x = 0; x < FACE_W; x++) {
        if (fb[y * FACE_W + x] == 0) continue;
        if (x < *lo) *lo = x;
        *hi = x;
    }
}

static void test_the_bird_keeps_its_head_on_its_neck(void)
{
    /* The neck segments were drawn at a bare `ox` while the head sat at `ox + tilt`, so a head
       tilt slid the head sideways and left the neck behind — the join SMEARED rather than
       leaned. It is invisible to any test that counts pixels, because no pixels are lost; they
       move. It shows up as the width of the row at the join:

                          tilt 0        tilt +14
         before          170..206 (37)  170..218 (49)   left edge pinned, right edge dragged
         after           170..206 (37)  185..221 (37)   translates, keeps its width

       So: the join may LEAN, but it may not get wider. dy -60 is the topmost row that is neck
       rather than head — the head reaches down to about -70, which is the trap that made an
       earlier version of this test measure the head twice and conclude there was no bug. */
    int lo0, hi0;
    face_state_t st;
    face_rest(&st);
    st.form = FORM_OSTRICH;
    face_draw(fb, 0, &st);
    lit_span(-60, &lo0, &hi0);
    const int w0 = hi0 - lo0 + 1;
    CHECK(w0 > 20, "the neck is visible below the head");

    for (int sgn = -1; sgn <= 1; sgn += 2) {
        face_rest(&st);
        st.form = FORM_OSTRICH;
        rig_figure(ACT_NONE, 0.0f, 1.0f, 0, (float)sgn * 14.0f, &st.fig);
        face_draw(fb, 0, &st);
        int lo, hi;
        lit_span(-60, &lo, &hi);
        const int w = hi - lo + 1;
        CHECK(w <= w0 + 3, "a tilt leans the neck rather than smearing the join");
        CHECK(lo != lo0 || hi != hi0, "a tilt actually moves the neck");
    }
}

static void test_the_side_mounted_fit_stays_in_the_square(void)
{
    /* THE PANEL MOUNTED WITH ITS CABLE OUT THE SIDE. A quarter turn maps a SQUARE onto
       itself, which is the only reason the rotated blit needs no second framebuffer — so the
       figure renders into a 368x368 region of the 368x448 frame, scaled by 368/448.
       
       TWO DIFFERENT QUESTIONS, and the first version of this test asked only the strict one
       and failed. Nothing may clip AT REST — a pet that is cropped while standing still is
       simply drawn wrong. But eliminating clipping at the PEAK OF A GAG needs scale 0.66, a
       third smaller than portrait, and §10.4at already rejected that exact trade for the
       portrait figure: "shrinking the approved bird by a sixth to save an average of four
       pixels a frame, on a figure already 428 px tall in a 448 px panel, is the wrong trade
       on a 29 mm screen; a cropped toe at the peak of a gag reads as energy." Shrinking by a
       third to save a crest tip during a boing is the same trade and worse.
       
       So: strict at rest, and bounded by the tolerance portrait already accepts elsewhere. */
    const int SQ = FACE_W;
    const int SQ_Y0 = (FACE_H - SQ) / 2;
    face_set_fit((float)SQ / (float)FACE_H, SQ_Y0 + (int)(SQ * 0.545f));

    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        face_draw(fb, 0, &st);
        int x0, x1, y0, y1;
        bbox(&x0, &x1, &y0, &y1);
        CHECK(y0 >= SQ_Y0 && y1 < SQ_Y0 + SQ, "at rest the figure is wholly inside the square");
    }

    int poses = 0, clipped = 0;
    for (int f = 0; f < FORM_COUNT; f++) {
        for (int a = ACT_NONE + 1; a < ACT_COUNT; a++) {
            /* The birthday's confetti covers the whole frame on purpose, and the hat drops in
               from above it: neither is the figure being cropped. */
            if (a == ACT_BIRTHDAY) continue;
            for (int step = 0; step <= 16; step++) {
                const float q = (float)step / 16.0f;
                face_state_t st;
                face_rest(&st);
                st.form = (face_form_t)f;
                rig_for((action_t)a, q, 1.0f, (uint32_t)(step * 200), &st.rig);
                rig_figure((action_t)a, q, 1.0f, (uint32_t)(step * 200), st.eyes.face_ang,
                           &st.fig);
                face_draw(fb, 0, &st);
                int x0, x1, y0, y1;
                bbox(&x0, &x1, &y0, &y1);
                if (y1 < y0) continue;
                poses++;
                if (y0 < SQ_Y0 || y1 >= SQ_Y0 + SQ) clipped++;
            }
        }
    }
    face_set_fit(1.0f, -1); /* leave the renderer as every other test expects it */
    /* Measured at 11.8% when this landed. The gate is the 15% §10.4at accepted for the
       portrait figure's own clipping, so a change that makes the side-mounted pet visibly
       more cropped than the portrait one has to argue for itself here. */
    CHECK(poses > 500, "enough poses sampled to mean anything");
    CHECK(clipped * 100 <= poses * 15, "a side-mounted gag clips no worse than portrait does");
}

/* The quarter turn itself, as `display.c` performs it. Duplicated here rather than shared
   because that file is full of ESP headers and this suite is the only place the index maths
   can be CHECKED rather than reasoned about — and an off-by-one in a permutation is a
   mirrored pet, which looks deliberate. */
static void rotate_square(const uint16_t *src, uint16_t *dst, bool clockwise)
{
    const int SQ = FACE_W, SQ_Y0 = (FACE_H - SQ) / 2, CS = 16;
    for (int x0 = 0; x0 < FACE_W; x0 += CS) {
        for (int c = 0; c < CS; c++) {
            const int x = x0 + c;
            const uint16_t *s = clockwise ? &src[(size_t)(SQ_Y0 + x) * FACE_W + (SQ - 1)]
                                          : &src[(size_t)(SQ_Y0 + SQ - 1 - x) * FACE_W];
            const int step = clockwise ? -1 : 1;
            for (int r = 0; r < SQ; r++) dst[(SQ_Y0 + r) * FACE_W + x] = s[r * step];
        }
    }
}

static void test_a_quarter_turn_is_a_permutation(void)
{
    /* Two properties, and together they are the whole correctness argument for the rotated
       blit: every destination pixel comes from exactly one source pixel (nothing is invented
       and nothing is lost), and turning one way then the other returns the original. */
    const int SQ = FACE_W, SQ_Y0 = (FACE_H - SQ) / 2;
    uint16_t *cw = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    uint16_t *back = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    uint16_t *src = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(cw != NULL && back != NULL && src != NULL, "scratch frames allocated");

    /* A pattern where every pixel in the square is distinct, so a duplicate or a dropped
       pixel cannot hide behind a neighbour of the same colour. */
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W; x++) src[y * FACE_W + x] = (uint16_t)(y * FACE_W + x);
    }
    memset(cw, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    rotate_square(src, cw, true);
    rotate_square(cw, back, false);

    long same = 0;
    for (int y = SQ_Y0; y < SQ_Y0 + SQ; y++) {
        for (int x = 0; x < FACE_W; x++) {
            if (back[y * FACE_W + x] == src[y * FACE_W + x]) same++;
        }
    }
    CHECK(same == (long)SQ * FACE_W, "clockwise then anticlockwise is the identity");

    /* A corner, by hand, because "it round-trips" is also true of doing nothing. */
    CHECK(cw[SQ_Y0 * FACE_W + 0] == src[SQ_Y0 * FACE_W + (SQ - 1)],
          "the square's top-right corner turns into its top-left");
    free(cw);
    free(back);
    free(src);
}

/* The inverse of `rotate_square`, as `display.c`'s `panel_to_frame` computes it. Duplicated
   for the same reason the rotation is: this is the only place the index maths can be checked
   rather than reasoned about, and these two functions are only correct as a PAIR. */
static void panel_to_frame(int quarter, int px, int py, int *fx, int *fy)
{
    const int SQ = FACE_W, SQ_Y0 = (FACE_H - SQ) / 2;
    switch (quarter) {
    case 1:
        *fx = SQ_Y0 + SQ - 1 - py;
        *fy = SQ_Y0 + px;
        break;
    case 3:
        *fx = py - SQ_Y0;
        *fy = SQ_Y0 + SQ - 1 - px;
        break;
    default:
        *fx = px;
        *fy = py;
        break;
    }
}

static void test_a_tap_lands_where_the_pixel_it_touched_came_from(void)
{
    /* THE OWNER: "while horizontal the touch screen indicators do not indicate where I
       actually tapped, it's like rotated 90 degrees or something." They were rotated 90
       degrees, exactly — by the blit, on the way out. The touch controller reports a point on
       the GLASS; the figure lives in the frame; and for two releases everything downstream of
       a finger read the first as if it were the second.

       The property is stronger than "there is a mapping": the mapping has to be the exact
       inverse of the one the blit applies, so the test asks the rotation itself. For every
       pixel of glass inside the square, the frame pixel `panel_to_frame` names must be the one
       the rotated blit actually put there. A sign error, a transposition or an off-by-one all
       fail this and all of them look deliberate on a screen. */
    const int SQ = FACE_W, SQ_Y0 = (FACE_H - SQ) / 2;
    uint16_t *src = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    uint16_t *out = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(src != NULL && out != NULL, "scratch frames allocated");
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W; x++) src[y * FACE_W + x] = (uint16_t)(y * FACE_W + x);
    }

    for (int q = 1; q <= 3; q += 2) {
        memset(out, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
        rotate_square(src, out, q == 1);
        long agree = 0, checked = 0;
        for (int py = SQ_Y0; py < SQ_Y0 + SQ; py++) {
            for (int px = 0; px < FACE_W; px++) {
                int fx, fy;
                panel_to_frame(q, px, py, &fx, &fy);
                checked++;
                if (fx < 0 || fx >= FACE_W || fy < 0 || fy >= FACE_H) continue;
                if (out[py * FACE_W + px] == src[fy * FACE_W + fx]) agree++;
            }
        }
        CHECK(agree == checked, "every tap maps to the frame pixel the blit drew there");
    }

    /* Upright and upside down are the identity, the second only because the marker is drawn
       AFTER `flip_frame` and the panel is then physically turned over. Two reversals that
       cancel — the same argument the lean needed, and the same one that is easy to talk
       yourself out of. */
    for (int q = 0; q <= 2; q += 2) {
        int fx, fy;
        panel_to_frame(q, 17, 300, &fx, &fy);
        CHECK(fx == 17 && fy == 300, "upright and inverted need no mapping here");
    }
    free(src);
    free(out);
}

static void test_the_zones_follow_the_scaled_figure(void)
{
    /* The quiet half of the same complaint. `face_zone` answers WHERE ON THE FIGURE a finger
       landed, and side-mounted the figure is a sixth smaller and sits at a different origin —
       so a zone test that ignored the fit was asking about a figure that is not on the glass.
       Poking the bird's neck answered as a leg, and nothing said so.

       The invariant: a point and the figure move TOGETHER. Take a point in portrait, put it
       through the same transform `face_draw` puts the drawing through, and the zone must not
       change. These are the numbers `display.c` passes to `face_set_fit`. */
    const int SQ = FACE_W, SQ_Y0 = (FACE_H - SQ) / 2;
    const float fit = (float)SQ / (float)FACE_H;
    const int fit_oy = SQ_Y0 + (int)(SQ * 0.545f);
    const int OX = FACE_W / 2, OY = (int)(FACE_H * 0.545f);

    for (int f = 0; f < FORM_COUNT; f++) {
        long agree = 0, sampled = 0, on_the_figure = 0;
        for (int y = 0; y < FACE_H; y += 3) {
            for (int x = 0; x < FACE_W; x += 3) {
                face_set_fit(1.0f, -1);
                const face_zone_t up = face_zone((face_form_t)f, x, y, false, 0);
                /* Where `face_draw` puts that same bit of figure when it is scaled. */
                const int sx = OX + (int)lrintf((float)(x - OX) * fit);
                const int sy = fit_oy + (int)lrintf((float)(y - OY) * fit);
                face_set_fit(fit, fit_oy);
                const face_zone_t side = face_zone((face_form_t)f, sx, sy, false, 0);
                sampled++;
                if (up != ZONE_NONE) on_the_figure++;
                if (up == side) agree++;
            }
        }
        face_set_fit(1.0f, -1);
        CHECK(on_the_figure > 800, "enough of the grid lands on the figure to mean anything");
        /* Not 100%: the round trip through two lrintf calls moves a point by up to half a
           pixel, which flips the verdict for points sitting exactly on a zone boundary. The
           old code disagreed on 30% of the grid; a budget of 2% catches any return of that
           while tolerating the rounding. */
        CHECK((sampled - agree) * 100 <= sampled * 2,
              "a zone does not move when the figure is scaled into the square");
    }
}

/* The largest symmetric lean at which EVERY form is still drawn whole, under the fit already
   set. Measured rather than asserted, because the answer depends on the drawn silhouette and
   the silhouettes change. */
static int clean_lean_limit(void)
{
    for (int lean = 0; lean <= 240; lean++) {
        for (int f = 0; f < FORM_COUNT; f++) {
            for (int sign = -1; sign <= 1; sign += 2) {
                face_state_t st;
                face_rest(&st);
                st.form = (face_form_t)f;
                st.lean = sign * lean;
                face_draw(fb, 0, &st);
                int x0, x1, y0, y1;
                bbox(&x0, &x1, &y0, &y1);
                if (x0 <= 0 || x1 >= FACE_W - 1) return lean - 1;
            }
        }
    }
    return 240;
}

static void test_the_lean_limits_are_the_room_that_exists(void)
{
    /* The owner, side-mounted: "he should be able to tilt and slide all over to the right and
       I'll put it to the left, not restrained as much."

       WHAT THIS TEST HAD TO STOP ASSERTING. The first version demanded the figure be wholly
       on screen at full lean, and portrait failed it — the shipped ±60 is already 30% past
       the point where the ostrich's tail crosses the left edge, and has been since it landed.
       That is deliberate, and §10.4at is where it was argued: "a cropped toe at the peak of a
       gag reads as energy" on a 29 mm screen. An invariant the shipped product violates is
       not an invariant, it is a bug report about the test.

       So the real property is PROPORTION. Measure the room each fit actually has, and require
       the side-mounted limit to be as generous as portrait's and no more — which is what
       makes 110 a measurement (85 x 60/46) rather than a number that felt about right. */
    const int SQ = FACE_W, SQ_Y0 = (FACE_H - SQ) / 2;

    face_set_fit(1.0f, -1);
    const int room_up = clean_lean_limit();
    face_set_fit((float)SQ / (float)FACE_H, SQ_Y0 + (int)(SQ * 0.545f));
    const int room_side = clean_lean_limit();
    face_set_fit(1.0f, -1);

    CHECK(room_up > 20 && room_side > room_up,
          "scaling into the square really does buy sideways room");
    /* Portrait's shipped generosity, as a ratio, is the budget the side limit may spend. */
    CHECK(FACE_LEAN_MAX * room_side <= FACE_LEAN_MAX_SIDE * room_up + room_up,
          "the side-mounted limit is at least as generous as portrait's");
    CHECK(FACE_LEAN_MAX_SIDE * room_up <= FACE_LEAN_MAX * room_side + room_side,
          "and no more generous, so the pet is not cropped worse for being on its side");

    /* And the crop that generosity buys stays small. At full lean the figure still covers most
       of the width it covers at rest — a pet sliding off the edge is not a lean. */
    for (int side = 0; side < 2; side++) {
        face_set_fit(side ? (float)SQ / (float)FACE_H : 1.0f,
                     side ? SQ_Y0 + (int)(SQ * 0.545f) : -1);
        for (int f = 0; f < FORM_COUNT; f++) {
            face_state_t st;
            face_rest(&st);
            st.form = (face_form_t)f;
            face_draw(fb, 0, &st);
            int x0, x1, y0, y1;
            bbox(&x0, &x1, &y0, &y1);
            const int rest_w = x1 - x0;
            for (int sign = -1; sign <= 1; sign += 2) {
                face_rest(&st);
                st.form = (face_form_t)f;
                st.lean = sign * (side ? FACE_LEAN_MAX_SIDE : FACE_LEAN_MAX);
                face_draw(fb, 0, &st);
                bbox(&x0, &x1, &y0, &y1);
                CHECK((x1 - x0) * 100 >= rest_w * 88, "full lean crops a sliver, not a limb");
            }
        }
    }
    face_set_fit(1.0f, -1); /* leave the renderer as every other test expects it */
}

/* Gravity at `deg` around the XY plane, at one g, as the accelerometer would report it. */
static void gravity_at(float deg, int *ax, int *ay)
{
    const float r = deg * (float)M_PI / 180.0f;
    *ax = (int)lrintf(cosf(r) * 8192.0f);
    *ay = (int)lrintf(sinf(r) * 8192.0f);
}

/* The rotated blit reads its source through `orient_panel_to_frame` and a touch is mapped back
   through it, so what has to hold is that the mapping IS a quarter turn of the square wherever
   the square has slid: every glass pixel in the window is exactly one frame pixel, the blit's
   per-row step is the one it assumes, and the slide is toward the lean. */
/* A shake is several jerks back and forth inside a second and a half; a bump, a pick-up or a
   panel set down is one or two. */
static void test_a_shake_is_several_jerks_not_one_bump(void)
{
    shake_t s;
    memset(&s, 0, sizeof(s));
    const int J = SHAKE_JERK_COUNTS + 500;
    /* A knock spread over two samples, then the panel set down a second later. */
    CHECK(!screen_shaken(&s, J, 1000) && !screen_shaken(&s, J, 1040), "a knock is not a shake");
    CHECK(!screen_shaken(&s, J, 2100), "nor is setting it down after");
    /* Ordinary handling below the jerk size, many times a second. */
    for (uint32_t t = 3000; t < 6000; t += 40) {
        CHECK(!screen_shaken(&s, SHAKE_JERK_COUNTS - 1, t), "carrying it about is not a shake");
    }
    /* Big jerks, but slow: a panel being turned over and back, once a second. */
    memset(&s, 0, sizeof(s));
    for (uint32_t t = 10000; t < 16000; t += 1000) {
        CHECK(!screen_shaken(&s, J, t), "slow big movements are not a shake");
    }
    /* A real shake: a jerk every 160 ms. */
    memset(&s, 0, sizeof(s));
    int fired = 0;
    uint32_t t = 20000;
    for (; t < 20000 + 4 * 160; t += 160) fired += screen_shaken(&s, J, t);
    CHECK(fired == 1, "four quick jerks are a shake");
    /* Keep shaking: one dizzy pet, then a rest, then another. */
    for (; t < 20000 + SHAKE_REST_MS - 200; t += 160) fired += screen_shaken(&s, J, t);
    CHECK(fired == 1, "shaking on is the same shake while he recovers");
    for (; t < 20000 + SHAKE_REST_MS + 2000; t += 160) fired += screen_shaken(&s, J, t);
    CHECK(fired == 2, "and a new one once he has");
}

/* Dizzy: he sits DOWN, the feet stay put, and stars go round. Love: hearts. */
static void test_dizzy_sits_down_and_love_shows_hearts(void)
{
    const uint16_t star = rgb565(0xFF, 0xD8, 0x4A), heart = rgb565(0xFF, 0x4F, 0x7B);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        rig_for(ACT_NONE, 0.5f, 1.0f, 0, &st.rig);
        rig_figure(ACT_NONE, 0.5f, 1.0f, 0, 0.0f, &st.fig);
        face_draw(fb, 0, &st);
        int x0, x1, y0, y1;
        bbox(&x0, &x1, &y0, &y1);
        const int rest_top = y0, rest_floor = y1;
        CHECK(count_colour(star) == 0 && count_colour(heart) == 0, "no stars or hearts at rest");

        rig_for(ACT_DIZZY, 0.5f, 1.0f, 0, &st.rig);
        rig_figure(ACT_DIZZY, 0.5f, 1.0f, 0, 0.0f, &st.fig);
        face_draw(fb, 0, &st);
        CHECK(count_colour(star) > 300, "dizzy: stars go round his head");
        /* The figure's top without the stars: the first row with anything but star yellow. */
        int top = -1;
        for (int y = 0; y < FACE_H && top < 0; y++) {
            for (int x = 0; x < FACE_W; x++) {
                const uint16_t c = fb[y * FACE_W + x];
                if (c != 0 && c != star) {
                    top = y;
                    break;
                }
            }
        }
        bbox(&x0, &x1, &y0, &y1);
        CHECK(top > rest_top + 20, "he sits: his head comes down");
        CHECK(y1 >= rest_floor - 12 && y1 <= rest_floor + 6, "and his feet stay on the floor");

        rig_for(ACT_LOVE, 0.45f, 1.0f, 0, &st.rig);
        rig_figure(ACT_LOVE, 0.45f, 1.0f, 0, 0.0f, &st.fig);
        face_draw(fb, 0, &st);
        CHECK(count_colour(heart) > 600, "love: hearts float up beside him");
    }
}

/* THE HEAD SHAKE'S SPEED, in sign changes a second of the figure's tilt. */
static float dizzy_shakes_per_s(void)
{
    const int dur = rig_spec(ACT_DIZZY)->dur_ms;
    int flips = 0;
    float last = 0.0f;
    for (int t = 0; t < dur; t += 5) {
        figure_pose_t f;
        rig_figure(ACT_DIZZY, (float)t / (float)dur, 1.0f, 0, 0.0f, &f);
        if ((f.tilt > 0.0f) != (last > 0.0f) && t > 0) flips++;
        last = f.tilt;
    }
    return (float)flips * 1000.0f / (float)dur;
}

static void test_dizzy_and_love_last_twice_as_long_at_the_same_speed(void)
{
    /* The owner: "the dizziness after being shaken. It should last twice as long. Go ahead and
       make the love animation twice as long also." Twice as LONG, not twice as slow: their
       motions are written against progress, so a longer duration on its own would have halved
       the speed of the head shake, the orbit and the hearts' climb. */
    CHECK(rig_spec(ACT_DIZZY)->dur_ms == 6400, "dizzy: 3.2 s became 6.4");
    CHECK(rig_spec(ACT_LOVE)->dur_ms == 5600, "love: 2.8 s became 5.6");
    const float hz = dizzy_shakes_per_s();
    CHECK(hz > 3.0f && hz < 3.9f, "the head shakes at 0.4.7's 3.4 flips a second, not half of it");

    /* The hearts: one at a time for most of the 5.6 s, each rising as fast as before. */
    const uint16_t heart = rgb565(0xFF, 0x4F, 0x7B);
    face_state_t st;
    face_rest(&st);
    int lit = 0;
    for (float p = 0.05f; p < 0.95f; p += 0.05f) {
        rig_for(ACT_LOVE, p, 1.0f, 0, &st.rig);
        rig_figure(ACT_LOVE, p, 1.0f, 0, 0.0f, &st.fig);
        face_draw(fb, 0, &st);
        if (count_colour(heart) > 100) lit++;
    }
    CHECK(lit >= 16, "hearts rise right through the longer love, with no empty stretch");
}

static void test_tickle_tickle_makes_him_laugh_and_laugh_again(void)
{
    /* The owner, first: "I want to say tickle tickle, and have it have an animation of giggling
       and laughing and being tickled." Then: "let's change tickle, to 'I'm going to tickle
       you' and then when that happens, pokes make him be tickled ... after five tickles." So
       the phrases WARN him (ACT_BRACE) and nothing said tickles him: fingers do. */
    int warned = 0;
    for (int i = 0; i < vocab_count(); i++) {
        const vocab_t *v = vocab_get(i);
        if (v->kind != VOCAB_ACTION) continue;
        CHECK(v->arg != ACT_TICKLE, "no phrase tickles him; the pokes do");
        if (v->arg == ACT_BRACE) {
            warned++;
            CHECK(strcmp(v->phrase, "im going to tickle you") == 0 ||
                      strcmp(v->phrase, "gonna tickle you") == 0,
                  "warned as a child warns, never by a bare 'tickle' a television says");
        }
    }
    CHECK(warned == 2, "both ways of saying it");
    CHECK(cue_for_action(ACT_BRACE) == CUE_BRACE && cue_for_action(ACT_TICKLE) == CUE_TICKLE,
          "the titter of the warning and the laugh of the tickle, each its own");

    /* FIVE TICKLES: four he holds out against, the fifth gets him, and the warning is spent. */
    tickle_t tk;
    tickle_reset(&tk);
    CHECK(tickle_poke(&tk, 1000) == TICKLE_NO, "unwarned, a poke is a poke");
    tickle_arm(&tk, 2000);
    for (int i = 1; i < TICKLE_POKES; i++) {
        CHECK(tickle_poke(&tk, 2000 + (uint32_t)i * 900) == TICKLE_SMALL, "a giggle each");
    }
    CHECK(tickle_poke(&tk, 7000) == TICKLE_BIG, "and the fifth sets him off");
    CHECK(tickle_poke(&tk, 7500) == TICKLE_NO, "after which a poke is a poke again");
    /* AND A TICKLE LOOKS LIKE A TICKLE (owner: "if I touch him he still acts like I'm poking
       him versus tickling"). The four were ACT_GIGGLE, one of the poke pools' own reactions,
       with the poke's flinch and colour change: indistinguishable from a poke. Now each is its
       own squirm with the tickle marks and its own sound, rising tickle by tickle. */
    CHECK(cue_for_action(ACT_TICKLED) == CUE_TICKLED && CUE_TICKLED != CUE_GIGGLE,
          "a tickle has its own held-in laugh, not the poke giggle");
    {
        figure_pose_t fig;
        rig_figure(ACT_TICKLED, 0.4f, 1.0f, 0, 0.0f, &fig);
        CHECK(fig.extra == EXTRA_TICKLE, "and the tickle marks, as the fit has");
        tickle_t tm;
        tickle_reset(&tm);
        tickle_arm(&tm, 0);
        float last = 0.0f;
        for (int i = 1; i < TICKLE_POKES; i++) {
            tickle_poke(&tm, (uint32_t)i * 100);
            CHECK(tickle_mag(&tm) > last && tickle_mag(&tm) <= 1.0f,
                  "each tickle harder than the last");
            last = tickle_mag(&tm);
        }
    }
    /* WAITING TO BE TICKLED, the game is visibly on: the brace held, never easing out of it. */
    for (uint32_t ms = 0; ms < 5000; ms += 37) {
        const float wp = tickle_wait_p(ms);
        rig_pose_t a, b;
        rig_for(ACT_BRACE, wp, 1.0f, 0, &a);
        rig_for(ACT_BRACE, 0.5f, 1.0f, 0, &b);
        CHECK(wp > 0.2f && wp < 0.78f && fabsf(a.leg_l - b.leg_l) < 0.01f,
              "the waiting pose holds the hunch the whole time");
    }

    /* BUT NOT DURING THE FIT IT SET OFF: a child tickling keeps poking, and the sixth poke
       picking from the zone's pool cut the 4.8 s fit off after its first laugh (review). */
    CHECK(rig_holds_pokes(ACT_TICKLE), "a poke mid-fit only flinches");
    for (int a = ACT_NONE; a < ACT_COUNT; a++) {
        if (a != ACT_TICKLE && a != ACT_MEGAFART) {
            CHECK(!rig_holds_pokes((action_t)a), "everything else gives way");
        }
    }
    /* The warning holds for TICKLE_WAIT_MS, renewed by each tickle, then passes. */
    tickle_arm(&tk, 10000);
    CHECK(tickle_poke(&tk, 10000 + TICKLE_WAIT_MS - 100) == TICKLE_SMALL, "late, but in time");
    CHECK(tickle_poke(&tk, 10000 + 2 * TICKLE_WAIT_MS - 200) == TICKLE_SMALL,
          "each tickle renews the wait");
    CHECK(!tickle_armed(&tk, 10000 + 3 * TICKLE_WAIT_MS),
          "and with nobody tickling, the moment passes");
    CHECK(tickle_poke(&tk, 10000 + 3 * TICKLE_WAIT_MS) == TICKLE_NO, "and pokes are pokes");
    tickle_arm(&tk, 50000);
    tickle_poke(&tk, 50100);
    tickle_poke(&tk, 50200);
    tickle_arm(&tk, 50300);
    for (int i = 1; i < TICKLE_POKES; i++) {
        CHECK(tickle_poke(&tk, 50300 + (uint32_t)i * 100) == TICKLE_SMALL,
              "warned again, the count starts again");
    }

    /* THREE LAUGHS: the first as he hears it, two more as it goes, walked at the panel's 25 fps
       and at a ragged 7 fps, so a dropped frame cannot drop a laugh. Nothing else re-cues. */
    for (int step = 40; step <= 140; step += 100) {
        const int dur = rig_spec(ACT_TICKLE)->dur_ms;
        int again = 0;
        float p0 = 0.0f;
        for (int t = 0; t < dur; t += step) {
            const float p = (float)t / (float)dur;
            again += rig_recue(ACT_TICKLE, p0, p);
            p0 = p;
        }
        CHECK(again == 2, "he laughs twice more after the first");
    }
    for (int a = ACT_NONE; a < ACT_COUNT; a++) {
        if (a == ACT_TICKLE || a == ACT_EAT || a == ACT_POOP || a == ACT_BIRTHDAY) continue;
        CHECK(!rig_recue((action_t)a, 0.0f, 1.0f), "every other action sounds once");
    }

    /* A LAUGH IS SEPARATE SYLLABLES: count the gaps in its 10 ms envelope. GIGGLE's blips run
       together; this must not. */
    static int16_t buf[CUE_MAX_SAMPLES];
    const int n = cue_render(CUE_TICKLE, buf, CUE_RATE, 100, 0);
    const int win = CUE_RATE / 100;
    int peak = 0, sylls = 0;
    bool loud = false;
    for (int i = 0; i < n; i++) peak = abs(buf[i]) > peak ? abs(buf[i]) : peak;
    for (int w0 = 0; w0 + win <= n; w0 += win) {
        int m = 0;
        for (int i = w0; i < w0 + win; i++) m = abs(buf[i]) > m ? abs(buf[i]) : m;
        if (!loud && m > peak / 2) {
            loud = true;
            sylls++;
        } else if (loud && m < peak / 8) {
            loud = false;
        }
    }
    CHECK(sylls >= 6 && sylls <= 8, "a run of separate 'ha's, not one tone");

    /* And while he laughs, the tickle marks beside him, gone again at the end. */
    const uint16_t mark = rgb565(0xFF, 0xF0, 0xA0);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        int seen = 0;
        for (float p = 0.1f; p < 0.7f; p += 0.05f) {
            rig_for(ACT_TICKLE, p, 1.0f, 0, &st.rig);
            rig_figure(ACT_TICKLE, p, 1.0f, 0, 0.0f, &st.fig);
            face_draw(fb, 0, &st);
            if (count_colour(mark) > 100) seen++;
        }
        CHECK(seen >= 6, "tickle marks flicker beside him while it lasts");
        rig_for(ACT_TICKLE, 0.9f, 1.0f, 0, &st.rig);
        rig_figure(ACT_TICKLE, 0.9f, 1.0f, 0, 0.0f, &st.fig);
        face_draw(fb, 0, &st);
        CHECK(count_colour(mark) == 0, "and gone as he gets his breath back");
    }
}

/* ONE FART IN TEN IS THE LONG ONE (owner: "about a 1 in 10 chance that when he farts on
   command, that the fart lasts a good 7 seconds, and make sure the fart sounds funny"). */
static void test_one_fart_in_ten_goes_on_for_seven_seconds(void)
{
    int mega = 0;
    for (uint32_t r = 0; r < 10000; r++) {
        const action_t a = rig_fart_pick(r * 2654435761u);
        CHECK(a == ACT_FART || a == ACT_MEGAFART, "a fart is still a fart");
        mega += a == ACT_MEGAFART;
    }
    CHECK(mega > 800 && mega < 1200, "about one in ten");
    CHECK(rig_spec(ACT_MEGAFART)->dur_ms >= 7000, "a good seven seconds");
    CHECK(cue_for_action(ACT_MEGAFART) == CUE_MEGAFART && CUE_MEGAFART != CUE_FART,
          "with its own noise");

    /* A cue tops out under a second, so seven seconds is the speaker kept busy: re-cued
       whenever it is free, right up to the release, and nothing else is. */
    CHECK(rig_recue_continuous(ACT_MEGAFART, 0.0f) && rig_recue_continuous(ACT_MEGAFART, 0.9f),
          "kept going all the way through");
    CHECK(!rig_recue_continuous(ACT_MEGAFART, 0.97f), "and lets the last one ring out");
    for (int a = ACT_NONE; a < ACT_COUNT; a++) {
        if (a == ACT_MEGAFART) continue;
        CHECK(!rig_recue_continuous((action_t)a, 0.5f), "nothing else goes on and on");
    }
    CHECK(rig_holds_pokes(ACT_MEGAFART), "and a poke cannot cut him off mid-fart");

    /* FUNNY is variety: each piece in a run is a different character, not one tone looped. */
    static int16_t a[CUE_MAX_SAMPLES], b[CUE_MAX_SAMPLES];
    int distinct = 0;
    for (unsigned v = 0; v < 8; v++) {
        const int na = cue_render(CUE_MEGAFART, a, CUE_RATE, 100, v);
        const int nb = cue_render(CUE_MEGAFART, b, CUE_RATE, 100, v + 1);
        CHECK(na > CUE_RATE / 4, "each piece is a proper length");
        distinct += na != nb || memcmp(a, b, (size_t)na * sizeof a[0]) != 0;
    }
    CHECK(distinct == 8, "and the next piece always sounds different");

    /* And the clouds pile up behind him while it lasts, on both forms. */
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        rig_for(ACT_MEGAFART, 0.5f, 1.0f, 0, &st.rig);
        rig_figure(ACT_MEGAFART, 0.5f, 1.0f, 0, 0.0f, &st.fig);
        CHECK(st.fig.extra == EXTRA_GAS, "gas is the extra");
        face_draw(fb, 0, &st);
        const long with = count_colour(rgb565(0x8C, 0x9A, 0x8C));
        st.fig.extra = EXTRA_NONE;
        face_draw(fb, 0, &st);
        CHECK(with > count_colour(rgb565(0x8C, 0x9A, 0x8C)) + 2000, "a cloud of it");
    }
}

/* EIGHT POOPS (owner: "make eight variations of poops also. Maybe we can vary graphic, that
   poops expression, and the amount of stink, and maybe it has flies or not"). */
static void test_eight_poops_each_its_own(void)
{
    /* Every kind tells apart from every other by at least two of shape, face, stink, flies. */
    int shapes = 0, faces = 0, stinks = 0, flies = 0, with_flies = 0;
    for (int a = 0; a < POOP_KINDS; a++) {
        const poop_look_t *x = poop_look(a);
        shapes |= 1 << x->shape;
        faces |= 1 << x->face;
        stinks |= 1 << x->stink;
        flies |= 1 << x->flies;
        with_flies += x->flies > 0;
        for (int b = a + 1; b < POOP_KINDS; b++) {
            const poop_look_t *y = poop_look(b);
            const int differ = (x->shape != y->shape) + (x->face != y->face) +
                               (x->stink != y->stink) + (x->flies != y->flies);
            CHECK(differ >= 2, "no two poops are near-twins");
        }
    }
    CHECK(shapes == (1 << POOP_SHAPE_COUNT) - 1, "every shape is used");
    CHECK(faces == (1 << POOP_FACE_COUNT) - 1, "and every face, one each");
    CHECK(stinks == 0xF && flies == 0xF, "stink 0..3 and flies 0..3 all appear");
    CHECK(with_flies > 0 && with_flies < POOP_KINDS, "some have flies, some do not");

    /* The pick: never the one before, and all eight come round. */
    poop_t pp;
    poop_reset(&pp);
    int seen = 0;
    for (uint32_t i = 0; i < 400; i++) {
        const int prev = pp.kind;
        poop_drop(&pp, i, 0.0f, POOP_HALF, i * 2654435761u);
        CHECK(pp.kind != prev && pp.kind >= 0 && pp.kind < POOP_KINDS, "never the same twice");
        seen |= 1 << pp.kind;
    }
    CHECK(seen == (1 << POOP_KINDS) - 1, "and every one turns up");
    /* Including first after boot: a fresh one has no "last" to avoid (review). */
    int first = 0;
    for (uint32_t r = 0; r < POOP_KINDS; r++) {
        poop_reset(&pp);
        poop_drop(&pp, 0, 0.0f, POOP_HALF, r);
        first |= 1 << pp.kind;
    }
    CHECK(first == (1 << POOP_KINDS) - 1, "any of the eight can be the first");

    /* On the glass: eight different pictures; the stink as much as the kind says; flies
       only on the ones that have them. Drawn at a moment every stink line is on screen. */
    const uint16_t stink = rgb565(0x9C, 0xC8, 0x6A), fly = rgb565(0x6A, 0x70, 0x7C);
    static uint32_t sums[POOP_KINDS];
    long stink_px[POOP_KINDS];
    for (int k = 0; k < POOP_KINDS; k++) {
        face_state_t st;
        face_rest(&st);
        st.form = FORM_OSTRICH;
        st.poop_size = 0.0f;
        face_draw(fb, 0, &st);
        const long bare_stink = count_colour(stink), bare_fly = count_colour(fly);
        st.poop_kind = k;
        st.poop_size = 1.0f;
        st.poop_x = -110.0f;
        long most = 0, flies_px = 0;
        for (float t = 1.0f; t < 3.0f; t += 0.1f) {
            st.poop_t = t;
            face_draw(fb, 0, &st);
            const long n = count_colour(stink) - bare_stink;
            most = n > most ? n : most;
            const long f = count_colour(fly) - bare_fly;
            flies_px = f > flies_px ? f : flies_px;
        }
        stink_px[k] = most;
        CHECK((poop_look(k)->flies > 0) == (flies_px > 20), "flies buzz only where they belong");
        CHECK((poop_look(k)->stink > 0) == (most > 20), "an odourless one gives off nothing");
        st.poop_t = 1.0f;
        face_draw(fb, 0, &st);
        uint32_t h = 2166136261u;
        for (long i = 0; i < (long)FACE_W * FACE_H; i++) h = (h ^ fb[i]) * 16777619u;
        sums[k] = h;
        for (int j = 0; j < k; j++) CHECK(sums[j] != h, "each looks like itself");
    }
    for (int a = 0; a < POOP_KINDS; a++) {
        for (int b = 0; b < POOP_KINDS; b++) {
            if (poop_look(a)->stink > poop_look(b)->stink) {
                CHECK(stink_px[a] > stink_px[b], "a ranker one smells visibly worse");
            }
        }
    }
}

/* TICKLED OUT (owner: "on tickle mode, if tickled 5 times, he should fart and go dazed"). */
static void test_tickled_out_he_farts_and_sits_dazed(void)
{
    rig_run_t run;
    rig_run_start(&run, rig_run_tickled_out(), 1000);
    CHECK(run.at[0] == ACT_TICKLE, "it starts with the laughing fit the fifth tickle sets off");
    CHECK(rig_run_next(&run, ACT_TICKLE, 1000, 5800) == ACT_FART, "he laughs till he farts");
    CHECK(rig_run_next(&run, ACT_FART, 5800, 7300) == ACT_DIZZY, "and the fart leaves him dazed");
    CHECK(rig_run_next(&run, ACT_DIZZY, 7300, 13700) == ACT_NONE && run.at == NULL,
          "and then it is over");
    CHECK(rig_run_next(&run, ACT_FART, 20000, 21500) == ACT_NONE,
          "a fart with no run behind it is just a fart");

    /* Something else taking over ends the run: what ends is not the run's, so nothing follows,
       and a later fart of his own does not pick it up again. */
    rig_run_start(&run, rig_run_tickled_out(), 1000);
    CHECK(rig_run_next(&run, ACT_NOD, 2000, 3000) == ACT_NONE && run.at == NULL,
          "a nod cut in: no fart");
    CHECK(rig_run_next(&run, ACT_FART, 3000, 4500) == ACT_NONE, "nor dazed after a later one");

    /* AND THE SAME ACTION TAKING OVER IS STILL A TAKEOVER (review): a voice "fart" over the
       run's own fart is a different fart, started later, and must not knock him dizzy. */
    rig_run_start(&run, rig_run_tickled_out(), 1000);
    CHECK(rig_run_next(&run, ACT_TICKLE, 1000, 5800) == ACT_FART, "the run's fart");
    CHECK(rig_run_next(&run, ACT_FART, 6200, 7700) == ACT_NONE && run.at == NULL,
          "a voice fart over it ends the run, no daze");

    /* Each step sounds as it starts, and each has its own sound. */
    for (const action_t *a = rig_run_tickled_out(); *a != ACT_NONE; a++) {
        CHECK(rig_cue_on_start(*a) && cue_for_action(*a) != CUE_COUNT, "every step is heard");
    }
}

/* THE VOICES' RECURRENCES ARE THE SERIES THEY REPLACED (0.4.15): every partial summed directly,
   with its own trig calls, against `cue_pulse` and `cue_triangle` over a sweep of phase, duty and
   pitch, the low notes with all 24 partials included. Float error compounding over the partials
   would be a drift in timbre no other cue test would notice. */
static float ref_gain(float hz)
{
    if (hz >= 7600.0f) return 0.0f;
    if (hz <= 5800.0f) return 1.0f;
    return 0.5f * (1.0f + cosf((float)M_PI * (hz - 5800.0f) / 1800.0f));
}

static void test_cue_voices_match_their_fourier_series(void)
{
    const float f0s[] = {92.0f, 196.0f, 392.0f, 659.25f, 1244.51f, 3000.0f, 7000.0f};
    const float duties[] = {0.125f, 0.25f, 0.4f, 0.5f};
    float worst = 0.0f;
    for (unsigned fi = 0; fi < sizeof(f0s) / sizeof(f0s[0]); fi++) {
        const float f0 = f0s[fi];
        for (int k = 0; k < 400; k++) {
            const float ph = (float)k * 6.2831853f / 400.0f;
            for (unsigned di = 0; di < sizeof(duties) / sizeof(duties[0]); di++) {
                const float d = duties[di];
                float want = 0.0f;
                for (int n = 1; n <= 24; n++) {
                    const float g = ref_gain((float)n * f0);
                    if (g == 0.0f) break;
                    want += g * (4.0f / ((float)n * (float)M_PI)) * sinf((float)n * (float)M_PI * d) *
                            cosf((float)n * ph);
                }
                worst = fmaxf(worst, fabsf(cue_pulse(ph, d, f0) - want));
            }
            float want = 0.0f;
            for (int n = 1; n <= 24; n += 2) {
                const float g = ref_gain((float)n * f0);
                if (g == 0.0f) break;
                const float sign = (((n - 1) / 2) & 1) ? -1.0f : 1.0f;
                want += g * sign * (8.0f / ((float)M_PI * (float)M_PI)) / (float)(n * n) *
                        sinf((float)n * ph);
            }
            worst = fmaxf(worst, fabsf(cue_triangle(ph, f0) - want));
        }
    }
    /* 1e-4 of a voice that peaks near 1.2 is a sample's least bit at full scale, and less. */
    CHECK(worst < 1e-4f, "the recurrences are the direct sums, to float precision");
}

/* HAPPY BIRTHDAY (owner: "plays the first phrase of happy birthday beeps, and robot puts on a
   birthday hat and confetti drops"). */
static void test_happy_birthday_sings_with_a_hat_and_confetti(void)
{
    const vocab_t *v = vocab_all();
    bool heard = false;
    for (int i = 0; i < vocab_count(); i++) {
        if (strcmp(v[i].phrase, "happy birthday") == 0) {
            heard = v[i].kind == VOCAB_ACTION && v[i].arg == ACT_BIRTHDAY;
        }
    }
    CHECK(heard, "\"happy birthday\" starts it");

    /* THE SONG, in three pieces at the start and the two re-cue points, in order, walked at
       the panel's 25 fps and a ragged 7, so a dropped frame cannot drop a phrase. */
    const int dur = rig_spec(ACT_BIRTHDAY)->dur_ms;
    CHECK(dur >= 6000, "long enough for the confetti to fall");
    CHECK(rig_cue_on_start(ACT_BIRTHDAY) && cue_for_action_at(ACT_BIRTHDAY, 0.0f) == CUE_BDAY_1,
          "the first phrase as he hears it");
    for (int step = 40; step <= 140; step += 100) {
        cue_t heard_c[3];
        int n = 0;
        float p0 = 0.0f;
        for (int t = 0; t < dur; t += step) {
            const float p = (float)t / (float)dur;
            if (rig_recue(ACT_BIRTHDAY, p0, p) && n < 3) heard_c[n++] = cue_for_action_at(ACT_BIRTHDAY, p);
            p0 = p;
        }
        CHECK(n == 2 && heard_c[0] == CUE_BDAY_2 && heard_c[1] == CUE_BDAY_3,
              "then the second phrase and the third, once each, in order");
    }
    /* Each phrase is over before the next is due, at its longest variant, so the speaker is
       always free for it; and each is under the 0.8 s a cue can be. */
    /* THE WHOLE LINE, "HAPPY BIRTHDAY TO YOU" (owner, 0.4.15): a phrase due while the last is
       still sounding cuts it rather than being dropped, which is what lost "day to" when a slow
       render ran the first one late. Never over a reply or a message, and only for the song. */
    CHECK(cue_may_recue(CUE_BDAY_2, true, true), "the next phrase cuts the last over his own noise");
    CHECK(cue_may_recue(CUE_BDAY_3, false, true), "and plays into a quiet speaker");
    CHECK(!cue_may_recue(CUE_BDAY_2, true, false), "but never over a reply or a message");
    CHECK(!cue_may_recue(CUE_TICKLE, true, true), "a laugh still waits for a free speaker");
    CHECK(cue_may_recue(CUE_TICKLE, false, true), "and goes once it is free");
    static int16_t buf[CUE_MAX_SAMPLES];
    const float at[3] = {0.0f, RIG_BDAY_AT_2, RIG_BDAY_AT_3};
    for (int k = 0; k < 3; k++) {
        CHECK(cue_is_tune((cue_t)(CUE_BDAY_1 + k)), "the song's pieces share a key");
        for (unsigned var = 0; var < 32; var++) {
            const int n = cue_render((cue_t)(CUE_BDAY_1 + k), buf, CUE_RATE, 100, var);
            CHECK(n > 0, "every phrase renders");
            if (k < 2) {
                /* The next is cued just before this one ends, into its last note's breath: what
                   that cuts is already silence, and the gap at the join is a note's own. */
                const int due = (int)lrintf((at[k + 1] - at[k]) * (float)dur / 1000.0f * CUE_RATE);
                bool quiet = true;
                for (int i = due; i < n; i++) quiet = quiet && buf[i] == 0;
                CHECK(quiet, "the next phrase cuts only the silence ending this one");
                CHECK(due <= n && n - due < CUE_RATE / 25, "and is due within a frame of its end");
            }
            CHECK(n == (int)lrintf(2.0f * RIG_BDAY_BEAT_MS * CUE_RATE / 1000.0f),
                  "two beats, every time: a tune is never stretched");
        }
    }
    /* THE NOTES: G G A | G C | B, counted as separate beeps. "Hap-py" is two notes on one
       pitch, so it is the gaps between them that make them two. */
    const int want[3] = {3, 2, 1};
    for (int k = 0; k < 3; k++) {
        const int n = cue_render((cue_t)(CUE_BDAY_1 + k), buf, CUE_RATE, 100, 0);
        const int win = CUE_RATE / 200;
        int peak = 0, notes = 0;
        bool loud = false;
        for (int i = 0; i < n; i++) peak = abs(buf[i]) > peak ? abs(buf[i]) : peak;
        for (int w0 = 0; w0 + win <= n; w0 += win) {
            int m = 0;
            for (int i = w0; i < w0 + win; i++) m = abs(buf[i]) > m ? abs(buf[i]) : m;
            if (!loud && m > peak / 2) {
                loud = true;
                notes++;
            } else if (loud && m < peak / 10) {
                loud = false;
            }
        }
        CHECK(notes == want[k], "each phrase is its notes, one beep each");
    }

    /* THE HAT ON BOTH FORMS, dropping onto the head and staying; CONFETTI over the frame,
       spreading down it as it falls, and gone by the end. */
    const uint16_t pink = rgb565(0xFF, 0x5F, 0xA2);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        rig_for(ACT_BIRTHDAY, 0.5f, 1.0f, 0, &st.rig);
        rig_figure(ACT_BIRTHDAY, 0.5f, 1.0f, 0, 0.0f, &st.fig);
        CHECK(st.fig.extra == EXTRA_PARTY, "the party is the extra");
        face_draw(fb, 0, &st);
        CHECK(count_colour(pink) > 400, "a pink party hat on his head");
        int lowest = -1;
        for (int y = 0; y < FACE_H; y++) {
            for (int x = 0; x < FACE_W; x++) {
                if (fb[y * FACE_W + x] == rgb565(0x4D, 0xD2, 0xFF)) lowest = y;
            }
        }
        CHECK(lowest > FACE_H / 2, "confetti halfway through has reached the bottom half");
        rig_for(ACT_BIRTHDAY, 0.999f, 1.0f, 0, &st.rig);
        rig_figure(ACT_BIRTHDAY, 0.999f, 1.0f, 0, 0.0f, &st.fig);
        face_draw(fb, 0, &st);
        CHECK(count_colour(rgb565(0x7C, 0xF0, 0x8B)) == 0, "and all of it has landed by the end");
    }
    /* Arms up for "you". */
    rig_pose_t a, b;
    rig_for(ACT_BIRTHDAY, 0.05f, 1.0f, 0, &a);
    rig_for(ACT_BIRTHDAY, 0.5f, 1.0f, 0, &b);
    CHECK(b.arm_l > 100.0f && b.arm_r < -100.0f && a.arm_l < 60.0f, "arms flung up for \"you\"");
}

/* LET'S PLAY A GAME (owner: "uses the accelerometer to tilt the robot left and right, forwards
   and backwards, and scrolls objects from random directions ... 1/4 to 1/5 normal size, starts
   center screen (he walks there while getting smaller) ... start of slow and go faster, giving
   a score for each one dodged"). */
static void test_the_dodging_game(void)
{
    const vocab_t *v = vocab_all();
    bool asked = false;
    for (int i = 0; i < vocab_count(); i++) {
        if (strcmp(v[i].phrase, "lets play a game") == 0) asked = v[i].kind == VOCAB_GAME;
    }
    CHECK(asked, "\"lets play a game\" starts it");

    const float hw = 184.0f, hh = 224.0f;
    game_t g;
    game_reset(&g);
    CHECK(!game_on(&g), "off until asked");
    game_start(&g, 1000, 7, 40.0f, 20.0f);
    float x, y, s;
    game_figure(&g, 1000, &x, &y, &s);
    CHECK(s == 1.0f && x == 40.0f, "he starts where he stood, full size");
    game_figure(&g, 1000 + GAME_WALK_MS / 2, &x, &y, &s);
    CHECK(s < 0.9f && s > GAME_SCALE && x < 40.0f && x > 0.0f, "walking in, shrinking");
    uint32_t t = 1000;
    unsigned ev = 0;
    for (; t < 1000 + GAME_WALK_MS + 40; t += 40) ev |= game_step(&g, t, 40, 0, 0, hw, hh);
    game_figure(&g, t, &x, &y, &s);
    CHECK(g.phase == GAME_PLAY && s == GAME_SCALE && fabsf(x) < 1.0f, "a fifth his size, in the middle");
    CHECK(GAME_SCALE >= 0.2f && GAME_SCALE <= 0.25f, "between a quarter and a fifth");

    /* PLAYING, WHAT IS SAID IS NOT FOR THE PET (owner, 0.4.15: "if it recognizes a word, it
       exits out of the game. That shouldn't happen"): deaf from the walk in to the round over,
       hearing again on the way out and once it is done. */
    {
        game_t q;
        game_reset(&q);
        CHECK(!game_deaf(&q), "no game: every phrase is heard");
        game_start(&q, 0, 3, 0.0f, 20.0f);
        CHECK(game_deaf(&q), "walking in: deaf");
        uint32_t u;
        for (u = 0; u <= GAME_WALK_MS + 40; u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
        CHECK(q.phase == GAME_PLAY && game_deaf(&q), "playing: deaf");
        q.phase = GAME_OVER;
        CHECK(game_deaf(&q), "the round over, waiting for a tap: deaf");
        game_stop(&q, u);
        CHECK(!game_deaf(&q), "walking out: heard again");
    }

    /* "Ready... go!": nothing comes during the ready, then they do. */
    const uint32_t go = g.since;
    for (; t < go + GAME_READY_MS - 40; t += 40) {
        ev = game_step(&g, t, 40, 0, 0, hw, hh);
        CHECK(!(ev & GAME_EV_GO), "not yet");
    }
    bool live = false;
    for (int i = 0; i < GAME_MAX_OBJ; i++) live |= g.obj[i].live;
    CHECK(!live, "nothing comes during the ready");
    ev = 0;
    for (int k = 0; k < 4; k++, t += 40) ev |= game_step(&g, t, 40, 0, 0, hw, hh);
    CHECK(ev & GAME_EV_GO, "then go");

    /* TILT RUNS HIM, both ways on both axes, and he skids to a stop; the field's edge holds. */
    game_reset(&g);
    game_start(&g, 0, 3, 0.0f, 20.0f);
    for (t = 0; t <= GAME_WALK_MS; t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
    const float x0 = g.x, y0 = g.y;
    for (int k = 0; k < 10; k++, t += 40) game_step(&g, t, 40, 1.0f, 0, hw, hh);
    CHECK(g.x > x0 + 20.0f, "tilt right: he runs right");
    /* OWNER, on the panel (0.4.19): "forward and back are backwards" in 0.4.18. */
    for (int k = 0; k < 10; k++, t += 40) game_step(&g, t, 40, 0, 1.0f, hw, hh);
    CHECK(g.y > y0 + 20.0f, "the top tipped away: he runs down the glass");
    for (int k = 0; k < 20; k++, t += 40) game_step(&g, t, 40, 0, -1.0f, hw, hh);
    CHECK(g.y < y0 - 20.0f, "tipped toward you: he runs up");
    const float xs = g.x;
    for (int k = 0; k < 25; k++, t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
    CHECK(g.x > xs && g.x - xs < 60.0f && fabsf(g.vx) < 15.0f, "level again, he skids to a stop");
    for (int k = 0; k < 200; k++, t += 40) game_step(&g, t, 40, -1.0f, -1.0f, hw, hh);
    CHECK(g.x > -hw && g.y > -hh, "the edge of the field holds him");

    /* SLOW, THEN FASTER: what comes later comes quicker and closer together. Measured over
       many rounds, so a lucky draw cannot pass it. */
    float early = 0.0f, late = 0.0f;
    int ne = 0, nl = 0;
    for (uint32_t seed = 1; seed < 40; seed++) {
        game_reset(&g);
        game_start(&g, 0, seed, 0.0f, 20.0f);
        for (t = 0; t <= GAME_WALK_MS; t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
        const uint32_t r0 = g.since;
        /* Each arrival is measured as it appears and taken away before it can reach him, so
           the round runs its full length. */
        for (t = r0; t < r0 + 45000 && g.phase == GAME_PLAY; t += 40) {
            game_step(&g, t, 40, 0, 0, hw, hh);
            for (int i = 0; i < GAME_MAX_OBJ; i++) {
                if (!g.obj[i].live) continue;
                const float sp = hypotf(g.obj[i].vx, g.obj[i].vy);
                if (t - r0 < 12000) {
                    early += sp;
                    ne++;
                } else if (t - r0 > 30000) {
                    late += sp;
                    nl++;
                }
                g.obj[i].live = false;
            }
        }
    }
    CHECK(ne > 30 && nl > 30, "enough of them to compare");
    CHECK(late / (float)nl > 1.6f * (early / (float)ne), "and the late ones are much faster");

    /* AND THEY START SLOW: a third of 0.4.14's first speed (owner, 0.4.16). */
    {
        CHECK(fabsf(GAME_START_SPEED * 3.0f - 70.0f) < 0.01f, "a third of what it was");
        float lo = 1e9f, hi = 0.0f;
        for (uint32_t seed = 1; seed < 40; seed++) {
            game_t q;
            game_reset(&q);
            game_start(&q, 0, seed, 0.0f, 20.0f);
            uint32_t u;
            for (u = 0; u <= GAME_WALK_MS; u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
            const uint32_t r0 = q.since;
            for (u = r0; u < r0 + GAME_READY_MS + 2000 && q.phase == GAME_PLAY; u += 40) {
                game_step(&q, u, 40, 0, 0, hw, hh);
                for (int i = 0; i < GAME_MAX_OBJ; i++) {
                    if (!q.obj[i].live) continue;
                    const float sp = hypotf(q.obj[i].vx, q.obj[i].vy);
                    lo = fminf(lo, sp);
                    hi = fmaxf(hi, sp);
                    q.obj[i].live = false;
                }
            }
        }
        CHECK(hi > 0.0f && lo >= GAME_START_SPEED * 0.84f &&
                  hi <= (GAME_START_SPEED + 2.0f * 5.5f) * 1.16f,
              "the first ones come at a third of the old speed");
    }

    /* AND A THIRD AS OFTEN (owner, 0.4.17): slower and as frequent was three times the crowd.
       In flight is arrivals times crossing time, so each gap is 0.4.15's stretched by how much
       slower they are at that moment: the first comes 2.4 s in, where the speeds are 36.5 against
       83.2 px/s, so the gap after it is 2.3 times 0.4.15's 1.43 s, about 3.3 s. */
    {
        float gaps = 0.0f;
        int n = 0;
        for (uint32_t seed = 1; seed < 60; seed++) {
            game_t q;
            game_reset(&q);
            game_start(&q, 0, seed, 0.0f, 20.0f);
            uint32_t u, first = 0;
            for (u = 0; u <= GAME_WALK_MS; u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
            const uint32_t r0 = q.since;
            for (u = r0; u < r0 + 20000 && q.phase == GAME_PLAY; u += 40) {
                game_step(&q, u, 40, 0, 0, hw, hh);
                bool came = false;
                for (int i = 0; i < GAME_MAX_OBJ; i++) {
                    came = came || q.obj[i].live;
                    q.obj[i].live = false; /* counted, and gone before it can reach him */
                }
                if (!came) continue;
                if (first == 0) {
                    first = u;
                } else {
                    gaps += (float)(u - first) / 1000.0f;
                    n++;
                    break;
                }
            }
        }
        const float mean = n > 0 ? gaps / (float)n : 0.0f;
        CHECK(n > 50 && mean > 2.8f && mean < 3.8f, "the gap stretched by how much slower they are");
    }

    /* FROM ALL FOUR SIDES, AND ALL TWELVE KINDS, SPINNING. */
    int sides = 0, kinds = 0;
    bool spun = false;
    /* A round's first seconds bring only one or two now (0.4.17), so more rounds to see all. */
    for (uint32_t seed = 1; seed < 120; seed++) {
        game_reset(&g);
        game_start(&g, 0, seed, 0.0f, 20.0f);
        for (t = 0; t <= GAME_WALK_MS + GAME_READY_MS + 3000; t += 40) {
            game_step(&g, t, 40, 0, 0, hw, hh);
            for (int i = 0; i < GAME_MAX_OBJ; i++) {
                const game_obj_t *o = &g.obj[i];
                if (!o->live) continue;
                kinds |= 1 << o->kind;
                spun |= fabsf(o->va) > 0.3f;
                if (o->x < -hw) sides |= 1;
                if (o->x > hw) sides |= 2;
                if (o->y < -hh) sides |= 4;
                if (o->y > hh) sides |= 8;
            }
            if (g.phase == GAME_OVER) break;
        }
    }
    CHECK(sides == 15, "they come from every side");
    CHECK(kinds == (1 << GAME_KINDS) - 1 && GAME_KINDS >= 10, "ten or more kinds, every one used");
    CHECK(spun, "turning as they fly");

    /* A POINT FOR EVERY ONE THAT GOES BY, AND A HIT ENDS THE ROUND. */
    game_reset(&g);
    game_start(&g, 0, 11, 0.0f, 20.0f);
    for (t = 0; t <= GAME_WALK_MS + GAME_READY_MS; t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
    memset(g.obj, 0, sizeof(g.obj));
    g.spawn_in = 100.0f; /* nothing new: just these two */
    g.obj[0] = (game_obj_t){-hw + 5.0f, -hh + 80.0f, -400.0f, 0, 0, 0, 1.0f, 0, true, true};
    unsigned e2 = 0;
    for (int k = 0; k < 10; k++, t += 40) e2 |= game_step(&g, t, 40, 0, 0, hw, hh);
    CHECK((e2 & GAME_EV_DODGE) && g.score == 1 && g.phase == GAME_PLAY, "one went by: a point");
    g.obj[1] = (game_obj_t){g.x + 60.0f, g.y - 8.0f, -300.0f, 0, 0, 0, 1.0f, 3, true, true};
    e2 = 0;
    for (int k = 0; k < 10 && g.phase == GAME_PLAY; k++, t += 40) e2 |= game_step(&g, t, 40, 0, 0, hw, hh);
    CHECK((e2 & GAME_EV_HIT) && g.phase == GAME_OVER && g.best == 1, "one hit him: game over, the best kept");
    const uint32_t hit = t;
    game_tap(&g, hit + 100);
    CHECK(g.phase == GAME_OVER, "the tap that was still going on is not a replay");
    game_tap(&g, hit + GAME_REPLAY_MS + 10);
    CHECK(g.phase == GAME_PLAY && g.score == 0 && g.best == 1, "a tap plays again, best kept");

    /* NOBODY TAPS TO PLAY AGAIN (owner: "a timeout to exit the game when not clicked"): the
       score stands for a while and then he walks back, even with the panel still held at an
       angle, which a minute's idle never noticed because a held tilt counts as playing. */
    {
        game_t q;
        game_reset(&q);
        game_start(&q, 0, 13, 0.0f, 20.0f);
        uint32_t u;
        for (u = 0; u <= GAME_WALK_MS + GAME_READY_MS; u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
        memset(q.obj, 0, sizeof(q.obj));
        q.obj[0] = (game_obj_t){q.x + 30.0f, q.y - 8.0f, -300.0f, 0, 0, 0, 1.0f, 2, true, true};
        for (int k = 0; k < 10 && q.phase == GAME_PLAY; k++, u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
        CHECK(q.phase == GAME_OVER, "hit");
        const uint32_t over = q.since;
        for (; u < over + GAME_OVER_WAIT_MS - 200; u += 40) game_step(&q, u, 40, 0.6f, 0.4f, hw, hh);
        CHECK(q.phase == GAME_OVER, "the score stands a while for a tap");
        for (; u < over + GAME_OVER_WAIT_MS + 200; u += 40) game_step(&q, u, 40, 0.6f, 0.4f, hw, hh);
        CHECK(q.phase == GAME_WALK_OUT, "and with no tap, held tilted or not, the game ends");
        CHECK(GAME_OVER_WAIT_MS <= 10000u, "not long: a child who walked off is not coming back");
    }

    /* FORWARD AND BACK STEER THE SAME HOWEVER FAR BACK IT IS HELD (review): the steering is
       the change in angle, so the same tip of the wrist gives the same push upright, leaning
       back, or lying flat, and tipping either way from there is even. */
    {
        const float g = 8192.0f;
        float push[3][2];
        const float start_deg[3] = {0.0f, 60.0f, 88.0f};
        for (int k = 0; k < 3; k++) {
            for (int dir = 0; dir < 2; dir++) {
                const float a0 = start_deg[k] * (float)M_PI / 180.0f;
                const float a1 = a0 + (dir ? -10.0f : 10.0f) * (float)M_PI / 180.0f;
                const float p0 = game_pitch((int)lrintf(sinf(a0) * g), (int)lrintf(cosf(a0) * g));
                const float p1 = game_pitch((int)lrintf(sinf(a1) * g), (int)lrintf(cosf(a1) * g));
                push[k][dir] = game_tilt_y(p1, p0);
            }
        }
        for (int k = 0; k < 3; k++) {
            CHECK(push[k][0] > 0.4f && fabsf(push[k][0] + push[k][1]) < 0.02f,
                  "ten degrees either way is the same push, and an even one");
            CHECK(fabsf(push[k][0] - push[0][0]) < 0.02f, "upright, leaning back or flat alike");
        }
    }

    /* ASKED AGAIN MID-WALK (review): he turns round where he is, at the size he is, rather than
       snapping back to his full size at home and shrinking again. */
    {
        game_t q;
        game_reset(&q);
        game_start(&q, 0, 17, 40.0f, 20.0f);
        uint32_t u;
        for (u = 0; u <= GAME_WALK_MS + 400; u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
        game_stop(&q, u);
        for (const uint32_t s0 = u; u < s0 + GAME_WALK_MS / 2; u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
        float bx, by, bs, ax2, ay2, as2;
        game_figure(&q, u, &bx, &by, &bs);
        game_start(&q, u, 19, 40.0f, 20.0f);
        game_figure(&q, u, &ax2, &ay2, &as2);
        CHECK(q.phase == GAME_WALK_IN && fabsf(ax2 - bx) < 0.5f && fabsf(ay2 - by) < 0.5f &&
                  fabsf(as2 - bs) < 0.01f,
              "asked again on the way out: he turns round where he is, at his size");
        for (const uint32_t s1 = u; u < s1 + GAME_WALK_MS + 80; u += 40) game_step(&q, u, 40, 0, 0, hw, hh);
        game_figure(&q, u, &ax2, &ay2, &as2);
        CHECK(q.phase == GAME_PLAY && as2 == GAME_SCALE, "and shrinks the rest of the way in");

        /* And the mirror (review): stopped early in the walk in, he grows back from the size
           he had reached, not from a fifth. */
        game_reset(&q);
        game_start(&q, 0, 23, 40.0f, 20.0f);
        u = GAME_WALK_MS / 5;
        game_figure(&q, u, &bx, &by, &bs);
        game_stop(&q, u);
        game_figure(&q, u, &ax2, &ay2, &as2);
        CHECK(bs > 0.8f && fabsf(as2 - bs) < 0.01f && fabsf(ax2 - bx) < 0.5f,
              "stopped on the way in: he turns round at the size he is");
    }

    /* AND IT ENDS: a minute of nobody playing, or stopped, and he walks back, growing. */
    const uint32_t r1 = g.since;
    for (t = r1; t < r1 + GAME_IDLE_MS + 400 && g.phase == GAME_PLAY; t += 40) {
        g.spawn_in = 100.0f;
        memset(g.obj, 0, sizeof(g.obj));
        game_step(&g, t, 40, 0.05f, 0.0f, hw, hh);
    }
    CHECK(g.phase == GAME_WALK_OUT, "a minute with nobody tilting and the game ends");
    ev = 0;
    for (const uint32_t s0 = t; t < s0 + GAME_WALK_MS + 80; t += 40) ev |= game_step(&g, t, 40, 0, 0, hw, hh);
    game_figure(&g, t, &x, &y, &s);
    CHECK((ev & GAME_EV_DONE) && !game_on(&g) && s == 1.0f, "back to his own size");

    /* ON THE GLASS: small, and the things in flight drawn round him with the score. */
    game_reset(&g);
    game_start(&g, 0, 5, 0.0f, 20.0f);
    for (t = 0; t <= GAME_WALK_MS + GAME_READY_MS + 4000; t += 40) {
        game_step(&g, t, 40, 0.4f, 0, hw, hh);
        memset(g.obj, 0, sizeof(g.obj)); /* nothing reaches him: still playing, no banner */
    }
    CHECK(g.phase == GAME_PLAY, "mid-round");
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        /* Lit pixels below the score line: the figure, and nothing else once the things in
           flight are cleared. */
        face_draw(fb, 0, &st);
        long full = 0;
        for (long i = 70L * FACE_W; i < (long)FACE_W * FACE_H; i++) full += fb[i] != 0;
        st.game = &g;
        st.game_ms = t;
        memset(g.obj, 0, sizeof(g.obj));
        face_draw(fb, 0, &st);
        long small = 0;
        for (long i = 70L * FACE_W; i < (long)FACE_W * FACE_H; i++) small += fb[i] != 0;
        CHECK(small > 0 && small * 12 < full, "the shrunken figure is a small fraction of his own");
    }
    /* Every kind draws something, and they differ. */
    uint32_t sums[GAME_KINDS];
    for (int k = 0; k < GAME_KINDS; k++) {
        face_state_t st;
        face_rest(&st);
        memset(g.obj, 0, sizeof(g.obj));
        g.obj[0] = (game_obj_t){-100.0f, -100.0f, 0, 0, 0.7f, 0, 1.2f, (uint8_t)k, true, true};
        st.game = &g;
        st.game_ms = t;
        face_draw(fb, 0, &st);
        long lit = 0;
        uint32_t h = 2166136261u;
        for (int yy = 224 - 160; yy < 224 - 40; yy++) {
            for (int xx = 184 - 160; xx < 184 - 40; xx++) {
                lit += fb[yy * FACE_W + xx] != 0;
                h = (h ^ fb[yy * FACE_W + xx]) * 16777619u;
            }
        }
        sums[k] = h;
        CHECK(lit > 250, "each thing is drawn, big enough to see");
        for (int j = 0; j < k; j++) CHECK(sums[j] != h, "and each looks like itself");
    }
}

/* JETPACK (0.4.18): the games page's second game. He walks to the left and shrinks, as in Dodge,
 * then hovers there while obstacles scroll in from the right. */
static void test_jetpack_walks_in_and_flies_on_the_tilt(void)
{
    const float hw = 184.0f, hh = 224.0f;
    game_t g;
    game_reset(&g);
    game_start_as(&g, GAME_JET, 1000, 5, 40.0f, 20.0f);
    CHECK(g.kind == GAME_JET && game_on(&g) && game_deaf(&g), "walking in: on, and deaf");
    uint32_t t = 1000;
    for (; t < 1000 + GAME_WALK_MS + 40; t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
    float x, y, s;
    game_figure(&g, t, &x, &y, &s);
    CHECK(g.phase == GAME_PLAY && s == JET_SCALE, "playing, at his small size");
    CHECK(fabsf(x - (JET_HOME_X - hw)) < 1.0f && fabsf(y) < 1.0f, "at his column, mid-field");
    CHECK(game_level(&g, t) == 1 && g.jet.world == 0, "world one");

    /* The world's name stands, then they come. */
    unsigned ev = 0;
    bool early = false;
    for (int k = 0; k < 35; k++, t += 40) {
        ev |= game_step(&g, t, 40, 0, 0, hw, hh);
        for (int i = 0; i < JET_MAX_OBJ; i++) early |= g.jet.obj[i].live && g.jet.t < JET_READY_S;
    }
    CHECK(!early, "nothing comes during the world's banner");
    CHECK(ev & GAME_EV_GO, "then go");

    /* A PUSH, NOT A POSITION: held, he climbs; let go, he hovers (no gravity: the owner tried
       it and asked for it off). */
    const float y0 = g.jet.jy;
    for (int k = 0; k < 10; k++, t += 40) game_step(&g, t, 40, 0, -1.0f, hw, hh);
    CHECK(g.jet.jy < y0 - 20.0f, "tipped toward you, he climbs, as Dodge runs up");
    CHECK(g.jet.burn == 1.0f, "the flame at its tallest");
    for (int k = 0; k < 50; k++, t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
    CHECK(fabsf(g.jet.vy) < 1.0f && g.jet.burn == 0.0f, "let go, he hovers: nothing pulls him down");
}

/* THE FIELD'S EDGES ARE SAFE: held into the floor or the roof he bumps along it. */
static void test_jetpack_edges_are_safe(void)
{
    jet_t j;
    jet_begin(&j, 368.0f, 448.0f);
    j.spawned = JET_GATES; /* nothing comes */
    uint32_t rng = 3;
    int score = 0;
    unsigned ev = 0;
    for (int k = 0; k < 100; k++) ev |= jet_step(&j, &rng, 0.04f, 0, 1.0f, 368.0f, 448.0f, &score);
    CHECK(!(ev & JET_EV_HIT) && j.jy < 448.0f - 20.0f && j.jy > 400.0f, "the floor stops him");
    for (int k = 0; k < 100; k++) ev |= jet_step(&j, &rng, 0.04f, 0, -1.0f, 368.0f, 448.0f, &score);
    CHECK(!(ev & JET_EV_HIT) && j.jy > 40.0f && j.jy < 60.0f, "and the roof");
    for (int k = 0; k < 100; k++) jet_step(&j, &rng, 0.04f, 1.0f, 0, 368.0f, 448.0f, &score);
    CHECK(j.jx <= 368.0f - 30.0f && j.jx > 300.0f,
          "the side tilt drifts him forward, nearly to the right edge: no wall halfway");
}

/* An autopilot that teleports him into the opening of the next thing to come: pipes, towers,
   slides and tunnels all have one, so a world of them can be flown to its end. */
static void jet_autopilot(jet_t *j)
{
    const jet_obj_t *next = NULL;
    for (int i = 0; i < JET_MAX_OBJ; i++) {
        const jet_obj_t *o = &j->obj[i];
        if (o->live && !o->passed && (next == NULL || o->x < next->x)) next = o;
    }
    if (next == NULL) return;
    float x, y;
    if (next->kind == JET_TUNNEL) y = jet_tunnel_y(next, j->jx);
    else if (!jet_star_at(next, j->t, j->fh, &x, &y)) return;
    j->jy = y + JET_HIT_DY;
    j->vy = 0.0f;
}

/* THE OWNER: "make sure obstacles change (these were all basically the same gap)". Pipe after
 * pipe, the gap is somewhere else; a world of eight ends in the next one, at the score it made. */
static void test_jetpack_pipes_jump_and_a_world_leads_to_the_next(void)
{
    jet_t j;
    jet_begin(&j, 368.0f, 448.0f);
    uint32_t rng = 11;
    int score = 0;
    unsigned ev = 0;
    float gaps[JET_GATES];
    int n = 0;
    for (int k = 0; k < 20000 && !(ev & JET_EV_WORLD); k++) {
        jet_autopilot(&j);
        ev |= jet_step(&j, &rng, 0.04f, 0, 0, 368.0f, 448.0f, &score);
        CHECK(!(ev & JET_EV_HIT), "flown through the openings, nothing hits him");
        if (ev & JET_EV_HIT) return;
        for (int i = 0; i < JET_MAX_OBJ; i++) {
            const jet_obj_t *o = &j.obj[i];
            if (o->live && o->x > 368.0f && n < JET_GATES && i == j.last && (n == 0 || gaps[n - 1] != o->y0)) {
                CHECK(o->kind == JET_PIPE, "the Meadow is pipes");
                gaps[n++] = o->y0;
            }
        }
    }
    CHECK(ev & JET_EV_WORLD, "eight gone by: the next world");
    CHECK(n == JET_GATES, "eight pipes");
    for (int i = 1; i < n; i++) {
        CHECK(fabsf(gaps[i] - gaps[i - 1]) >= 70.0f, "each gap well away from the last");
    }
    CHECK(j.world == 1 && j.gates == 0 && j.spawned == 0, "world two, from its start");
    CHECK(score >= JET_GATES && j.score_at_world == score, "a point a gate, kept for a retry");
    CHECK(strcmp(jet_world_name(1), "HILLS") == 0 && strcmp(jet_world_name(12), "MIX") == 0,
          "the worlds have names, and past the tenth they mix");
}

/* EVERY WORLD BRINGS ITS OWN: its first three are its new kind alone, and later ones may be an
 * earlier world's. Bumps are ignored here: only what comes is being counted. */
static void test_jetpack_each_world_brings_its_own_kind(void)
{
    static const uint8_t OWN[JET_WORLDS][2] = {
        {JET_PIPE, JET_PIPE},       {JET_PILLAR, JET_PILLAR}, {JET_ROCK, JET_ROCK},
        {JET_SLIDE, JET_SLIDE},     {JET_TUNNEL, JET_TUNNEL}, {JET_BIRDS, JET_RISERS},
        {JET_CRUSHER, JET_CRUSHER}, {JET_MINES, JET_MINES},   {JET_SPINNER, JET_SPINNER2},
        {JET_LASER, JET_LASER},
    };
    bool kinds_seen[JET_KINDS] = {0};
    int borrowed = 0;
    for (int w = 0; w < JET_WORLDS; w++) {
        for (uint32_t seed = 1; seed <= 12; seed++) {
            jet_t j;
            jet_begin(&j, 368.0f, 448.0f);
            j.world = w;
            uint32_t rng = seed * 7919u;
            int score = 0, seen = 0;
            for (int k = 0; k < 40000 && seen < JET_GATES; k++) {
                jet_step(&j, &rng, 0.04f, 0, 0, 368.0f, 448.0f, &score);
                if (j.spawned > seen) {
                    const uint8_t kind = j.obj[j.last].kind;
                    const bool own = kind == OWN[w][0] || kind == OWN[w][1];
                    if (seen < 3) CHECK(own, "a world's first three are its own kind");
                    bool earlier = false;
                    for (int e = 0; e < w; e++) earlier |= kind == OWN[e][0] || kind == OWN[e][1];
                    CHECK(own || earlier, "and the rest its own or an earlier world's");
                    borrowed += !own;
                    kinds_seen[kind] = true;
                    seen = j.spawned;
                }
                /* Ignore bumps: clear what hits him, so the world goes on. */
                for (int i = 0; i < JET_MAX_OBJ; i++) {
                    if (j.obj[i].live && jet_hit(&j.obj[i], j.t, j.fh, j.jx, j.jy - JET_HIT_DY, JET_HIT_R)) {
                        j.obj[i].live = false;
                    }
                }
            }
            CHECK(seen == JET_GATES, "a world sends eight");
        }
    }
    for (int k = 0; k < JET_KINDS; k++) CHECK(kinds_seen[k], "every kind turns up in its world");
    CHECK(borrowed > 0, "earlier worlds' kinds mix in");
}

/* EACH KIND HAS SOMETHING SOLID AND SOMEWHERE SAFE. */
static void test_jetpack_every_obstacle_can_hit_and_be_passed(void)
{
    const float fh = 448.0f, r = JET_HIT_R;
    jet_obj_t o;
    float x, y, a, px, py;

    memset(&o, 0, sizeof(o));
    o.kind = JET_PIPE, o.x = 100, o.w = 60, o.y0 = 224, o.gap = 190;
    CHECK(jet_hit(&o, 0, fh, 130, 60, r) && !jet_hit(&o, 0, fh, 130, 224, r), "a pipe: its gap");

    memset(&o, 0, sizeof(o));
    o.kind = JET_PILLAR, o.x = 100, o.w = 52, o.y0 = 250, o.from_top = true;
    CHECK(jet_hit(&o, 0, fh, 126, 100, r) && !jet_hit(&o, 0, fh, 126, 380, r), "a tower from the sky: under it");
    o.from_top = false;
    CHECK(jet_hit(&o, 0, fh, 126, 380, r) && !jet_hit(&o, 0, fh, 126, 100, r), "from the ground: over it");
    CHECK(jet_star_at(&o, 0, fh, &x, &y) && y < fh - o.y0 && !jet_hit(&o, 0, fh, x, y, r),
          "its star is in the open half");

    memset(&o, 0, sizeof(o));
    o.kind = JET_ROCK, o.x = 100, o.w = 50, o.y0 = 100, o.fy = 200;
    CHECK(jet_hit(&o, 0, fh, 125, 200, r), "a falling rock");
    CHECK(jet_hit(&o, 0, fh, 125, 430, r), "the spike under it");
    CHECK(!jet_hit(&o, 0, fh, 125, 290, r), "between them, clear");

    memset(&o, 0, sizeof(o));
    o.kind = JET_SLIDE, o.x = 100, o.w = 60, o.y0 = 224, o.amp = 80, o.rate = 1, o.gap = 184;
    const float q = 1.5707963f;
    CHECK(!jet_hit(&o, q, fh, 130, 304, r) && jet_hit(&o, q, fh, 130, 184, r), "a slide's gap moves");
    CHECK(!jet_hit(&o, 3 * q, fh, 130, 144, r) && jet_hit(&o, 3 * q, fh, 130, 304, r), "and back");

    memset(&o, 0, sizeof(o));
    o.kind = JET_TUNNEL, o.x = 0, o.w = 440, o.y0 = 224, o.amp = 72, o.rate = 1, o.gap = 140;
    CHECK(fabsf(jet_tunnel_y(&o, 110) - 296) < 0.5f, "the tunnel winds");
    CHECK(!jet_hit(&o, 0, fh, 110, 296, r) && jet_hit(&o, 0, fh, 110, 224, r), "its walls follow the path");
    CHECK(!jet_hit(&o, 0, fh, 600, 224, r), "past its end, clear");

    memset(&o, 0, sizeof(o));
    o.kind = JET_BIRDS, o.x = 100, o.w = 70, o.y0 = 224;
    jet_bird(&o, 0, 1, &x, &y);
    CHECK(jet_hit(&o, 0, fh, x, y, r) && !jet_hit(&o, 0, fh, x, y + 100, r), "a flock");

    memset(&o, 0, sizeof(o));
    o.kind = JET_RISERS, o.x = 100, o.w = 44, o.rate = 50;
    y = jet_riser_y(&o, 1.0f, 1, fh);
    CHECK(jet_hit(&o, 1.0f, fh, 122, y, r), "a balloon");
    CHECK(fabsf(jet_riser_y(&o, 2.0f, 1, fh) - (y - 50)) < 0.5f || jet_riser_y(&o, 2.0f, 1, fh) > y,
          "floating up");

    memset(&o, 0, sizeof(o));
    o.kind = JET_CRUSHER, o.x = 100, o.w = 66, o.y0 = 224;
    CHECK(jet_crush_open(&o, 0) == 1.0f && !jet_hit(&o, 0, fh, 133, 224, r), "a crusher, open");
    CHECK(jet_crush_open(&o, 2.24f) == 0.0f && jet_hit(&o, 2.24f, fh, 133, 224, r), "and shut");

    memset(&o, 0, sizeof(o));
    o.kind = JET_MINES, o.x = 100, o.w = 110, o.y0 = 100, o.y1 = 320;
    CHECK(jet_mine(&o, 0, fh, 0, 7, &x, &y) == 1 && jet_hit(&o, 0, fh, x, y, r), "a mine");
    CHECK(!jet_hit(&o, 0, fh, 115, 100, r) && !jet_hit(&o, 0, fh, 195, 320, r),
          "each column's window, at its own height");
    CHECK(jet_hit(&o, 0, fh, 195, 100, r), "the first window is mined in the second column");

    memset(&o, 0, sizeof(o));
    o.kind = JET_SPINNER, o.x = 100, o.w = 20, o.y0 = 224, o.len = 100, o.va = 1;
    CHECK(jet_spin(&o, 0, fh, 0, &px, &py, &a) == 1 && jet_hit(&o, 0, fh, px + 60, py, r) &&
              !jet_hit(&o, 0, fh, px + 60, py - 60, r),
          "a spinner, flat");
    CHECK(jet_hit(&o, q, fh, px, py - 60, r) && !jet_hit(&o, q, fh, px + 60, py, r), "and turned upright");
    o.kind = JET_SPINNER2, o.len = 64;
    CHECK(jet_spin(&o, 0, fh, 1, &px, &py, &a) == 2 && jet_hit(&o, 0, fh, px, py, r), "two spinners");

    memset(&o, 0, sizeof(o));
    o.kind = JET_LASER, o.x = 100, o.w = 14, o.span = JET_SPAN_FULL;
    CHECK(jet_laser_state(&o, 0) == JET_LASER_OFF && !jet_hit(&o, 0, fh, 107, 224, r), "a laser, off");
    CHECK(jet_laser_state(&o, 1.5f) == JET_LASER_WARN && !jet_hit(&o, 1.5f, fh, 107, 224, r),
          "flickering: a warning, not yet harm");
    CHECK(jet_laser_state(&o, 2.0f) == JET_LASER_ON && jet_hit(&o, 2.0f, fh, 107, 224, r), "on");
    o.span = JET_SPAN_TOP;
    CHECK(!jet_hit(&o, 2.0f, fh, 107, 400, r), "a top beam leaves the bottom open");
}

/* THE ROCK LETS GO AS HE COMES, and hanging back holds it. */
static void test_jetpack_rocks_drop_as_he_nears(void)
{
    jet_t j;
    jet_begin(&j, 368.0f, 448.0f);
    j.spawned = JET_GATES;
    j.t = JET_READY_S;
    jet_obj_t *o = &j.obj[0];
    memset(o, 0, sizeof(*o));
    o->live = true, o->kind = JET_ROCK, o->x = 360, o->w = 50, o->y0 = 60, o->fy = 22, o->trig = 220;
    uint32_t rng = 1;
    int score = 0;
    while (o->x > 240.0f) jet_step(&j, &rng, 0.04f, 0, 0, 368.0f, 448.0f, &score);
    CHECK(o->fy == 22.0f, "far off, it hangs");
    while (o->x > 180.0f) jet_step(&j, &rng, 0.04f, 0, 0, 368.0f, 448.0f, &score);
    CHECK(o->fy > 40.0f, "near, it falls");
}

/* JETPACK'S PICTURE: every world draws its own sky behind him, and on its side the scrolling world
 * stays inside the square, leaving the bands above and below it dark. */
static void test_jetpack_draws_each_world_inside_its_field(void)
{
    for (int side = 0; side < 2; side++) {
        if (side) face_set_fit((float)ORIENT_SQ / (float)FACE_H, ORIENT_SQ_Y0 + (int)(ORIENT_SQ * 0.545f));
        float hw, hh;
        face_game_field(&hw, &hh);
        uint16_t first_sky = 0;
        bool skies_differ = false;
        for (int w = 0; w <= JET_WORLDS; w++) {
            game_t g;
            game_reset(&g);
            game_start_as(&g, GAME_JET, 0, 21u + (uint32_t)w, 0.0f, 20.0f);
            uint32_t t = 0;
            for (; t <= GAME_WALK_MS + 40; t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
            g.jet.world = w;
            /* Bumps are ignored: only the picture is under test. */
            for (int k = 0; k < 400; k++, t += 40) {
                game_step(&g, t, 40, 0, 0, hw, hh);
                g.phase = GAME_PLAY;
            }
            face_state_t st;
            face_rest(&st);
            st.game = &g;
            st.game_ms = t;
            memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
            face_draw(fb, 0, &st);
            const int top = side ? ORIENT_SQ_Y0 : 0;
            const uint16_t sky = fb[(top + 100) * FACE_W + 2];
            CHECK(sky != 0, "a sky behind him");
            if (w == 0) first_sky = sky;
            skies_differ |= sky != first_sky;
            if (side) {
                int outside = 0;
                for (int y = 0; y < FACE_H; y++) {
                    if (y >= ORIENT_SQ_Y0 && y < ORIENT_SQ_Y0 + ORIENT_SQ) continue;
                    for (int x = 0; x < FACE_W; x++) outside += fb[y * FACE_W + x] != 0;
                }
                CHECK(outside == 0, "on its side, nothing outside the square");
            }
        }
        CHECK(skies_differ, "each world its own sky");
    }
    face_set_fit(1.0f, -1);
}

/* ONE BUMP ENDS THE ROUND; A TAP RETRIES THE WORLD HE REACHED, at the score it began with. */
static void test_jetpack_a_bump_and_a_retry(void)
{
    const float hw = 184.0f, hh = 224.0f;
    game_t g;
    game_reset(&g);
    game_start_as(&g, GAME_JET, 0, 9, 0.0f, 20.0f);
    uint32_t t = 0;
    for (; t <= GAME_WALK_MS + 40; t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
    g.jet.world = 3;
    g.jet.score_at_world = 20;
    g.score = 25;
    jet_obj_t *o = &g.jet.obj[0];
    memset(o, 0, sizeof(*o));
    o->live = true, o->kind = JET_PIPE, o->x = g.jet.jx - 20, o->w = 60, o->y0 = 60, o->gap = 80;
    const unsigned ev = game_step(&g, t, 40, 0, 0, hw, hh);
    CHECK((ev & GAME_EV_HIT) && g.phase == GAME_OVER && g.best == 25, "a bump: the round is over");
    game_tap(&g, t + GAME_REPLAY_MS + 40);
    CHECK(g.phase == GAME_PLAY && g.jet.world == 3 && g.score == 20, "a tap: the same world, its score");
    bool live = false;
    for (int i = 0; i < JET_MAX_OBJ; i++) live |= g.jet.obj[i].live;
    CHECK(!live && g.jet.t == 0.0f, "from its start");
    game_stop(&g, t + 2000);
    CHECK(g.phase == GAME_WALK_OUT, "stopped, he flies home");
    float x, y, s;
    game_figure(&g, t + 2000 + GAME_WALK_MS, &x, &y, &s);
    CHECK(s == 1.0f, "and grows back");
}

static void test_a_meal_is_three_bites_of_a_cookie(void)
{
    /* The owner: "the eat animation can probably be better with multiple bites being taken and
       kind of a longer animation and sound effect too." */
    /* Three bites (0.4.11, owner: "a little too long. Have it only three bites"). */
    CHECK(EAT_BITES == 3 && rig_spec(ACT_EAT)->dur_ms == 2880, "three bites, 0.96 s apiece");

    /* A CRUNCH ON EVERY BITE, ON THE BITE: nothing as it starts (the hand is still on its way
       up), then a re-cue as each one lands, at the panel's 25 fps and at a ragged 7. */
    CHECK(!rig_cue_on_start(ACT_EAT), "the meal does not crunch before the first bite");
    CHECK(rig_cue_on_start(ACT_TICKLE) && rig_cue_on_start(ACT_DIZZY),
          "everything else sounds as it starts");
    for (int step = 40; step <= 140; step += 100) {
        const int dur = rig_spec(ACT_EAT)->dur_ms;
        int again = 0, bites = 0;
        float p0 = 0.0f;
        for (int t = 0; t < dur; t += step) {
            const float p = (float)t / (float)dur;
            again += rig_recue(ACT_EAT, p0, p);
            p0 = p;
        }
        bites = rig_eat_bites(1.0f, NULL);
        CHECK(again == EAT_BITES && bites == EAT_BITES, "a crunch for each bite");
        /* Each crunch on the frame its bite's count goes up. */
        p0 = 0.0f;
        for (int t = 0; t < dur; t += step) {
            const float p = (float)t / (float)dur;
            if (rig_recue(ACT_EAT, p0, p)) {
                CHECK(rig_eat_bites(p, NULL) > rig_eat_bites(p0, NULL), "on the bite itself");
            }
            p0 = p;
        }
    }

    /* THE COOKIE GETS SMALLER WITH EVERY BITE and is gone at the end, on both forms. */
    const uint16_t dough = rgb565(0xD9, 0xA0, 0x5B);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        long last = -1;
        for (int b = 0; b <= EAT_BITES; b++) {
            /* Just before bite b+1 lands: crumbs from bite b have fallen, the cookie is still. */
            const float p = b < EAT_BITES ? ((float)b + 0.2f) / EAT_BITES : 0.999f;
            rig_for(ACT_EAT, p, 1.0f, 0, &st.rig);
            rig_figure(ACT_EAT, p, 1.0f, 0, 0.0f, &st.fig);
            face_draw(fb, 0, &st);
            const long n = count_colour(dough);
            if (b == 0) CHECK(n > 1000, "a whole cookie to start");
            if (b > 0 && b < EAT_BITES) CHECK(n < last - 100, "each bite takes a piece out of it");
            if (b == EAT_BITES) CHECK(n == 0, "and the last one finishes it");
            last = n;
        }
    }

    /* HE CHEWS: the mouth opens with no speech at all, before a bite and after it. */
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        static uint16_t shut[FACE_W * FACE_H];
        rig_for(ACT_EAT, 0.6f / EAT_BITES, 1.0f, 0, &st.rig);
        rig_figure(ACT_EAT, 0.6f / EAT_BITES, 1.0f, 0, 0.0f, &st.fig);
        st.fig.chew = 0.0f;
        face_draw(fb, 0, &st);
        memcpy(shut, fb, sizeof(shut));
        rig_figure(ACT_EAT, 0.6f / EAT_BITES, 1.0f, 0, 0.0f, &st.fig);
        st.fig.chew = 0.45f;
        face_draw(fb, 0, &st);
        CHECK(memcmp(shut, fb, sizeof(shut)) != 0, "chewing opens the mouth, with nothing said");
    }
}

static void test_a_snack_is_one_of_eight_and_never_the_same_twice(void)
{
    /* The owner: "Kids are also requesting a random item to eat, maybe one out of eight
       possibilities." */
    CHECK(FOOD_COUNT == 8, "eight things he might eat");
    int seen[FOOD_COUNT] = {0};
    food_t f = FOOD_COOKIE;
    uint32_t rnd = 12345u;
    for (int i = 0; i < 400; i++) {
        rnd = rnd * 1103515245u + 12345u;
        const food_t next = food_pick(f, rnd >> 8);
        CHECK((unsigned)next < (unsigned)FOOD_COUNT, "always one of the eight");
        CHECK(next != f, "and never the same twice running");
        seen[next]++;
        f = next;
    }
    for (int k = 0; k < FOOD_COUNT; k++) CHECK(seen[k] > 20, "every one of them turns up");

    /* EACH ONE IS DRAWN AND EATEN: its own colour on the screen to start, none of it left
       after the last bite. Its crumb colour is its body's, so that is what is counted. */
    static const uint32_t BODY[FOOD_COUNT] = {0xD9A05B, 0xE03030, 0xF5D040, 0xF6C645,
                                              0xF07CB0, 0xF0861E, 0xF04A5A, 0xE82E3C};
    for (int k = 0; k < FOOD_COUNT; k++) {
        const uint16_t body = rgb565((uint8_t)(BODY[k] >> 16), (uint8_t)(BODY[k] >> 8),
                                     (uint8_t)BODY[k]);
        for (int form = 0; form < FORM_COUNT; form++) {
            face_state_t st;
            face_rest(&st);
            st.form = (face_form_t)form;
            st.food = (food_t)k;
            rig_for(ACT_EAT, 0.0f, 1.0f, 0, &st.rig);
            rig_figure(ACT_EAT, 0.0f, 1.0f, 0, 0.0f, &st.fig);
            face_draw(fb, 0, &st);
            CHECK(count_colour(body) > 250, "the food is there to see");
            rig_for(ACT_EAT, 0.999f, 1.0f, 0, &st.rig);
            rig_figure(ACT_EAT, 0.999f, 1.0f, 0, 0.0f, &st.fig);
            face_draw(fb, 0, &st);
            CHECK(count_colour(body) == 0, "and it is all gone after the last bite");
        }
    }
}

static void test_three_meals_in_a_minute_and_he_has_to_go(void)
{
    /* The owner: "If he eats three times and within 1 minute, he should have to poop
       afterwards. The poop should stay on the screen for say 20 seconds. And should slide
       around with the angle of the device." */
    poop_t pp;
    poop_reset(&pp);
    CHECK(!poop_ate(&pp, 1000) && !poop_ate(&pp, 20000), "one and two meals owe nothing");
    CHECK(poop_ate(&pp, 59000) && pp.owed, "the third inside the minute does");
    CHECK(!poop_ate(&pp, 61000), "and the count starts again: a fourth does not owe a second");

    poop_reset(&pp);
    poop_ate(&pp, 0);
    poop_ate(&pp, 40000);
    CHECK(!poop_ate(&pp, 70000), "three meals over seventy seconds owe nothing");
    CHECK(poop_ate(&pp, 90000), "but the last three of four inside a minute do");

    /* ON THE FLOOR FOR TWENTY SECONDS, popping in and shrinking away. */
    poop_reset(&pp);
    poop_ate(&pp, 0);
    poop_ate(&pp, 1);
    poop_ate(&pp, 2);
    poop_drop(&pp, 10000, 0.0f, POOP_HALF, 0u);
    CHECK(!pp.owed && pp.on, "dropping it pays off what was owed");
    CHECK(poop_scale(&pp, 10000) < 0.05f && poop_scale(&pp, 10000 + POOP_POP_MS) > 0.99f,
          "it plops in");
    CHECK(poop_scale(&pp, 10000 + POOP_SHOW_MS - 100) < 0.5f, "and shrinks away at the end");
    uint32_t t = 10000;
    for (; t < 10000 + POOP_SHOW_MS + 200; t += 40) poop_step(&pp, t, 0.0f, 40, 150.0f);
    CHECK(!pp.on && poop_scale(&pp, t) == 0.0f, "gone after twenty seconds");

    /* DROPPED BEYOND THE FLOOR'S END (on its side the lean runs to 110, so behind him can be
       -220 against a floor of 150), it lands on the end of the floor, not off it — and on a
       level panel it would otherwise have stayed off it all twenty seconds (review on 0.4.11). */
    poop_drop(&pp, 0, -220.0f, POOP_HALF, 0u);
    for (t = 0; t < 1000; t += 40) poop_step(&pp, t, 0.0f, 40, POOP_HALF);
    CHECK(pp.x >= -POOP_HALF && pp.x <= POOP_HALF, "it lands on the floor, never past its end");

    /* IT SLIDES DOWNHILL, and stays put on the level. */
    poop_drop(&pp, 0, 0.0f, POOP_HALF, 0u);
    for (t = 0; t < 1000; t += 40) poop_step(&pp, t, 0.03f, 40, 150.0f);
    CHECK(pp.x == 0.0f, "a panel a hair off level does not make it creep");
    for (t = 1000; t < 1600; t += 40) poop_step(&pp, t, 0.5f, 40, 150.0f);
    CHECK(pp.x > 40.0f, "tilted right side down, it slides right");
    const float right = pp.x;
    for (t = 1600; t < 3600; t += 40) poop_step(&pp, t, -0.5f, 40, 150.0f);
    CHECK(pp.x < right - 60.0f, "and back the other way when the tilt turns");
    for (t = 3600; t < 8000; t += 40) poop_step(&pp, t, -1.0f, 40, 150.0f);
    CHECK(pp.x >= -150.0f && pp.x < -140.0f, "and stops at the edge rather than leaving");
    for (t = 8000; t < 10000; t += 40) poop_step(&pp, t, 0.0f, 40, 150.0f);
    const float rest = pp.x;
    poop_step(&pp, 10040, 0.0f, 40, 150.0f);
    CHECK(pp.x == rest, "levelled, it settles and stays");

    /* THE PLOP: no sound as he squats, one as it lands, exactly once. */
    CHECK(!rig_cue_on_start(ACT_POOP), "silent while he squats");
    int plops = 0;
    float p0 = 0.0f;
    for (int ms = 0; ms < rig_spec(ACT_POOP)->dur_ms; ms += 40) {
        const float p = (float)ms / (float)rig_spec(ACT_POOP)->dur_ms;
        plops += rig_recue(ACT_POOP, p0, p);
        p0 = p;
    }
    CHECK(plops == 1, "and one plop as it lands");

    /* DRAWN ON THE FLOOR, where `poop_x` says, on both forms. */
    const uint16_t brown = rgb565(0x8A, 0x55, 0x2B);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        face_draw(fb, 0, &st);
        CHECK(count_colour(brown) == 0, "nothing on the floor until there is");
        double cx[2];
        for (int k = 0; k < 2; k++) {
            st.poop_size = 1.0f;
            st.poop_x = k ? 120.0f : -120.0f;
            face_draw(fb, 0, &st);
            double sum = 0, n = 0;
            for (int i = 0; i < FACE_W * FACE_H; i++) {
                if (fb[i] == brown) {
                    sum += i % FACE_W;
                    n++;
                }
            }
            CHECK(n > 800, "a poop you can see across a room");
            cx[k] = sum / n;
        }
        CHECK(cx[1] - cx[0] > 200.0, "and it is where it has slid to");
    }
}

static void test_the_square_slides_into_the_bands_with_one_mapping(void)
{
    static unsigned char seen[FACE_W * FACE_H];
    for (int q = 1; q <= 3; q += 2) {
        for (int lean = -FACE_LEAN_MAX_SIDE; lean <= FACE_LEAN_MAX_SIDE; lean += 5) {
            const int win = orient_window(q, lean, FACE_LEAN_MAX_SIDE, false);
            CHECK(win % 2 == 0, "the window starts on an even row, as the controller takes it");
            CHECK(win >= -ORIENT_WIN_MAX && win <= ORIENT_WIN_MAX, "and never leaves the glass");
            const int wy = ORIENT_SQ_Y0 + win;
            memset(seen, 0, sizeof(seen));
            int fails = 0;
            for (int px = 0; px < ORIENT_SQ; px++) {
                for (int py = wy; py < wy + ORIENT_SQ; py++) {
                    int fx, fy, nx, ny;
                    orient_panel_to_frame(q, win, px, py, &fx, &fy);
                    if (fx < 0 || fx >= ORIENT_SQ || fy < ORIENT_SQ_Y0 ||
                        fy >= ORIENT_SQ_Y0 + ORIENT_SQ || seen[fy * FACE_W + fx]++) {
                        fails++;
                        continue;
                    }
                    orient_panel_to_frame(q, win, px, py + 1, &nx, &ny);
                    if (ny != fy || nx - fx != (q == 1 ? -1 : 1)) fails++;
                }
            }
            CHECK(fails == 0, "each glass pixel of the window is one frame pixel of the square");
        }
        /* At full lean the square's edge is the glass's: 0 or 448 - 368 = 80 rows down. */
        const int right = orient_window(q, FACE_LEAN_MAX_SIDE, FACE_LEAN_MAX_SIDE, false);
        const int left = orient_window(q, -FACE_LEAN_MAX_SIDE, FACE_LEAN_MAX_SIDE, false);
        CHECK(right == -left && (right == ORIENT_WIN_MAX || right == -ORIENT_WIN_MAX),
              "full lean takes the square all the way into the band");
        /* Toward the lean: the figure's right edge lands further to the viewer's right, which
           is panel -Y clockwise and +Y anticlockwise. */
        const int edge_at_rest = q == 1 ? ORIENT_SQ_Y0 : ORIENT_SQ_Y0 + ORIENT_SQ - 1;
        const int edge_leaned = q == 1 ? ORIENT_SQ_Y0 + right : ORIENT_SQ_Y0 + right + ORIENT_SQ - 1;
        int fx, fy;
        orient_panel_to_frame(q, right, 0, edge_leaned, &fx, &fy);
        CHECK(fx == ORIENT_SQ - 1, "the window's viewer-right edge is the figure's right edge");
        CHECK(q == 1 ? edge_leaned < edge_at_rest : edge_leaned > edge_at_rest,
              "and a lean right moves it to the viewer's right");
    }
    CHECK(orient_window(0, FACE_LEAN_MAX, FACE_LEAN_MAX, false) == 0 &&
              orient_window(2, -FACE_LEAN_MAX, FACE_LEAN_MAX, false) == 0,
          "upright and upside down there is no band to slide into");
    CHECK(orient_window(1, 1000, FACE_LEAN_MAX_SIDE, false) == -ORIENT_WIN_MAX,
          "a lean past the limit is clamped, not extrapolated off the glass");
    /* The owner, on Jetpack: "the whole game view shifts left and right and the robot doesn't
       actually change". In a game the side tilt steers him, so the field holds still. */
    for (int q = 1; q <= 3; q += 2) {
        CHECK(orient_window(q, FACE_LEAN_MAX_SIDE, FACE_LEAN_MAX_SIDE, true) == 0 &&
                  orient_window(q, -FACE_LEAN_MAX_SIDE, FACE_LEAN_MAX_SIDE, true) == 0,
              "in a game the square stays centred whatever the tilt");
    }
    int fx, fy;
    orient_panel_to_frame(0, 40, 17, 29, &fx, &fy);
    CHECK(fx == 17 && fy == 29, "portrait ignores the window");
}

/* The head turns back toward true up by a share of the angle the panel is turned. */
static void test_the_head_rights_itself_against_the_tilt(void)
{
    for (int q = 0; q < 4; q++) {
        /* Gravity this quarter's `down`, then turned 20 degrees right side down. Each quarter's
           down axis sits at its CENTRE_DEG; right side down is the anticlockwise side of it in
           atan2(ay, ax), the way upright's -ay is. */
        static const float CENTRE[4] = {0.0f, 270.0f, 180.0f, 90.0f};
        int ax, ay, tilt, down;
        gravity_at(CENTRE[q] - 20.0f, &ax, &ay);
        orient_axes(q, ax, ay, &tilt, &down);
        CHECK(tilt > 0 && down > 0, "right side down reads as a positive tilt in every quarter");
        const float u = orient_upright(tilt, down, 0.6f, 45.0f);
        CHECK(u < -11.5f && u > -12.5f, "and turns the head back anticlockwise by 0.6 of it");
        gravity_at(CENTRE[q] + 20.0f, &ax, &ay);
        orient_axes(q, ax, ay, &tilt, &down);
        CHECK(orient_upright(tilt, down, 0.6f, 45.0f) > 11.5f, "left side down, clockwise");
        gravity_at(CENTRE[q], &ax, &ay);
        orient_axes(q, ax, ay, &tilt, &down);
        CHECK(fabsf(orient_upright(tilt, down, 0.6f, 45.0f)) < 0.01f, "level, nothing");
    }
    CHECK(orient_upright(8000, 10, 0.6f, 45.0f) > -27.01f, "clamped at the quarter's edge");
    CHECK(orient_upright(100, -8000, 0.6f, 45.0f) < 0.0f, "and sane on a reading past flat");

    /* On the drawing: the head moves toward the righting and the feet do not. */
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        face_draw(fb, 0, &st);
        int x0, x1, y0, y1;
        bbox(&x0, &x1, &y0, &y1);
        const int head_rows = y0 + (y1 - y0) / 4, feet_rows = y1 - (y1 - y0) / 4;
        static uint16_t rest[FACE_W * FACE_H];
        memcpy(rest, fb, sizeof(rest));
        float cx[2];
        for (int k = 0; k < 2; k++) {
            st.upright = k ? 20.0f : -20.0f;
            face_draw(fb, 0, &st);
            double sum = 0, n = 0;
            for (int y = y0; y < head_rows; y++) {
                for (int x = 0; x < FACE_W; x++) {
                    if (fb[y * FACE_W + x]) {
                        sum += x;
                        n++;
                    }
                }
            }
            cx[k] = (float)(sum / n);
            CHECK(memcmp(fb + feet_rows * FACE_W, rest + feet_rows * FACE_W,
                         (size_t)(FACE_H - feet_rows) * FACE_W * sizeof(uint16_t)) == 0,
                  "the feet stay planted while the head rights itself");
        }
        CHECK(cx[1] - cx[0] > (f == FORM_ROBOT ? 8.0f : 40.0f),
              "a clockwise righting carries the head right, anticlockwise left");
    }
}

/* The face's features — what a back view takes away: eyes, lids, beak — at `up` degrees. */
static int face_features(float up, float talk, uint16_t *front, uint16_t *back, double *cx,
                         double *cy)
{
    face_state_t st;
    face_rest(&st);
    st.upright = up;
    st.talk = talk;
    face_draw(front, 0, &st);
    st.fig.facing = -1.0f;
    face_draw(back, 0, &st);
    double sx = 0, sy = 0;
    int n = 0;
    for (int i = 0; i < FACE_W * FACE_H; i++) {
        if (front[i] != back[i]) {
            sx += i % FACE_W;
            sy += i / FACE_W;
            n++;
        }
    }
    *cx = sx / n;
    *cy = sy / n;
    return n;
}

static void test_the_righted_head_turns_its_eyes_and_beak_too(void)
{
    /* The owner, with a photo of a panel on its side: "you can see how the eye position being
       redrawn without the bottom eyelid parts being done again. Looks a little funny and beak
       needs to be redrawn correctly." 0.4.6 turned WHERE each feature sat and drew every one
       square to the glass, so the happy cheek arc sat beside each eye and the beak's four bars
       stacked into a ladder.

       So: the features of a turned head are the upright features, turned. Each upright pixel is
       turned by the same angle about the features' centroid and must find its own colour there.
       Square-to-the-glass features match 65-77% at 30-45 degrees; turned ones 96-97%, the rest
       being where two roundings of one edge disagree. */
    static uint16_t a[FACE_W * FACE_H], b[FACE_W * FACE_H];
    static uint16_t c[FACE_W * FACE_H], d[FACE_W * FACE_H];
    for (int t = 0; t < 2; t++) {
        const float talk = t ? 0.6f : 0.0f; /* the jaw open as well as shut */
        double ax, ay, cx, cy;
        face_features(0.0f, talk, a, b, &ax, &ay);
        const float ups[] = {30.0f, 45.0f, -30.0f, -45.0f};
        for (unsigned k = 0; k < sizeof(ups) / sizeof(ups[0]); k++) {
            face_features(ups[k], talk, c, d, &cx, &cy);
            const double r = ups[k] * M_PI / 180.0, cs = cos(r), sn = sin(r);
            int hit = 0, all = 0;
            for (int i = 0; i < FACE_W * FACE_H; i++) {
                if (a[i] == b[i]) continue;
                const double x = i % FACE_W - ax, y = i / FACE_W - ay;
                const int X = (int)lround(cx + x * cs - y * sn);
                const int Y = (int)lround(cy + x * sn + y * cs);
                all++;
                if (X >= 0 && X < FACE_W && Y >= 0 && Y < FACE_H && c[Y * FACE_W + X] == a[i]) hit++;
            }
            CHECK((double)hit / all > 0.93, "a righted head's eyes, lids and beak turn with it");
        }
    }
}

static void test_the_orientation_needs_a_band_crossed_on_purpose(void)
{
    /* The owner: "the tilt going to 90 and causing an orientation change shouldn't happen right
       at 45. We should have like an extra 20 you should have to go, and then another 20 back
       past that 45 to go back the other way."

       THE OLD CODE HAD NO HYSTERESIS AT THE BOUNDARY, which is easy to miss because it looks
       like it does: `FLIP_THRESHOLD` gated how much gravity was in the plane, but WHICH quarter
       came from `|ax| > |ay|`, and that turns over at exactly 45 degrees. Held at 45 the two
       axes are equal and noise picks the orientation, several times a second. */
    int ax, ay;

    /* Upright stays upright well past the old boundary. */
    for (float d = 0.0f; d <= 64.0f; d += 4.0f) {
        gravity_at(d, &ax, &ay);
        CHECK(orient_quarter(0, ax, ay) == 0, "upright holds past 45 degrees");
    }
    gravity_at(70.0f, &ax, &ay);
    CHECK(orient_quarter(0, ax, ay) == 3, "and gives way once the band is crossed");

    /* AND IT IS STICKY THE OTHER WAY TOO, which is the half that stops the oscillation. Having
       landed in 3, coming back must go well past 45 before returning — at 40 degrees, which the
       old code would already have called upright, it stays. */
    gravity_at(40.0f, &ax, &ay);
    CHECK(orient_quarter(3, ax, ay) == 3, "the new orientation holds coming back");
    gravity_at(20.0f, &ax, &ay);
    CHECK(orient_quarter(3, ax, ay) == 0, "until it too has crossed the band");

    /* THE PROPERTY THAT MATTERS: sitting exactly on the boundary, nothing changes — whichever
       quarter you were in, you stay in. This is the check the old comparison fails outright. */
    gravity_at(45.0f, &ax, &ay);
    CHECK(orient_quarter(0, ax, ay) == 0, "held at 45 from upright, stay upright");
    CHECK(orient_quarter(3, ax, ay) == 3, "held at 45 from landscape, stay landscape");

    /* Noise on the boundary must not flip it either — the actual symptom. */
    int flips = 0, last = 0;
    for (int i = 0; i < 400; i++) {
        gravity_at(45.0f + (float)((i * 7919) % 41 - 20) * 0.05f, &ax, &ay);
        const int q = orient_quarter(last, ax, ay);
        if (q != last) flips++;
        last = q;
    }
    CHECK(flips == 0, "and jitter on the boundary never flips it");

    /* Flat on its back is not an orientation: hold whatever was being drawn. */
    CHECK(orient_quarter(2, 100, -80) == 2, "a flat panel keeps the orientation it had");
    CHECK(orient_quarter(1, 0, 0) == 1, "including a perfectly still one");

    /* All four are reachable, and each from its own centre. */
    for (int q = 0; q < 4; q++) {
        static const float CENTRE[4] = {0.0f, 270.0f, 180.0f, 90.0f};
        gravity_at(CENTRE[q], &ax, &ay);
        CHECK(orient_quarter(q, ax, ay) == q, "every quarter is stable at its own centre");
        /* And is reached from the opposite one, rather than stepping round through a
           neighbour: a panel set down and picked up the other way should land where it is. */
        const int opposite = (q + 2) % 4;
        CHECK(orient_quarter(opposite, ax, ay) == q, "and reachable from the far side");
    }
}

/* ---- the playback ring -------------------------------------------------------------- */

#define RING_CAP 64

static void fill_seq(int16_t *out, int n, int start)
{
    for (int i = 0; i < n; i++) out[i] = (int16_t)(start + i);
}

/** Drain the whole ring into `out`, one contiguous run at a time, as the audio task does. */
static int drain(ring_t *r, int16_t *out, int want)
{
    int got = 0;
    while (got < want) {
        int at = 0;
        const int run = ring_read_run(r, want - got, &at);
        if (run <= 0) break;
        for (int i = 0; i < run; i++) out[got + i] = r->buf[at + i];
        ring_advance(r, run);
        got += run;
    }
    return got;
}

static void test_an_empty_ring_and_a_full_one_are_not_the_same_answer(void)
{
    /* The classic ring bug, and the reason the cursors count rather than index: two indices
       that have met could mean either, and picking wrong either ends a child's message early
       or overwrites the second she is listening to. */
    int16_t buf[RING_CAP];
    int16_t in[RING_CAP];
    ring_t r;
    ring_init(&r, buf, RING_CAP);
    CHECK(ring_filled(&r) == 0, "a fresh ring is empty");

    fill_seq(in, RING_CAP, 1);
    CHECK(ring_write(&r, in, RING_CAP * 2) == RING_CAP * 2, "a full ring's worth is accepted");
    CHECK(ring_filled(&r) == RING_CAP, "and it reads as full, not as empty");
    CHECK(ring_write(&r, in, 2) == 0, "a full ring refuses rather than overwriting");
}

static void test_what_goes_in_comes_out_in_order_across_the_wrap(void)
{
    /* THE WRAP IS WHERE THIS GOES WRONG QUIETLY. An off-by-one plays a fragment of an earlier
       second in the middle of a message — not a crash, not a log line, just a child hearing
       something her father did not say. Written and drained in sizes that do not divide the
       capacity, so the seam lands somewhere different every pass. */
    int16_t buf[RING_CAP];
    ring_t r;
    ring_init(&r, buf, RING_CAP);

    int16_t in[7];
    int16_t out[7];
    int next = 0;
    for (int pass = 0; pass < 50; pass++) {
        fill_seq(in, 7, next);
        CHECK(ring_write(&r, in, 7 * 2) == 7 * 2, "a small write always fits a drained ring");
        CHECK(drain(&r, out, 7) == 7, "and comes straight back out");
        for (int i = 0; i < 7; i++) {
            CHECK(out[i] == (int16_t)(next + i), "every sample survives the wrap, in order");
        }
        next += 7;
    }
}

static void test_a_partial_write_reports_what_it_took(void)
{
    /* The producer offers the rest of what it read; a wrong count here silently drops audio
       out of the middle of a message. */
    int16_t buf[RING_CAP];
    int16_t in[RING_CAP];
    ring_t r;
    ring_init(&r, buf, RING_CAP);
    fill_seq(in, RING_CAP, 100);

    CHECK(ring_write(&r, in, (RING_CAP - 10) * 2) == (RING_CAP - 10) * 2, "most of it fits");
    const int took = ring_write(&r, in, 40 * 2);
    CHECK(took == 10 * 2, "and the rest takes exactly the room that was left");
    CHECK(ring_filled(&r) == RING_CAP, "which fills it");
}

static void test_a_lone_byte_is_refused_so_the_caller_must_carry_it(void)
{
    /* THE SHARP EDGE THAT CAUSED A HANG, pinned so it cannot be forgotten twice.
     *
     * This ring deals in SAMPLES, so a single byte is not a unit it can take — and a caller
     * that treats the refusal as "full, try again" spins forever. That is exactly what
     * `jpanel.c`'s pump did on its first cut: `esp_http_client_read` returns whatever the
     * transport has, which on a timeout or a FIN mid-body is routinely an odd count, and the
     * lone trailing byte was offered every 20 ms to a ring that would never take it — on the
     * task that also polls, sends and acknowledges.
     *
     * The fix is in the caller (it carries the odd byte into the next read, which is also the
     * only way the samples stay aligned). What is fixed HERE is the contract being explicit,
     * so the next person to write a producer learns it from a test rather than from a panel
     * that stopped answering. */
    int16_t buf[RING_CAP];
    const uint8_t one = 0x7F;
    ring_t r;
    ring_init(&r, buf, RING_CAP);
    CHECK(ring_write(&r, &one, 1) == 0, "a lone byte is not a sample and is refused");
    CHECK(ring_filled(&r) == 0, "and nothing is consumed by the attempt");

    /* An odd count takes the whole samples and leaves the last byte, which the caller must
       notice: the RETURN is what says how much was taken, never the argument. */
    const uint8_t three[3] = {1, 2, 3};
    CHECK(ring_write(&r, three, 3) == 2, "an odd write reports the even part it took");
    CHECK(ring_filled(&r) == 1, "one sample in");
}

static void test_a_read_run_never_crosses_the_seam(void)
{
    /* The codec is handed a POINTER, not a callback, so a run that wrapped would play the
       wrong memory. The reader asks for a chunk and is given however much is contiguous. */
    int16_t buf[RING_CAP];
    int16_t in[RING_CAP];
    ring_t r;
    ring_init(&r, buf, RING_CAP);
    fill_seq(in, RING_CAP, 1);

    /* Put the read cursor near the end so the next fill straddles the seam. */
    ring_write(&r, in, RING_CAP * 2);
    int16_t sink[RING_CAP];
    drain(&r, sink, RING_CAP - 5);
    ring_write(&r, in, (RING_CAP - 5) * 2);

    int at = 0;
    const int run = ring_read_run(&r, RING_CAP, &at);
    CHECK(run > 0, "there is something to play");
    CHECK(at + run <= RING_CAP, "and the run stays inside the buffer");
}

static void test_an_empty_ring_offers_nothing_rather_than_garbage(void)
{
    int16_t buf[RING_CAP];
    ring_t r;
    ring_init(&r, buf, RING_CAP);
    int at = 99;
    CHECK(ring_read_run(&r, 16, &at) == 0, "nothing to play");
    CHECK(at == 0, "and a start index that cannot be used by accident");
    ring_advance(&r, 0);
    CHECK(ring_filled(&r) == 0, "advancing nothing changes nothing");
}

static void test_the_cursors_survive_their_own_wrap(void)
{
    /* `w` and `r` are uint32 sample counts. At 16 kHz they roll over after about three days
       of continuous audio — a panel is up for longer than that — and unsigned subtraction has
       to keep giving the right answer through it. */
    int16_t buf[RING_CAP];
    ring_t r;
    ring_init(&r, buf, RING_CAP);
    r.w = 0xFFFFFFF0u;
    r.r = 0xFFFFFFF0u;
    CHECK(ring_filled(&r) == 0, "empty right before the counters wrap");

    int16_t in[32];
    fill_seq(in, 32, 7);
    CHECK(ring_write(&r, in, 32 * 2) == 32 * 2, "a write across the counter wrap is accepted");
    CHECK(ring_filled(&r) == 32, "and the fill is still counted correctly");

    int16_t out[32];
    CHECK(drain(&r, out, 32) == 32, "it all comes back");
    for (int i = 0; i < 32; i++) CHECK(out[i] == (int16_t)(7 + i), "in order, through the wrap");
    CHECK(ring_filled(&r) == 0, "and the ring is empty again");
}

static void test_a_reset_empties_it_without_touching_the_bytes(void)
{
    /* `audio_stream_abort` is a finger on the screen: stop now, keep nothing. */
    int16_t buf[RING_CAP];
    int16_t in[16];
    ring_t r;
    ring_init(&r, buf, RING_CAP);
    fill_seq(in, 16, 3);
    ring_write(&r, in, 16 * 2);
    ring_reset(&r);
    CHECK(ring_filled(&r) == 0, "a reset ring has nothing to play");
    int at = 0;
    CHECK(ring_read_run(&r, 16, &at) == 0, "and offers nothing");
}

/* ---- screen sleep ------------------------------------------------------------------ */

static void test_the_screen_only_ever_gets_darker_with_time(void)
{
    /* The one property a bedside table cares about: no amount of sitting still ever makes
       the screen come BACK. A non-monotone stage rule would light a dark room at 3 a.m. and
       there would be no way to tell from a log why. Stepped in half-minutes across the whole
       first hour, which crosses both thresholds and keeps going well past the second. */
    screen_stage_t last = screen_stage(0);
    CHECK(last == SCREEN_AWAKE, "a panel just touched is awake");
    for (uint32_t t = 0; t <= 60u * 60u * 1000u; t += 30u * 1000u) {
        const screen_stage_t now = screen_stage(t);
        CHECK((int)now >= (int)last, "time never wakes the screen back up");
        last = now;
    }
    CHECK(last == SCREEN_DARK, "and an hour alone leaves it dark");
}

static void test_each_stage_arrives_exactly_when_it_says(void)
{
    /* The thresholds are inclusive, and the second one is reached from the first rather than
       skipping it — a rule that jumped straight to dark would lose the warning stage the dim
       is there to be. */
    CHECK(screen_stage(SCREEN_DIM_MS - 1) == SCREEN_AWAKE, "awake right up to the dim");
    CHECK(screen_stage(SCREEN_DIM_MS) == SCREEN_DIM, "and dims on the minute it says");
    CHECK(screen_stage(SCREEN_DARK_MS - 1) == SCREEN_DIM, "dim right up to the dark");
    CHECK(screen_stage(SCREEN_DARK_MS) == SCREEN_DARK, "and goes dark on the minute it says");
    CHECK(SCREEN_DIM_MS < SCREEN_DARK_MS, "the warning stage comes before the dark one");
}

/* THE ROUND BOARD ON BATTERY (owner, 2026-12-24): dim at five minutes, off at seven, and on USB
   neither, at any idle at all. */
static void test_the_battery_panel_dims_at_five_and_switches_off_at_seven(void)
{
    CHECK(screen_stage_battery(SCREEN_DIM_MS - 1, false) == SCREEN_AWAKE, "awake up to five");
    CHECK(screen_stage_battery(SCREEN_DIM_MS, false) == SCREEN_DIM, "dim at five");
    CHECK(screen_stage_battery(0xFFFFFFFFu, false) == SCREEN_DIM, "never a dark stage");
    CHECK(!screen_battery_off(SCREEN_BATTERY_OFF_MS - 1, false), "on up to seven");
    CHECK(screen_battery_off(SCREEN_BATTERY_OFF_MS, false), "off at seven");
    CHECK(SCREEN_BATTERY_OFF_MS == 7u * 60u * 1000u && SCREEN_DIM_MS == 5u * 60u * 1000u,
          "the owner's five and seven");
    for (uint32_t t = 0; t <= 24u * 60u * 60u * 1000u; t += 60u * 1000u) {
        CHECK(screen_stage_battery(t, true) == SCREEN_AWAKE, "on USB it never dims");
        CHECK(!screen_battery_off(t, true), "and never switches off");
    }
    CHECK(!screen_battery_off(0xFFFFFFFFu, true), "not even at the largest idle");
    /* Unplugging is activity: an hour on the cable must not switch it off the moment it comes
       out, so the change itself restarts the idle clock (display.c). */
    bool was = true;
    CHECK(!screen_power_changed(&was, true), "still on USB: nothing changed");
    CHECK(screen_power_changed(&was, false), "unplugged: a change, once");
    CHECK(!screen_power_changed(&was, false), "and not again while it stays on battery");
    CHECK(screen_power_changed(&was, true), "plugged back in: a change");
}

static void test_a_long_night_does_not_wrap_back_to_a_lit_screen(void)
{
    /* `idle_ms` is a millisecond difference of a 32-bit timer, so the arithmetic that feeds
       this rolls over roughly every 49 days. What must NOT happen is the stage rule treating
       a huge idle as a small one. Anything above the dark threshold is dark, right up to the
       largest number that can be handed to it. */
    CHECK(screen_stage(24u * 60u * 60u * 1000u) == SCREEN_DARK, "a full day is still dark");
    CHECK(screen_stage(0xFFFFFFFFu) == SCREEN_DARK, "and so is the largest idle there is");
}

static void test_sleeping_never_makes_the_screen_brighter(void)
{
    /* Whatever the box configured is a CEILING: the sleep is allowed to take light away and
       never to add it. Checked against every brightness a caller can set, because the dim is
       a shift and shifts are exactly where an off-by-one hides. */
    for (int c = 0; c <= 255; c++) {
        const uint8_t want = (uint8_t)c;
        CHECK(screen_level(want, SCREEN_AWAKE, SCREEN_DIM_PERCENT_DEFAULT) == want, "awake shows what the box asked for");
        CHECK(screen_level(want, SCREEN_DIM, SCREEN_DIM_PERCENT_DEFAULT) <= want, "dim is never brighter than configured");
        CHECK(screen_level(want, SCREEN_DARK, SCREEN_DIM_PERCENT_DEFAULT) == 0, "dark is off, whatever was configured");
    }
}

static void test_dim_is_dimmer_but_still_a_visible_pet(void)
{
    /* THE WHOLE POINT OF THE FIRST STAGE. A dim that reached zero would be a second dark
       stage ten minutes early, and the child would be told the panel had crashed. */
    for (int c = 1; c <= 255; c++) {
        CHECK(screen_level((uint8_t)c, SCREEN_DIM, SCREEN_DIM_PERCENT_DEFAULT) > 0, "a configured screen never dims to off");
    }
    CHECK(screen_level(0xFF, SCREEN_DIM, SCREEN_DIM_PERCENT_DEFAULT) < 0xFF, "full brightness actually dims");
    CHECK(screen_level(0, SCREEN_DIM, SCREEN_DIM_PERCENT_DEFAULT) == 0, "an already-dark panel is left alone");
    /* And the floor raises nothing: a box that asked for a very dim screen at bedtime gets
       that screen back, not a brighter one, when the five minutes are up. */
    for (int c = 1; c < SCREEN_DIM_FLOOR; c++) {
        CHECK(screen_level((uint8_t)c, SCREEN_DIM, SCREEN_DIM_PERCENT_DEFAULT) <= (uint8_t)c, "the floor never brightens");
    }
}

static void test_a_still_panel_is_not_moving(void)
{
    const int16_t rest[3] = {120, -80, 8192};
    CHECK(screen_motion(rest, rest) == 0, "an identical sample is no movement at all");
    CHECK(!screen_moved(screen_motion(rest, rest)), "and does not wake anything");
    /* Accelerometer noise at rest is tens of counts, not hundreds. If this trips, the panel
       wakes itself all night on a table nobody is near — the failure the threshold exists to
       prevent, and the one with no visible cause. */
    const int16_t jitter[3] = {120 + 40, -80 - 35, 8192 + 50};
    CHECK(!screen_moved(screen_motion(rest, jitter)), "resting jitter is not movement");
}

static void test_a_hand_picking_it_up_is_movement(void)
{
    const int16_t rest[3] = {0, 0, 8192};
    /* Lifted and tilted: a quarter of a gravity moved onto another axis. Anything a person
       does to one of these deliberately is larger than this. */
    const int16_t lifted[3] = {2048, 0, 8192 - 2048};
    CHECK(screen_moved(screen_motion(rest, lifted)), "a lift wakes the screen");
    /* Direction cannot matter — putting it back down is a wake too. */
    CHECK(screen_motion(lifted, rest) == screen_motion(rest, lifted), "movement is symmetric");
}

static void test_movement_does_not_overflow_at_full_scale(void)
{
    /* The samples are int16 and the difference of two of them does not fit in one, which is
       the classic way a magnitude like this reports a huge movement as a tiny one. */
    const int16_t lo[3] = {INT16_MIN, INT16_MIN, INT16_MIN};
    const int16_t hi[3] = {INT16_MAX, INT16_MAX, INT16_MAX};
    const int d = screen_motion(lo, hi);
    CHECK(d > 0, "opposite extremes are a positive magnitude");
    CHECK(d == 3 * (int)(INT16_MAX - INT16_MIN), "and the full span on every axis");
    CHECK(screen_moved(d), "which is unambiguously movement");
}

static void test_the_open_mouth_is_the_smile_opening(void)
{
    /* The owner: "when changing to the robot, when it speaks the happy face doesn't go away
       while the mouth appears, which looks really weird."

       The first version drew the opening as a rounded BOX under the smile arc, on the theory
       that the smile would read as its lip. It does not — a curved smile with a rectangle
       below it reads as two mouths, because that is what it is.

       THE PROPERTY THAT SEPARATES THEM IS THE CORNERS. A real mouth closes where the lips
       meet, so the opening tapers to nothing at each end; a box is full height right out to
       its edge. Comparing a column at the centre against one near the corner catches that,
       and would have caught it before the owner had to. */
    face_state_t st;
    face_rest(&st);
    st.form = FORM_ROBOT;
    face_draw(fb, 0, &st);
    uint16_t *shut = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(shut != NULL, "scratch frame allocated");
    memcpy(shut, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));

    st.talk = 1.0f;
    face_draw(fb, 0, &st);

    /* Per-column change, across the whole frame — the mouth is the only thing that moved. */
    int col[FACE_W];
    memset(col, 0, sizeof(col));
    int widest = 0;
    for (int x = 0; x < FACE_W; x++) {
        for (int y = 0; y < FACE_H; y++) {
            if (fb[y * FACE_W + x] != shut[y * FACE_W + x]) col[x]++;
        }
        if (col[x] > col[widest]) widest = x;
    }
    CHECK(col[widest] > 10, "the mouth opens somewhere");

    /* Walk out to the edge of the opening and check it closed rather than stopped. */
    int edge = widest;
    while (edge + 1 < FACE_W && col[edge + 1] > 0) edge++;
    const int span = edge - widest;
    CHECK(span > 8, "the opening is wide enough to have corners at all");
    /* NINE TENTHS OF THE WAY OUT, and the fraction is measured rather than picked. The lens
       profile runs 23 px at the centre and 8 at 90% — a rounded box of the same width is
       still near full height there, because its corner radius only bites in the last fifth.
       Checked on BOTH sides, since a taper on one is a shape that slid rather than a mouth
       that opened. */
    CHECK(col[widest + (span * 9) / 10] * 2 < col[widest],
          "the opening tapers toward the corner, as lips do");
    CHECK(col[widest - (span * 9) / 10] * 2 < col[widest], "and toward the other corner");
    free(shut);
}

static void test_the_shuffle_is_driven_by_distance_not_by_a_clock(void)
{
    /* The owner: "the robot should kind of shuffle his legs back and forth as tilt causes him
       to move left and right."

       THE PROPERTY THAT MATTERS IS THE ONE A TIMER WOULD FAIL. A timed wiggle gated on "is he
       moving" looks the same in a screenshot and is wrong in the hand: it keeps stepping after
       he stops and takes the same number of steps to cross the panel slowly as quickly. So the
       phase advances with PIXELS TRAVELLED, and these checks are about that relationship
       rather than about the legs wiggling at all. */
    rig_pose_t base;
    rig_for(ACT_NONE, 0.0f, 1.0f, 0, &base);

    /* Standing still leaves the action's pose exactly alone. */
    rig_walk_t still = {0};
    rig_pose_t p = base;
    for (int i = 0; i < 40; i++) rig_walk(&still, 0.0f, &p);
    CHECK(p.leg_l == base.leg_l && p.leg_r == base.leg_r, "a stationary pet does not shuffle");
    CHECK(p.step == base.step, "and its feet stay down");

    /* Moving swings the legs, and in OPPOSITE directions — one stride, not two legs doing the
       same thing, which is what a careless `+=` on both would give. */
    rig_walk_t going = {0};
    p = base;
    float apart = 0.0f;
    for (int i = 0; i < 12; i++) {
        p = base;
        rig_walk(&going, 4.0f, &p);
        const float dl = p.leg_l - base.leg_l, dr = p.leg_r - base.leg_r;
        if (dl * dr < 0.0f) apart += 1.0f;
    }
    CHECK(apart >= 8.0f, "the legs alternate rather than swinging together");
    CHECK(p.step != base.step, "and the bird lifts a foot too");

    /* THE HEADLINE: the same ground covered in different numbers of frames reaches the same
       point in the stride. A clock-driven phase fails this outright. */
    rig_walk_t slow = {0}, fast = {0};
    rig_pose_t q = base;
    for (int i = 0; i < 20; i++) rig_walk(&slow, 1.0f, &q);
    q = base;
    for (int i = 0; i < 4; i++) rig_walk(&fast, 5.0f, &q);
    const float diff = fabsf(slow.phase - fast.phase);
    CHECK(diff < 0.001f, "twenty pixels is twenty pixels, however many frames it took");

    /* And the faster crossing is the bigger stride, because amplitude follows speed. */
    CHECK(fast.amp > slow.amp, "a scramble swings wider than a drift");

    /* HE HAS TO COME HOME, and the owner is the one who found this: "if we're static and not
       moving very fast or kind of just sitting there, the legs need to be back in the neutral
       position." Two separate failures, so two separate checks.

       A CRAWL IS NOT A WALK. `s_lean` is smoothed and integer, so it converges by ever-smaller
       steps and the accelerometer nudges it a pixel at rest — a trickle that, without a floor,
       is indistinguishable from a very slow walk and leaves the legs parked mid-stride
       forever. */
    rig_walk_t crawl = {0};
    rig_pose_t c = base;
    for (int i = 0; i < 200; i++) {
        c = base;
        rig_walk(&crawl, 0.4f, &c);
    }
    CHECK(c.leg_l == base.leg_l && c.leg_r == base.leg_r, "a crawl leaves the legs standing");
    CHECK(crawl.phase == 0.0f, "and does not creep the stride along");

    /* AND STOPPING PUTS THEM BACK, promptly. The legs are neutral once the amplitude is zero,
       so this is really a check on how long that takes: the release used to be slow enough
       that a pet set down on a shelf stood there with one leg out. Half a second at 25 fps. */
    rig_walk_t stopping = {0};
    rig_pose_t d = base;
    for (int i = 0; i < 30; i++) rig_walk(&stopping, 5.0f, &d);
    CHECK(stopping.amp > 0.5f, "walking first, or the next check proves nothing");
    for (int i = 0; i < 15; i++) {
        d = base;
        rig_walk(&stopping, 0.0f, &d);
    }
    CHECK(d.leg_l == base.leg_l && d.leg_r == base.leg_r,
          "and about half a second after stopping he is standing again");
    CHECK(d.step == base.step, "with both feet down");

    /* The phase must not grow without bound: a panel left tilting accumulates travel forever,
       and a float large enough that one frame's addition rounds away stops the legs dead. */
    rig_walk_t forever = {0};
    q = base;
    for (int i = 0; i < 5000; i++) rig_walk(&forever, 7.0f, &q);
    CHECK(forever.phase <= 2.0f * (float)M_PI + 0.001f, "the phase wraps rather than drifting");
    CHECK(forever.phase >= 0.0f, "and stays positive");
}

static void test_the_mouth_moves_only_while_talking(void)
{
    /* The owner, after the first real conversation: "we should make an animation of the robot
       talking as it talks."

       TWO PROPERTIES, and the second is the one that catches a careless channel. The mouth has
       to actually change the drawn face — a `talk` field nothing reads would pass any test
       that only checked it compiles. And at talk 0 the face must be EXACTLY what it was
       before this existed, because a channel that leaks at rest changes every frame the pet
       has ever drawn. Both forms: the ostrich opens a beak, the robot opens a mouth, and a
       change that reaches only one of them is half a feature. */
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        CHECK(st.talk == 0.0f, "a resting pet is not talking");
        face_draw(fb, 0, &st);
        uint16_t *shut = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
        CHECK(shut != NULL, "scratch frame allocated");
        memcpy(shut, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));

        st.talk = 1.0f;
        face_draw(fb, 0, &st);
        long moved = 0;
        for (long i = 0; i < (long)FACE_W * FACE_H; i++) {
            if (fb[i] != shut[i]) moved++;
        }
        /* 500, NOT 80, AND THE FLOOR IS THE POINT. The first version of this asserted 80 px
           and passed happily on a mouth the owner could not see moving from across the room:
           *"definitely not big enough or obvious enough."* A test whose threshold sits below
           the smallest thing a person would accept is not testing the thing it is named for.
           Measured after widening: 721 px on the ostrich, 838 on the robot — so 500 catches a
           regression toward subtle while leaving room to restyle. */
        CHECK(moved > 500, "an open mouth is visibly different from a shut one");

        /* And it is the MOUTH that moved, not the whole figure: the change sits in the head,
           which is the top half. A `talk` wired to the wrong offset would still differ. */
        long high = 0;
        for (int y = 0; y < FACE_H / 2; y++) {
            for (int x = 0; x < FACE_W; x++) {
                if (fb[y * FACE_W + x] != shut[y * FACE_W + x]) high++;
            }
        }
        CHECK(high * 10 >= moved * 9, "and the change is on the face, not the feet");

        st.talk = 0.0f;
        face_draw(fb, 0, &st);
        long leaked = 0;
        for (long i = 0; i < (long)FACE_W * FACE_H; i++) {
            if (fb[i] != shut[i]) leaked++;
        }
        CHECK(leaked == 0, "and a shut mouth draws exactly what it always did");
        free(shut);
    }
}

static void test_the_case_geometry_is_the_case(void)
{
    /* §10.4bx: the enclosure rounds the display into a squircle, so a pixel can be drawn
       perfectly and still be behind plastic. `frontend/src/pet/scale.ts` has masked the PWA
       preview to that shape since day one; the firmware did not, and the microphone-open dot
       spent its whole life hidden in the bottom-left corner as a result.

       THE DOT IS GONE NOW — the owner had it removed (0.2.66) — but the geometry is not, and
       it is what keeps the version label and anything drawn next to it out of the corners. So
       this pins `face_inside_case` itself: a predicate that returned true everywhere would
       have passed the old test just as happily, and would have been the more dangerous bug. */
    CHECK(!face_inside_case(0, 0, FACE_W, FACE_H), "the corner pixel is behind the case");
    CHECK(!face_inside_case(FACE_W - 1, 0, FACE_W, FACE_H), "and the opposite top one");
    CHECK(!face_inside_case(0, FACE_H - 1, FACE_W, FACE_H), "and both bottom ones");
    CHECK(!face_inside_case(FACE_W - 1, FACE_H - 1, FACE_W, FACE_H), "including that one");
    CHECK(!face_inside_case(10, FACE_H - 15, FACE_W, FACE_H),
          "and where the microphone dot used to sit, which is how this was found");
    CHECK(face_inside_case(FACE_W / 2, 0, FACE_W, FACE_H), "the top edge's middle is visible");
    CHECK(face_inside_case(0, FACE_H / 2, FACE_W, FACE_H), "so is the left edge's");
    CHECK(face_inside_case(FACE_W / 2, FACE_H / 2, FACE_W, FACE_H), "and the centre");
    CHECK(!face_inside_case(-1, 10, FACE_W, FACE_H), "off the panel is not on the panel");
    CHECK(!face_inside_case(10, FACE_H, FACE_W, FACE_H), "in either direction");

    /* The corner is a quarter circle, not a diagonal cut: a point on the arc is in, one just
       outside it is out, and a predicate that got the sense backwards fails both. */
    const int r = FACE_CASE_CORNER_R;
    CHECK(face_inside_case(r, r, FACE_W, FACE_H), "the arc's own centre is inside");
    CHECK(face_inside_case(r - (r * 70) / 100, r - (r * 70) / 100, FACE_W, FACE_H),
          "and a point just inside the arc");
    CHECK(!face_inside_case(r - (r * 72) / 100, r - (r * 72) / 100, FACE_W, FACE_H),
          "but not one just outside it");
}

static void test_the_caption_does_not_black_out_the_pet(void)
{
    /* THE TICKER USED TO CLEAR A FULL-WIDTH BLACK STRIP before drawing, and the reason was
       real — the ostrich's feet reach y=435 while the ticker runs at 432, so "PLAY PEEKABOO"
       ran straight through its toes and the bar was what made the words legible.

       The owner: "the text scrolling on the bottom ... the black in. It should be
       transparent." On an AMOLED a cleared row is OFF, so that bar was not a tint over the
       pet, it was a hard-edged hole punched through it.

       The legibility now comes from a halo on the glyphs instead. What that has to mean,
       measurably, is: the figure's pixels in the ticker's band SURVIVE the caption being
       drawn over them. Measured at 330 lit without a caption and 359 with one — the feet
       still there, the letters added. Under the old strip it was the letters alone. */
    const int SCALE = 2, MARGIN = 8, ROW_H = 7 * SCALE;
    const int y = FACE_H - MARGIN - ROW_H;

    face_state_t st;
    face_rest(&st);
    st.form = FORM_OSTRICH;
    face_draw(fb, 0, &st);
    long bare = 0;
    for (int r = y - 3; r < y + ROW_H + 3 && r < FACE_H; r++) {
        for (int c = 0; c < FACE_W; c++) {
            if (r >= 0 && fb[r * FACE_W + c]) bare++;
        }
    }
    CHECK(bare > 100, "the figure really is in the ticker's band, or this proves nothing");

    caption_t cap;
    caption_reset(&cap);
    caption_say(&cap, "play peekaboo");
    for (int i = 0; i < 30; i++) caption_tick(&cap, (uint32_t)(i * 40), FACE_W);
    face_draw(fb, 0, &st);
    caption_draw(&cap, fb, FACE_W, FACE_H, 0xFFFF);
    long over = 0;
    for (int r = y - 3; r < y + ROW_H + 3 && r < FACE_H; r++) {
        for (int c = 0; c < FACE_W; c++) {
            if (r >= 0 && fb[r * FACE_W + c]) over++;
        }
    }
    /* The halo erodes a few of the figure's own pixels where a letter sits on a toe, which
       is the point of it; wholesale erasure is what this forbids. */
    CHECK(over * 10 >= bare * 9, "the pet survives the caption drawn over it");
}

static void test_peekaboo_covers_the_eyes(void)
{
    /* `hide` is peekaboo, and peekaboo that does not hide the eyes is the shipped dud this
       replaces — "arms up beside the head". Measured before the fix: the robot's hands hid
       35% of the eye white and the ostrich's wing 13%. The only acceptable number is all of
       it, on BOTH forms. */
    const uint16_t white = rgb565(0xF6, 0xF9, 0xFC);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        face_draw(fb, 0, &st);
        CHECK(count_colour(white) > 500, "the form shows its eye whites at rest");

        rig_for(ACT_HIDE, 0.45f, 1.0f, 0, &st.rig);
        rig_figure(ACT_HIDE, 0.45f, 1.0f, 0, 0.0f, &st.fig);
        face_draw(fb, 0, &st);
        CHECK(count_colour(white) == 0, "mid-hide, no eye white is left showing");
    }
}

static void test_the_blush_lands_on_the_face(void)
{
    /* Drawn in the wrong ORDER it vanishes; drawn at the wrong ANCHOR it lands on the chest.
       Both happened. So: the pink must survive the frame, and it must sit inside the head. */
    const uint16_t pink = rgb565(0xFF, 0x7A, 0x9C);
    const uint16_t white = rgb565(0xF6, 0xF9, 0xFC);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        face_draw(fb, 0, &st);
        CHECK(count_colour(pink) == 0, "nothing is pink at rest");

        /* Where the eyes are, so "on the face" can be asserted without hardcoding geometry
           that belongs to the renderer. */
        int eye_lo = FACE_H, eye_hi = -1;
        for (int y = 0; y < FACE_H; y++) {
            for (int x = 0; x < FACE_W; x++) {
                if (fb[y * FACE_W + x] != white) continue;
                if (y < eye_lo) eye_lo = y;
                if (y > eye_hi) eye_hi = y;
            }
        }

        rig_for(ACT_BLUSH, 0.5f, 1.0f, 0, &st.rig);
        rig_figure(ACT_BLUSH, 0.5f, 1.0f, 0, 0.0f, &st.fig);
        CHECK(st.fig.extra == EXTRA_BLUSH, "blush asks for the cheeks");
        face_draw(fb, 0, &st);
        CHECK(count_colour(pink) > 900, "the cheeks are actually on the glass");

        int lo = FACE_H, hi = -1;
        for (int y = 0; y < FACE_H; y++) {
            for (int x = 0; x < FACE_W; x++) {
                if (fb[y * FACE_W + x] != pink) continue;
                if (y < lo) lo = y;
                if (y > hi) hi = y;
            }
        }
        /* Cheeks: below the top of the eyes and not far below their bottom. The robot's old
           anchor put the ostrich's gag puff 90 px adrift on the chest; this is the check that
           would have said so. */
        CHECK(lo > eye_lo && hi < eye_hi + 70, "the cheeks are on the face, not the body");
    }
}

static void test_the_gag_puff_shows_on_both_forms(void)
{
    /* The puff is the whole fart gag; `EXTRA_PUFF` anchored off the HEAD put it in the middle
       of the ostrich's chest. Its colour is unique to it, so it can simply be counted. */
    const uint16_t puff = rgb565(0x8C, 0x9A, 0x8C);
    for (int f = 0; f < FORM_COUNT; f++) {
        face_state_t st;
        face_rest(&st);
        st.form = (face_form_t)f;
        face_draw(fb, 0, &st);
        CHECK(count_colour(puff) == 0, "no cloud at rest");

        rig_for(ACT_FART, 0.4f, 1.0f, 0, &st.rig);
        rig_figure(ACT_FART, 0.4f, 1.0f, 0, 0.0f, &st.fig);
        CHECK(st.fig.extra == EXTRA_PUFF, "the gag's hold carries the puff");
        face_draw(fb, 0, &st);
        CHECK(count_colour(puff) > 900, "the cloud clears the figure drawn over it");
    }
}

static void test_blink_is_a_line_not_a_hole(void)
{
    /* "A blink drawn as nothing reads as the face breaking for a frame; a line reads as a
       blink." Two properties say that precisely: the whites of the eyes go away, and NOTHING
       ELSE ON THE FIGURE MOVES — a blink that shifted the silhouette would be the face
       breaking, whatever it drew in the eye. */
    const uint16_t white = rgb565(0xF6, 0xF9, 0xFC);
    uint16_t *shut = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(shut != NULL, "scratch frame allocated");

    face_state_t st;
    face_rest(&st);
    face_draw(fb, 0, &st);
    const long open_white = count_colour(white);
    const long open_lit = non_black();
    int ox0, ox1, oy0, oy1;
    bbox(&ox0, &ox1, &oy0, &oy1);
    CHECK(open_white > 500, "an open eye shows its white");

    st.open = 0.0f;
    face_draw(fb, 0, &st);
    memcpy(shut, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(count_colour(white) == 0, "a shut eye shows no white");
    /* The BOUNDING BOX, not the lit count. Lids are drawn black inside the eye — the same as
       the web renderer's `#000` fills — and black is the field colour, so a happy face's
       cheek-raise punches "unlit" pixels into the head and a shut eye covers them. Counting
       lit pixels therefore says a blink makes the robot BIGGER, which is an artefact of the
       probe rather than anything on the glass. The figure's extent is what must not move. */
    int bx0, bx1, by0, by1;
    bbox(&bx0, &bx1, &by0, &by1);
    CHECK(bx0 == ox0 && bx1 == ox1 && by0 == oy0 && by1 == oy1,
          "a blink does not change the figure's extent");
    (void)open_lit;

    /* And every changed pixel is in the eyes, not scattered across the robot. */
    face_draw(fb, 0, &st);
    st.open = 1.0f;
    face_draw(fb, 0, &st);
    int y_lo = FACE_H, y_hi = -1;
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W; x++) {
            if (fb[y * FACE_W + x] != shut[y * FACE_W + x]) {
                if (y < y_lo) y_lo = y;
                if (y > y_hi) y_hi = y;
            }
        }
    }
    CHECK(y_hi >= y_lo, "the blink changes something");
    CHECK(y_hi - y_lo < 80, "the blink is confined to the eyes");
    free(shut);
}

/* ---- zones ------------------------------------------------------------------------ */

/* The figure's geometry, as face.c lays it out: origin at (W/2, H*0.545). Written out rather
   than imported because a test that shares the constant under test only proves the constant
   equals itself; these are the coordinates a finger actually lands on. */
#define FIG_X (FACE_W / 2)
#define FIG_Y 244

static void test_zones_hit_the_right_parts(void)
{
    CHECK(face_zone(FORM_ROBOT, FIG_X, FIG_Y - 96, false, 0) == ZONE_HEAD, "the head is the head");
    CHECK(face_zone(FORM_ROBOT, FIG_X, FIG_Y - 96 - 110, false, 0) == ZONE_HEAD, "the antenna is his too");
    CHECK(face_zone(FORM_ROBOT, FIG_X, FIG_Y + 36, false, 0) == ZONE_BODY, "the belly is the body");
    CHECK(face_zone(FORM_ROBOT, FIG_X + 86, FIG_Y + 36, false, 0) == ZONE_ARM, "out to the side is an arm");
    CHECK(face_zone(FORM_ROBOT, FIG_X - 86, FIG_Y + 36, false, 0) == ZONE_ARM, "both arms");
    CHECK(face_zone(FORM_ROBOT, FIG_X, FIG_Y + 146, false, 0) == ZONE_LEG, "below the hips is a leg");
    CHECK(face_zone(FORM_ROBOT, 4, 4, false, 0) == ZONE_NONE, "the corner is background");
    CHECK(face_zone(FORM_ROBOT, FACE_W - 4, FACE_H - 4, false, 0) == ZONE_NONE, "so is the far corner");
}

static void test_zones_follow_the_flip(void)
{
    /* A tap on his head is his head whichever way up the panel is. Getting this wrong makes
       the zones feel random exactly when a child is holding the thing any which way. */
    for (int f = 0; f < FORM_COUNT; f++) {
        const face_form_t form = (face_form_t)f;
        for (int y = 0; y < FACE_H; y += 7) {
            for (int x = 0; x < FACE_W; x += 7) {
                const face_zone_t up = face_zone(form, x, y, false, 0);
                const face_zone_t flipped =
                    face_zone(form, FACE_W - 1 - x, FACE_H - 1 - y, true, 0);
                CHECK(up == flipped, "zones follow the 180 degree flip, in every form");
            }
        }
    }
}

static void test_zones_follow_the_lean(void)
{
    /* He slides downhill as the panel tilts; his hitboxes go with him. */
    const int lean = 40;
    CHECK(face_zone(FORM_ROBOT, FIG_X + lean, FIG_Y + 36, false, lean) == ZONE_BODY,
          "the belly moves with the lean");
    CHECK(face_zone(FORM_ROBOT, FIG_X, FIG_Y + 36, false, lean) == ZONE_BODY,
          "and is still wide enough to hit at centre");
}

static void test_every_zone_is_reachable(void)
{
    /* A zone nothing can hit is a pool that never plays. */
    for (int f = 0; f < FORM_COUNT; f++) {
        const face_form_t form = (face_form_t)f;
        int seen[8];
        memset(seen, 0, sizeof(seen));
        for (int y = 0; y < FACE_H; y++)
            for (int x = 0; x < FACE_W; x++) seen[face_zone(form, x, y, false, 0)] = 1;
        CHECK(seen[ZONE_HEAD] && seen[ZONE_BODY] && seen[ZONE_ARM] && seen[ZONE_LEG],
              "every part of every form can be tapped");
        CHECK(seen[ZONE_NONE], "and so can the background");
    }
}

static void test_every_pool_answers(void)
{
    /* Same contract as the poke pool, for all of them: never silent, and never a pool of one.
       A belly poke that always farts stops being funny on the third try. */
    for (int p = 0; p < POOL_COUNT; p++) {
        pool_memory_t mem;
        variants_reset(&mem);
        int seen[ACT_COUNT];
        memset(seen, 0, sizeof(seen));
        for (int i = 0; i < 300; i++) {
            const int a = variants_pick((pool_t)p, &mem, (uint32_t)(i * 60000),
                                        (uint32_t)(i * 1103515245u + 12345u));
            CHECK(a > ACT_NONE && a < ACT_COUNT, "every pool returns a real action");
            seen[a] = 1;
        }
        int n = 0;
        for (int i = 0; i < ACT_COUNT; i++) n += seen[i];
        CHECK(n >= 4, "every pool spreads over several variants");
    }
}

/* ---- calibration ------------------------------------------------------------------- */

/* The fault the owner actually reported: the middle reads true and the outer band is pulled
   in toward the centre. Modelled here as a cubic ease that is the identity at the centre and
   compresses increasingly toward both edges — sensed = f(true). Calibration must invert it. */
static int16_t squash(int v, int span, float k)
{
    const float c = (float)(span - 1) * 0.5f;
    const float t = ((float)v - c) / c; /* -1 .. +1 */
    const float s = t * (1.0f - k * (1.0f - t * t) * 0.0f) - k * t * t * t;
    float out = c + s * c;
    if (out < 0.0f) out = 0.0f;
    if (out > (float)(span - 1)) out = (float)(span - 1);
    return (int16_t)(out + 0.5f);
}

static void fill_grid(int16_t mx[CAL_KNOTS][CAL_KNOTS], int16_t my[CAL_KNOTS][CAL_KNOTS],
                      float k)
{
    for (int j = 0; j < CAL_KNOTS; j++) {
        for (int i = 0; i < CAL_KNOTS; i++) {
            mx[j][i] = squash(calib_target_x(i), FACE_W, k);
            my[j][i] = squash(calib_target_y(j), FACE_H, k);
        }
    }
}

static void test_samples_need_agreement_not_just_count(void)
{
    cal_samples_t s;
    calib_sample_reset(&s);
    calib_sample_add(&s, 100, 200);
    CHECK(!calib_sample_settled(&s), "one tap is never a measurement");
    calib_sample_add(&s, 102, 201);
    CHECK(!calib_sample_settled(&s), "nor are two");
    calib_sample_add(&s, 101, 199);
    CHECK(calib_sample_settled(&s), "three that agree settle");

    /* The owner's actual complaint: the contact patch moves the reading. A run that is
       merely NUMEROUS but scattered must not be accepted. */
    calib_sample_reset(&s);
    calib_sample_add(&s, 100, 200);
    calib_sample_add(&s, 100 + CAL_SPREAD_MAX + 6, 200);
    calib_sample_add(&s, 100, 200);
    CHECK(!calib_sample_settled(&s), "three that disagree do not settle");
}

static void test_samples_use_the_median_not_the_mean(void)
{
    /* One slip with the side of a finger drags a mean and cannot move a median. */
    cal_samples_t s;
    calib_sample_reset(&s);
    calib_sample_add(&s, 100, 300);
    calib_sample_add(&s, 104, 302);
    calib_sample_add(&s, 102, 301);
    calib_sample_add(&s, 260, 40); /* the slip */
    int16_t x = 0, y = 0;
    calib_sample_result(&s, &x, &y);
    CHECK(x >= 100 && x <= 104, "a wild sample does not move the x result");
    CHECK(y >= 300 && y <= 302, "nor the y result");
    CHECK(!calib_sample_settled(&s), "and it keeps the target unsettled");
}

static void test_samples_recover_from_a_bad_start(void)
{
    /* A target the owner kept tapping until it felt right is judged on the taps that felt
       right: the buffer keeps the most recent CAL_SAMPLES_MAX. */
    cal_samples_t s;
    calib_sample_reset(&s);
    for (int i = 0; i < 4; i++) calib_sample_add(&s, 40 + i * 30, 40 + i * 30);
    CHECK(!calib_sample_settled(&s), "a scattered start does not settle");
    for (int i = 0; i < CAL_SAMPLES_MAX; i++) calib_sample_add(&s, 200 + (i % 2), 300);
    CHECK(calib_sample_settled(&s), "a run that settles, settles");
    int16_t x = 0;
    calib_sample_result(&s, &x, NULL);
    CHECK(x >= 200 && x <= 201, "and reports where it settled");
}

static void test_samples_always_yield_something(void)
{
    /* A target that will not settle must not trap the owner on it. Past the cap the routine
       accepts the median anyway, so the result has to be defined for any n. */
    cal_samples_t s;
    calib_sample_reset(&s);
    for (int i = 0; i < CAL_SAMPLES_MAX + 4; i++) calib_sample_add(&s, 10 + i * 40, 500 - i * 30);
    CHECK(s.n == CAL_SAMPLES_MAX, "the buffer is bounded");
    int16_t x = -1, y = -1;
    calib_sample_result(&s, &x, &y);
    CHECK(x >= 0 && y >= 0, "a capped-out target still yields its best estimate");
    CHECK(calib_sample_spread(&s) > CAL_SPREAD_MAX, "and is honest that it never agreed");
}

/* One trial: build a grid either from single taps or from medians of agreeing taps, on a
   panel with both edge skew and per-tap contact noise, and return the total residual. */
static long noisy_trial(uint32_t *rnd, float k, int samples)
{
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    for (int j = 0; j < CAL_KNOTS; j++) {
        for (int i = 0; i < CAL_KNOTS; i++) {
            const int tx = calib_target_x(i), ty = calib_target_y(j);
            cal_samples_t s;
            calib_sample_reset(&s);
            for (int t = 0; t < samples; t++) {
                *rnd = *rnd * 1103515245u + 12345u;
                const int nx = (int)((*rnd >> 16) % 19u) - 9;
                *rnd = *rnd * 1103515245u + 12345u;
                const int ny = (int)((*rnd >> 16) % 19u) - 9;
                calib_sample_add(&s, squash(tx, FACE_W, k) + nx, squash(ty, FACE_H, k) + ny);
            }
            calib_sample_result(&s, &mx[j][i], &my[j][i]);
        }
    }
    calib_t c;
    if (!calib_build(mx, my, &c)) return -1;
    long err = 0;
    for (int tx = 8; tx < FACE_W - 8; tx++) {
        const int raw = squash(tx, FACE_W, k);
        int a = 0;
        calib_apply(&c, raw, 0, &a, NULL);
        err += a > tx ? a - tx : tx - a;
    }
    return err;
}

static void test_samples_beat_single_taps_on_a_noisy_panel(void)
{
    /* THE WHOLE POINT, end to end — and stated as a claim about MANY runs, because it is one.
       The median of three taps has roughly 70% of the noise of one, so a single seeded trial
       can go either way and asserting on one would be measuring the seed. */
    const float k = 0.18f;
    uint32_t r1 = 12345u, r3 = 12345u;
    long tot1 = 0, tot3 = 0;
    int wins = 0, trials = 0;
    for (int t = 0; t < 200; t++) {
        const long e1 = noisy_trial(&r1, k, 1);
        const long e3 = noisy_trial(&r3, k, CAL_SAMPLES_MIN);
        if (e1 < 0 || e3 < 0) continue; /* a noisy single-tap grid can fold; that is its own cost */
        tot1 += e1;
        tot3 += e3;
        if (e3 < e1) wins++;
        trials++;
    }
    CHECK(trials > 150, "most trials produced usable grids");
    CHECK(tot3 < tot1, "medians of agreeing taps beat single taps overall");
    CHECK(wins * 2 > trials, "and win the majority of individual runs");
}

/* Occasional gross misses, which is what the owner actually described: most taps tight, and
   one in six landing well off because of how much fingertip went down. Uniform jitter is the
   wrong model — against THAT, extra samples barely help, because the residual is dominated by
   the piecewise-linear model's own error rather than by noise. The tail is the whole story. */
static int slip_noise(uint32_t *r)
{
    *r = *r * 1103515245u + 12345u;
    if (((*r >> 16) % 6u) == 0) {
        *r = *r * 1103515245u + 12345u;
        return (int)((*r >> 16) % 81u) - 40;
    }
    *r = *r * 1103515245u + 12345u;
    return (int)((*r >> 16) % 7u) - 3;
}

static long slip_trial(uint32_t *r, float k, bool adaptive)
{
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    for (int j = 0; j < CAL_KNOTS; j++) {
        for (int i = 0; i < CAL_KNOTS; i++) {
            const int tx = calib_target_x(i), ty = calib_target_y(j);
            cal_samples_t s;
            calib_sample_reset(&s);
            int guard = 0;
            do {
                calib_sample_add(&s, squash(tx, FACE_W, k) + slip_noise(r),
                                 squash(ty, FACE_H, k) + slip_noise(r));
                guard++;
            } while (adaptive && !calib_sample_settled(&s) && guard < CAL_SAMPLES_MAX);
            calib_sample_result(&s, &mx[j][i], &my[j][i]);
        }
    }
    calib_t c;
    if (!calib_build(mx, my, &c)) return -1;
    long worst = 0;
    for (int tx = 8; tx < FACE_W - 8; tx++) {
        const int raw = squash(tx, FACE_W, k);
        int a = 0;
        calib_apply(&c, raw, 0, &a, NULL);
        const long d = a > tx ? a - tx : tx - a;
        if (d > worst) worst = d;
    }
    return worst;
}

static void test_agreement_removes_the_bad_tail(void)
{
    /* THE CLAIM THAT JUSTIFIES THE EXTRA TAPS, and it is about the tail, not the mean: a
       single tap per target leaves a real chance of a calibration that is WORSE than none in
       places, and requiring agreement removes it. */
    uint32_t r1 = 777u, r2 = 777u;
    int bad_single = 0, bad_adaptive = 0, runs = 0;
    long worst_single = 0, worst_adaptive = 0;
    for (int t = 0; t < 300; t++) {
        const long a = slip_trial(&r1, 0.18f, false);
        const long b = slip_trial(&r2, 0.18f, true);
        if (a < 0 || b < 0) continue;
        if (a > 15) bad_single++;
        if (b > 15) bad_adaptive++;
        if (a > worst_single) worst_single = a;
        if (b > worst_adaptive) worst_adaptive = b;
        runs++;
    }
    CHECK(runs > 250, "most trials produced usable grids");
    CHECK(bad_single > runs / 10, "single taps really do go badly wrong sometimes");
    CHECK(bad_adaptive == 0, "requiring agreement removes the bad tail entirely");
    CHECK(worst_adaptive * 2 < worst_single, "and halves the worst case");
}

static void test_calib_identity_until_built(void)
{
    /* An uncalibrated panel must behave EXACTLY as it did before this file existed. */
    int sx = -1, sy = -1;
    calib_apply(NULL, 123, 231, &sx, &sy);
    CHECK(sx == 123 && sy == 231, "no calibration is the identity");
    calib_t c;
    memset(&c, 0, sizeof(c));
    calib_apply(&c, 40, 400, &sx, &sy);
    CHECK(sx == 40 && sy == 400, "an invalid calibration is the identity");
}

static void test_calib_exact_at_the_knots(void)
{
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    fill_grid(mx, my, 0.18f);
    calib_t c;
    CHECK(calib_build(mx, my, &c), "the grid builds");
    for (int i = 0; i < CAL_KNOTS; i++) {
        int sx = 0, sy = 0;
        calib_apply(&c, c.raw_x[i], c.raw_y[i], &sx, &sy);
        CHECK(sx == calib_target_x(i), "a knot maps to its own target in x");
        CHECK(sy == calib_target_y(i), "a knot maps to its own target in y");
    }
}

static void test_calib_corrects_the_edges(void)
{
    /* The point of the whole exercise: error near the bezel must come DOWN, and the centre
       must not be made worse in the process. */
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    calib_t c;

    /* Swept across three distortion strengths rather than fitted to one. The real panel's
       curve is unknown, and a threshold tuned to the single model this test invented would
       measure the test rather than the code. */
    for (int s = 0; s < 3; s++) {
        const float k = 0.10f + 0.09f * (float)s;
        fill_grid(mx, my, k);
        CHECK(calib_build(mx, my, &c), "the grid builds at every strength");
        int worst_before = 0, worst_after = 0;
        for (int tx = 8; tx < FACE_W - 8; tx++) {
            const int raw = squash(tx, FACE_W, k);
            int sx = 0;
            calib_apply(&c, raw, 0, &sx, NULL);
            const int before = raw > tx ? raw - tx : tx - raw;
            const int after = sx > tx ? sx - tx : tx - sx;
            if (before > worst_before) worst_before = before;
            if (after > worst_after) worst_after = after;
        }
        CHECK(worst_before > 12, "the simulated panel really is skewed");
        CHECK(worst_after * 3 < worst_before, "calibration removes most of the error");
        CHECK(worst_after < 15, "and what is left is well inside a fingertip");
    }
}

static void test_calib_extends_past_the_outer_targets(void)
{
    /* The outer 12% lies beyond the outermost target — a target on the bezel cannot be
       tapped — so that band is extrapolated. Clamping there would flatten exactly the region
       the owner reported as wrong. */
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    fill_grid(mx, my, 0.18f);
    calib_t c;
    CHECK(calib_build(mx, my, &c), "the grid builds");

    int a = 0, b = 0;
    calib_apply(&c, c.raw_x[0] - 30, 0, &a, NULL);
    calib_apply(&c, c.raw_x[0] - 10, 0, &b, NULL);
    CHECK(a < b, "readings outside the first knot still separate");
    CHECK(a >= 0, "and stay on the panel");
    calib_apply(&c, c.raw_x[CAL_KNOTS - 1] + 400, 0, &a, NULL);
    CHECK(a <= FACE_W - 1, "a wild reading is clamped to the panel");
}

static void test_calib_is_monotone_everywhere(void)
{
    /* A map that folds puts two places on the panel at one coordinate, and the only way to
       undo it is the touchscreen it just broke. */
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    fill_grid(mx, my, 0.18f);
    calib_t c;
    CHECK(calib_build(mx, my, &c), "the grid builds");
    int prev = -1;
    for (int v = -50; v < FACE_W + 50; v++) {
        int sx = 0;
        calib_apply(&c, v, 0, &sx, NULL);
        CHECK(sx >= prev, "the x map never goes backwards");
        prev = sx;
    }
}

static void test_calib_rejects_a_folded_grid(void)
{
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    fill_grid(mx, my, 0.18f);
    /* One column tapped out of order — a slip, or a child helping. */
    for (int j = 0; j < CAL_KNOTS; j++) mx[j][2] = mx[j][0];
    calib_t c;
    CHECK(!calib_build(mx, my, &c), "a non-monotone grid is refused");
}

static void test_calib_round_trips_through_nvs(void)
{
    int16_t mx[CAL_KNOTS][CAL_KNOTS], my[CAL_KNOTS][CAL_KNOTS];
    fill_grid(mx, my, 0.18f);
    calib_t c, back;
    CHECK(calib_build(mx, my, &c), "the grid builds");
    uint8_t blob[CAL_BLOB_BYTES];
    CHECK(calib_save(&c, blob, sizeof(blob)) == CAL_BLOB_BYTES, "it serialises");
    CHECK(calib_load(blob, CAL_BLOB_BYTES, &back), "and loads");
    CHECK(memcmp(&c, &back, sizeof(c)) == 0, "unchanged by the round trip");

    CHECK(!calib_load(blob, CAL_BLOB_BYTES - 1, &back), "a short blob is refused");
    uint8_t bad[CAL_BLOB_BYTES];
    memcpy(bad, blob, sizeof(bad));
    bad[0] ^= 0xFF;
    CHECK(!calib_load(bad, sizeof(bad), &back), "a blob without the magic is refused");
    memcpy(bad, blob, sizeof(bad));
    bad[2] = 0x7F;
    bad[3] = 0x7F; /* first x knot enormous -> not ascending */
    CHECK(!calib_load(bad, sizeof(bad), &back), "a folded stored map is refused on load");
}

/* ---- gesture ---------------------------------------------------------------------- */

#define DT 40 /* the render loop's poll interval */

/* Drive the gesture for `ms` with the finger up, returning true if it ever fired (it must
   not). */
static gesture_action_t idle_for(gesture_t *g, int ms)
{
    gesture_action_t fired = GESTURE_NONE;
    for (int t = 0; t < ms; t += DT) {
        const gesture_action_t a = gesture_poll(g, false, false, DT);
        if (a != GESTURE_NONE) fired = a;
    }
    return fired;
}

/* One press of `ms`, edge on the first frame. */
static gesture_action_t press_for(gesture_t *g, int ms)
{
    gesture_action_t fired = gesture_poll(g, true, true, DT);
    for (int t = DT; t < ms; t += DT) {
        const gesture_action_t a = gesture_poll(g, false, true, DT);
        if (a != GESTURE_NONE) fired = a;
    }
    const gesture_action_t r = gesture_poll(g, false, false, DT); /* the release frame */
    return r != GESTURE_NONE ? r : fired;
}

static gesture_action_t do_sequence_n(gesture_t *g, int taps, int gap_ms, int hold_ms)
{
    gesture_action_t fired = GESTURE_NONE;
    for (int i = 0; i < taps; i++) {
        press_for(g, 120);
        idle_for(g, gap_ms);
    }
    gesture_poll(g, true, true, DT);
    for (int t = DT; t < hold_ms; t += DT) {
        const gesture_action_t a = gesture_poll(g, false, true, DT);
        if (a != GESTURE_NONE) fired = a;
    }
    return fired;
}

static gesture_action_t do_sequence(gesture_t *g, int gap_ms, int hold_ms)
{
    return do_sequence_n(g, GESTURE_TAPS_REBOOT, gap_ms, hold_ms);
}

static void test_gesture_happy_path(void)
{
    gesture_t g;
    gesture_reset(&g);
    CHECK(do_sequence(&g, 200, GESTURE_HOLD_MS + 200) == GESTURE_REBOOT,
          "the reboot count then a hold reboots");
}

static void test_gesture_hold_alone_does_nothing(void)
{
    /* The old gesture. It must no longer be enough on its own, or nothing has changed. */
    gesture_t g;
    gesture_reset(&g);
    gesture_action_t fired = gesture_poll(&g, true, true, DT);
    for (int t = DT; t < 20000; t += DT) {
        const gesture_action_t a = gesture_poll(&g, false, true, DT);
        if (a != GESTURE_NONE) fired = a;
    }
    CHECK(fired == GESTURE_NONE, "a long hold with no taps never reboots");
    CHECK(gesture_cue(&g) == 0.0f, "and it draws no cue");
}

static void test_gesture_slow_taps_do_not_count(void)
{
    /* "Within half a second of each other." A lazy rhythm is a new attempt, not a failure. */
    gesture_t g;
    gesture_reset(&g);
    CHECK(do_sequence(&g, GESTURE_GAP_MS + 200, GESTURE_HOLD_MS + 200) == GESTURE_NONE,
          "taps spaced too far apart never arm the hold");
}

static void test_gesture_long_taps_do_not_count(void)
{
    /* Mashing produces presses of every length; only SHORT ones are part of the sequence. */
    gesture_t g;
    gesture_reset(&g);
    gesture_action_t fired = GESTURE_NONE;
    for (int i = 0; i < GESTURE_TAPS_REBOOT; i++) {
        press_for(&g, GESTURE_TAP_MAX_MS + 200);
        idle_for(&g, 200);
    }
    gesture_poll(&g, true, true, DT);
    for (int t = DT; t < GESTURE_HOLD_MS + 200; t += DT) {
        const gesture_action_t a = gesture_poll(&g, false, true, DT);
        if (a != GESTURE_NONE) fired = a;
    }
    CHECK(fired == GESTURE_NONE, "slow presses do not count as taps");
}

static void test_gesture_release_abandons(void)
{
    /* Letting go mid-hold must abandon the WHOLE sequence. Leaving the panel one press from
       rebooting, indefinitely, is exactly the accident this change exists to stop. */
    gesture_t g;
    gesture_reset(&g);
    for (int i = 0; i < GESTURE_TAPS_REBOOT; i++) {
        press_for(&g, 120);
        idle_for(&g, 200);
    }
    gesture_action_t fired = gesture_poll(&g, true, true, DT);
    for (int t = DT; t < GESTURE_HOLD_MS / 2; t += DT) {
        const gesture_action_t a = gesture_poll(&g, false, true, DT);
        if (a != GESTURE_NONE) fired = a;
    }
    const gesture_action_t rel = gesture_poll(&g, false, false, DT); /* let go */
    CHECK(fired == GESTURE_NONE && rel == GESTURE_NONE, "an abandoned hold does not reboot");
    CHECK(g.taps == 0, "an abandoned hold clears the taps");
    /* And a fresh press right afterwards is just a tap. */
    fired = gesture_poll(&g, true, true, DT);
    for (int t = DT; t < GESTURE_HOLD_MS + 200; t += DT) {
        const gesture_action_t a = gesture_poll(&g, false, true, DT);
        if (a != GESTURE_NONE) fired = a;
    }
    CHECK(fired == GESTURE_NONE, "the next hold alone does not reboot either");
}

static void test_gesture_fires_once(void)
{
    /* The finger is still down after it fires. It must not fire again every frame. */
    gesture_t g;
    gesture_reset(&g);
    int count = 0;
    if (do_sequence(&g, 200, GESTURE_HOLD_MS + 200) != GESTURE_NONE) count++;
    for (int t = 0; t < 10000; t += DT)
        if (gesture_poll(&g, false, true, DT) != GESTURE_NONE) count++;
    CHECK(count == 1, "a single hold reboots exactly once");
}

static void test_gesture_child_mashing(void)
{
    /* THE PROPERTY THE OWNER ASKED FOR, measured against the gesture it replaces.
     *
     * The model has to include LEANS — a child resting a hand on the panel for several
     * seconds — or it proves nothing: a stream of short presses could never reach a five
     * second hold under either scheme. So 15% of presses here are 3-9 s, which is what the
     * old single-hold gesture was defenceless against.
     *
     * The assertion is a COMPARISON, not a magic number: the old gesture fired on every lean
     * past five seconds, and the new one must be far below that. Not zero — three short taps
     * in rhythm followed by a long press is a reachable pattern, and a gesture that could
     * never occur by accident could not be performed on purpose either. */
    gesture_t g;
    gesture_reset(&g);
    uint32_t r = 12345u;
    int fired = 0, old_would_fire = 0;
    for (int i = 0; i < 20000; i++) {
        r = r * 1103515245u + 12345u;
        const int lean = ((r >> 16) % 100u) < 15u;
        r = r * 1103515245u + 12345u;
        const int press = lean ? 3000 + (int)((r >> 16) % 6000u) : 40 + (int)((r >> 16) % 800u);
        r = r * 1103515245u + 12345u;
        const int gap = 40 + (int)((r >> 16) % 1200u);
        if (press >= GESTURE_HOLD_MS) old_would_fire++;
        if (press_for(&g, press) != GESTURE_NONE) fired++;
        if (idle_for(&g, gap) != GESTURE_NONE) fired++;
    }
    CHECK(old_would_fire > 500, "the model actually contains long holds");
    CHECK(fired * 50 < old_would_fire, "the tap prefix blocks the overwhelming majority");
}

static void test_gesture_selects_by_tap_count(void)
{
    /* The point of the generalisation: the same rhythm, a different count, a different
       action — and a count that means nothing does nothing. */
    gesture_t g;
    gesture_reset(&g);
    CHECK(do_sequence_n(&g, GESTURE_TAPS_REBOOT, 200, GESTURE_HOLD_MS + 200) == GESTURE_REBOOT,
          "the reboot count then hold reboots");
    gesture_reset(&g);
    CHECK(do_sequence_n(&g, GESTURE_TAPS_FORM, 200, GESTURE_HOLD_MS + 200) == GESTURE_FORM,
          "four taps then hold swaps the body");
    gesture_reset(&g);
    CHECK(do_sequence_n(&g, GESTURE_TAPS_CALIBRATE, 200, GESTURE_HOLD_MS + 200) ==
              GESTURE_CALIBRATE,
          "five taps then hold calibrates");
    /* Every count maps to at most one action, and an unassigned count does nothing at all. */
    for (int n = 1; n <= GESTURE_TAPS_MAX; n++) {
        if (n == GESTURE_TAPS_REBOOT || n == GESTURE_TAPS_FORM || n == GESTURE_TAPS_CALIBRATE) {
            continue;
        }
        gesture_reset(&g);
        CHECK(do_sequence_n(&g, n, 200, GESTURE_HOLD_MS + 200) == GESTURE_NONE,
              "a count that selects nothing does nothing");
    }
    CHECK(GESTURE_TAPS_REBOOT != GESTURE_TAPS_FORM &&
              GESTURE_TAPS_FORM != GESTURE_TAPS_CALIBRATE &&
              GESTURE_TAPS_REBOOT != GESTURE_TAPS_CALIBRATE,
          "no two actions share a tap count");
}

static void test_gesture_five_taps_survive_the_reboot_threshold(void)
{
    /* The trap this design avoids: if the hold armed on the PRESS EDGE, the fourth tap would
       arm a reboot and its release would clear the count, so five taps could never be
       reached at all. Deciding on press DURATION instead is what makes both live together. */
    gesture_t g;
    gesture_reset(&g);
    for (int i = 0; i < GESTURE_TAPS_CALIBRATE; i++) {
        CHECK(press_for(&g, 120) == GESTURE_NONE, "a short tap never fires anything");
        idle_for(&g, 200);
    }
    CHECK(g.taps == GESTURE_TAPS_CALIBRATE, "every tap of the calibrate count is counted");
}

static void test_gesture_no_cue_for_a_count_that_does_nothing(void)
{
    /* Growing a bar promises an action. Four taps then a hold has none, so it must not. */
    gesture_t g;
    gesture_reset(&g);
    /* Every count from one to the maximum that is NOT assigned an action. Hard-coding a
       number here was wrong the moment four stopped being dead. */
    for (int n = 1; n <= GESTURE_TAPS_MAX; n++) {
        if (n == GESTURE_TAPS_REBOOT || n == GESTURE_TAPS_FORM || n == GESTURE_TAPS_CALIBRATE) {
            continue;
        }
        gesture_reset(&g);
        for (int i = 0; i < n; i++) {
            press_for(&g, 120);
            idle_for(&g, 200);
        }
        gesture_poll(&g, true, true, DT);
        for (int t = DT; t < GESTURE_CUE_MS + 500; t += DT) gesture_poll(&g, false, true, DT);
        CHECK(gesture_cue(&g) == 0.0f, "no cue for a hold that will do nothing");
    }
}

static void test_gesture_cue(void)
{
    gesture_t g;
    gesture_reset(&g);
    for (int i = 0; i < GESTURE_TAPS_REBOOT; i++) {
        press_for(&g, 120);
        idle_for(&g, 200);
    }
    gesture_poll(&g, true, true, DT);
    CHECK(gesture_cue(&g) == 0.0f, "no cue before the threshold");
    for (int t = DT; t < GESTURE_CUE_MS + 200; t += DT) gesture_poll(&g, false, true, DT);
    const float c = gesture_cue(&g);
    CHECK(c > 0.0f && c < 1.0f, "the cue grows during the hold");
}

/* ---- the vocabulary -----------------------------------------------------------------
 *
 * `vocab.c` states three rules its phrases obey and this is where they are enforced, because
 * NOTHING ELSE CAN NOTICE. A phrase MultiNet refuses is dropped at boot with a log line
 * nobody is reading; from the room the panel is simply deaf to that one thing, which looks
 * exactly like a broken microphone. */

static void test_vocab_phrases_are_sayable(void)
{
    const vocab_t *v = vocab_all();
    CHECK(vocab_count() > 0, "there is a vocabulary");
    /* MultiNet7 English takes ~200 phrases; with no wake word every one of them is live, so
       the practical limit is much lower than the model's. */
    CHECK(vocab_count() <= 60, "the always-on vocabulary stays small enough to not misfire");
    for (int i = 0; i < vocab_count(); i++) {
        const char *p = v[i].phrase;
        int words = 1;
        CHECK(p != NULL && p[0] != '\0', "every entry has a phrase");
        CHECK(p[0] != ' ', "no phrase starts with a space");
        for (const char *c = p; *c; c++) {
            /* Lowercase a-z and spaces ONLY: the grapheme-to-phoneme pass takes words, and a
               digit, apostrophe or capital is refused silently. */
            CHECK((*c >= 'a' && *c <= 'z') || *c == ' ', "phrases are lowercase letters and spaces");
            if (*c == ' ') {
                CHECK(c[1] != ' ' && c[1] != '\0', "no double or trailing spaces");
                words++;
            }
        }
        /* Two words minimum, and the exceptions are a NAMED LIST rather than a loosened
           check. WakeNet is disabled, so a one-word phrase is always live and fires at the
           television; these ten are here because the owner asked for them in these words and
           they are what a four-year-old actually says. Naming them means the next single word
           has to be argued for rather than slipped in beside these — which is the whole value
           of a list over a loosened check, and the list has already grown once. */
        static const char *const SINGLES[] = {"burp",  "fart", "dance", "jump", "wave",
                                              "shake", "laugh", "eat",  "kick",  "spin"};
        /* The list SHRANK once too: "stop" was on it, and is now "stop stop" at the owner's
           ask — which is the outcome the list is for. A one-word entry that can be said
           another way should be. */
        bool allowed_single = false;
        for (unsigned k = 0; k < sizeof(SINGLES) / sizeof(SINGLES[0]); k++) {
            if (strcmp(p, SINGLES[k]) == 0) allowed_single = true;
        }
        CHECK(words >= 2 || allowed_single,
              "a one-word phrase is one the owner named");
    }
}

static void test_vocab_has_no_ambiguity(void)
{
    const vocab_t *v = vocab_all();
    for (int i = 0; i < vocab_count(); i++) {
        for (int j = 0; j < vocab_count(); j++) {
            if (i == j) continue;
            CHECK(strcmp(v[i].phrase, v[j].phrase) != 0, "no phrase is listed twice");
            /* Nor a prefix of another: the shorter becomes unreachable and the longer
               unreliable, and neither failure says which one it is. */
            const size_t n = strlen(v[i].phrase);
            CHECK(!(strlen(v[j].phrase) > n && strncmp(v[i].phrase, v[j].phrase, n) == 0 &&
                    v[j].phrase[n] == ' '),
                  "no phrase is a prefix of another");
        }
    }
}

/* --- the arcade cues ------------------------------------------------------------------
 *
 * `audio.c` cannot be built on a host, which is why `audio_rude()` shipped with no test at
 * all. `cue.c` is pure C precisely so these can exist, and they assert the things that go
 * wrong with generated audio rather than the things that are easy to assert.
 */


static int cue_fill(cue_t c, int16_t *buf)
{
    return cue_render(c, buf, CUE_RATE, 100, 0);
}

/* Direction, from the zero-crossing rate. Meaningless ACROSS cues — a narrow-duty pulse has
   far more crossings per period than a square — and exactly right WITHIN one, where the duty
   is fixed and the rate therefore tracks the fundamental. */
static float cue_rate(const int16_t *buf, int from, int to)
{
    int crossings = 0;
    for (int i = from + 1; i < to; i++) {
        if ((buf[i - 1] < 0) != (buf[i] < 0)) crossings++;
    }
    return (float)crossings * (float)CUE_RATE / (2.0f * (float)(to - from));
}

/* The share of a cue's energy under `split` Hz, via a one-pole low pass. One pole is gentle —
   6 dB per octave leaks plenty of the band above the split into the "low" figure — so these
   shares are nowhere near 1.0 even for a cue sitting on the split. The SEPARATION is what
   carries the claim. */
static float cue_low_share(const int16_t *buf, int n, float split)
{
    const float k = 1.0f - expf(-2.0f * 3.14159265f * split / (float)CUE_RATE);
    float lp = 0.0f;
    double low = 0.0, all = 0.0;
    for (int i = 0; i < n; i++) {
        lp += k * ((float)buf[i] - lp);
        low += (double)lp * (double)lp;
        all += (double)buf[i] * (double)buf[i];
    }
    return all > 0.0 ? (float)(low / all) : 0.0f;
}

static void test_every_cue_renders_something_audible(void)
{
    /* A cue that renders NOTHING passes a click test, a clipping test and a DC test. It
       happened: the fart is 620 ms and the ceiling said 600, so `cue_render`'s length guard
       swallowed it whole and the only symptom was silence. */
    int16_t buf[CUE_MAX_SAMPLES];
    for (int c = 0; c < CUE_COUNT; c++) {
        const int n = cue_fill((cue_t)c, buf);
        CHECK(n > 0, "every cue renders samples");
        int peak = 0;
        for (int i = 0; i < n; i++) {
            const int m = buf[i] < 0 ? -buf[i] : buf[i];
            if (m > peak) peak = m;
        }
        CHECK(peak > 12000, "a cue is loud enough to hear");
        CHECK(peak <= 26001, "and leaves headroom under the speaking voice");
    }
}

static void test_no_cue_starts_or_ends_with_a_step(void)
{
    /* The two clicks. A pulse built on cosines starts at its peak, so sample zero is a
       full-scale step. The end is the one more often missed: a plain exponential decay never
       reaches zero, so the buffer stops on a live sample and the speaker steps back to
       silence — quiet on a desk, obvious on a small hard-cased speaker in a bedroom. */
    int16_t buf[CUE_MAX_SAMPLES];
    for (int c = 0; c < CUE_COUNT; c++) {
        for (unsigned v = 0; v < 32; v++) {
            const int n = cue_render((cue_t)c, buf, CUE_RATE, 100, v);
            CHECK(abs(buf[0]) < 900, "a cue starts from silence, not from a step");
            CHECK(abs(buf[n - 1]) < 900, "and returns to silence rather than being cut off");
        }
    }
}

static void test_no_cue_clips_or_sits_off_centre(void)
{
    /* Clipping: peak-normalisation is why this holds, and the reason it is done by
       measurement — the naive bound on a summed harmonic series is 2.7 for a square whose
       real peak is 1.18, and it MOVES as a sweep carries partials through the taper.
       DC: additive synthesis never sums the n=0 term, which is what a duty-d pulse's 2d-1
       offset would otherwise contribute — up to -0.75 on the narrow duties used here. */
    int16_t buf[CUE_MAX_SAMPLES];
    for (int c = 0; c < CUE_COUNT; c++) {
        /* Every variant, not just the nominal one. Off-centre is a property of the SEED here,
           not of the cue: a slowly-clocked LFSR only gets a few hundred flips inside a short
           cue and they do not average out, so the offset is redrawn for each variant and
           checking one of them proves nothing about the rest. Caught the eat at 13% of full
           scale, which is a parked cone and a click on release. */
        for (unsigned v = 0; v < 32; v++) {
            const int n = cue_render((cue_t)c, buf, CUE_RATE, 100, v);
            long sum = 0;
            for (int i = 0; i < n; i++) {
                CHECK(buf[i] < 32767 && buf[i] > -32768, "no cue reaches the rail");
                sum += buf[i];
            }
            const long mean = sum / n;
            CHECK(mean < 900 && mean > -900, "a cue is centred on silence");
        }
    }
}

static void test_every_cue_fits_the_buffer_a_caller_sizes(void)
{
    /* `cue_samples` is what a caller allocates from, and it must be the WORST case across
       variants — a stretched variant is longer than nominal, and returning the nominal length
       under-allocates for exactly the variants that need more. An overrun here is a reboot on
       the real part, not a wrong noise. */
    int16_t buf[CUE_MAX_SAMPLES + 8];
    for (int c = 0; c < CUE_COUNT; c++) {
        const int want = cue_samples((cue_t)c, CUE_RATE);
        CHECK(want > 0 && want <= CUE_MAX_SAMPLES, "every cue fits the shared ceiling");
        for (unsigned v = 0; v < 64; v++) {
            for (int i = 0; i < 8; i++) buf[CUE_MAX_SAMPLES + i] = 0x5A5A;
            const int got = cue_render((cue_t)c, buf, CUE_RATE, 100, v);
            CHECK(got > 0 && got <= want, "no variant outruns what cue_samples promised");
            for (int i = 0; i < 8; i++) {
                CHECK(buf[CUE_MAX_SAMPLES + i] == 0x5A5A, "and none writes past the buffer");
            }
        }
    }
}

static void test_a_cue_is_pure_for_a_given_variant(void)
{
    /* `cue_render` finds its own peak by generating the whole cue TWICE and storing nothing —
       22 KB of floats on a render task with an 8192-byte stack is a panic on the first tap,
       and a static buffer is the same 22 KB taken permanently out of the internal RAM
       `speech.c` refuses to start the recogniser without. The two-pass trick is correct only
       while the generator is pure, so that purity is the thing to pin. */
    int16_t first[CUE_MAX_SAMPLES], second[CUE_MAX_SAMPLES];
    for (int c = 0; c < CUE_COUNT; c++) {
        for (unsigned v = 0; v < 5; v++) {
            const int a = cue_render((cue_t)c, first, CUE_RATE, 100, v);
            const int b = cue_render((cue_t)c, second, CUE_RATE, 100, v);
            CHECK(a == b && a > 0, "the same cue and variant render the same length");
            int same = 1;
            for (int i = 0; i < a; i++) {
                if (first[i] != second[i]) same = 0;
            }
            CHECK(same, "and the same samples — no state carries between calls");
        }
    }
}

static void test_repeats_do_not_sound_like_a_recording(void)
{
    /* The owner, on the first cut: *"Sound effects are too repetitious. Same with the poke.
       They should all be unique or kind of change variations."* Every cue must actually move
       between variants — including the noise-only ones, which is where this first failed: the
       sneeze, the bite and the thud carry no fundamental, so transposing `base` did nothing
       for them and they repeated identically. Their noise clock is their pitch. */
    int16_t a[CUE_MAX_SAMPLES], b[CUE_MAX_SAMPLES];
    for (int c = 0; c < CUE_COUNT; c++) {
        const int n0 = cue_render((cue_t)c, a, CUE_RATE, 100, 0);
        int identical_variants = 0;
        for (unsigned v = 1; v < 12; v++) {
            const int nv = cue_render((cue_t)c, b, CUE_RATE, 100, v);
            int identical = (nv == n0);
            for (int i = 0; identical && i < nv; i++) {
                if (a[i] != b[i]) identical = 0;
            }
            if (identical) identical_variants++;
        }
        CHECK(identical_variants == 0, "no variant is a copy of the first");
    }
}

static void test_the_contour_says_what_the_cue_means(void)
{
    /* Rising and falling pitch carry valence strongly enough that a descending "listening"
       cue would read as a refusal however carefully it was voiced. Measured within each cue,
       where the crossing rate tracks the fundamental. */
    int16_t buf[CUE_MAX_SAMPLES];
    struct {
        cue_t cue;
        int rising;
        const char *why;
    } expect[] = {
        {CUE_LISTEN, 1, "the microphone opening RISES — it is a question"},
        {CUE_JUMP, 1, "a jump goes up"},
        {CUE_GIGGLE, 1, "laughter rises"},
        {CUE_STOP, 0, "stopping FALLS — it is an ending"},
        {CUE_SLEEP, 0, "a yawn falls"},
        {CUE_HIDE, 0, "hiding drops away"},
        {CUE_OOPS, 0, "an apology falls rather than rises"},
    };
    for (unsigned k = 0; k < sizeof(expect) / sizeof(expect[0]); k++) {
        const int n = cue_fill(expect[k].cue, buf);
        const float early = cue_rate(buf, n / 8, n / 3);
        const float late = cue_rate(buf, n / 2, (n * 7) / 8);
        CHECK(expect[k].rising ? late > early * 1.12f : late < early * 0.9f, expect[k].why);
    }
}

static void test_the_neutral_cues_do_not_move_at_all(void)
{
    /* Neutrality is achieved by REMOVING contour, not by choosing a neutral timbre. A tap
       that resolved to nothing should mean only "registered". */
    int16_t buf[CUE_MAX_SAMPLES];
    const cue_t flat[] = {CUE_BLIP, CUE_TOGGLE, CUE_TICK};
    for (unsigned k = 0; k < sizeof(flat) / sizeof(flat[0]); k++) {
        const int n = cue_fill(flat[k], buf);
        const float early = cue_rate(buf, n / 16, n / 4);
        const float late = cue_rate(buf, n / 4, n / 2);
        CHECK(late > early * 0.9f && late < early * 1.1f, "a neutral cue holds its pitch");
    }
}

static void test_the_coo_arcs_rather_than_climbing(void)
{
    /* The owner: *"if we poke head or whatever we could have some cooing. Happy sounds."*
       An arc is not a rise: a rise is a question, and contentment does not ask. The middle
       must be the highest point and the end must come back down near the start. */
    int16_t buf[CUE_MAX_SAMPLES];
    const int n = cue_fill(CUE_BLUSH, buf);
    const float start = cue_rate(buf, n / 10, n / 4);
    const float middle = cue_rate(buf, (n * 2) / 5, (n * 3) / 5);
    const float end = cue_rate(buf, (n * 3) / 4, (n * 9) / 10);
    CHECK(middle > start * 1.05f, "the coo rises into the middle");
    CHECK(end < middle * 0.97f, "and settles back rather than ending high");
    CHECK(end < start * 1.1f && end > start * 0.9f, "landing about where it started");
    /* Warm, not bright: a triangle has almost no high partials, and that is what separates a
       coo from a beep at the same pitch. */
    CHECK(cue_low_share(buf, n, 800.0f) > cue_low_share(buf, cue_fill(CUE_BLIP, buf), 800.0f),
          "and is warmer than a plain blip");
}

static void test_an_apology_sits_low_where_roughness_is_felt(void)
{
    /* Roughness is a property of REGISTER, not interval: two partials buzz when they fall
       inside one critical band, which near 300 Hz means a separation of about thirty Hz — and
       the same interval two octaves up just beats gently and sounds pleasant. An error cue
       that is not low is not rough, whatever intervals it uses. */
    int16_t buf[CUE_MAX_SAMPLES];
    int n = cue_fill(CUE_OOPS, buf);
    const float oops_low = cue_low_share(buf, n, 300.0f);
    n = cue_fill(CUE_BLIP, buf);
    const float blip_low = cue_low_share(buf, n, 300.0f);
    CHECK(oops_low > 0.15f, "an apology is weighted low, where a beat is felt as a buzz");
    CHECK(oops_low > blip_low * 2.0f, "and far lower than a neutral tap");
}

static void test_the_body_noises_are_the_lowest_things_here(void)
{
    /* A burp that is not low is a beep. These are the only cues built from a sawtooth plus a
       flutter, and the register is what sells them. */
    int16_t buf[CUE_MAX_SAMPLES];
    int n = cue_fill(CUE_BURP, buf);
    const float burp = cue_low_share(buf, n, 300.0f);
    n = cue_fill(CUE_FART, buf);
    const float fart = cue_low_share(buf, n, 300.0f);
    n = cue_fill(CUE_GIGGLE, buf);
    const float giggle = cue_low_share(buf, n, 300.0f);
    CHECK(burp > 0.4f && fart > 0.4f, "the rude noises sit low");
    CHECK(burp > giggle * 3.0f, "far below a giggle, which is the point of both");
}

/* HOW DEEP THE AMPLITUDE MODULATION CUTS, measured against the cue's OWN NEIGHBOURHOOD
   rather than its global peak. That distinction is the whole measurement: every cue here
   decays, so "quiet compared to the loudest sample" is true of the end of all of them and
   says nothing about texture. Against a local maximum it says the one thing sputtering IS —
   the flow stopping and restarting while the sound is still going. */
static float cue_sputter(const int16_t *b, int n)
{
    enum { F = 80, WIN = 6 }; /* 5 ms frames, a +/-30 ms neighbourhood */
    static int pk[CUE_MAX_SAMPLES / F + 2];
    int m = 0;
    for (int i = 0; i + F <= n; i += F, m++) {
        int p = 0;
        for (int j = 0; j < F; j++) {
            if (abs(b[i + j]) > p) p = abs(b[i + j]);
        }
        pk[m] = p;
    }
    int quiet = 0, total = 0;
    for (int i = WIN; i < m - WIN; i++) {
        int loc = 0;
        for (int j = i - WIN; j <= i + WIN; j++) {
            if (pk[j] > loc) loc = pk[j];
        }
        total++;
        if (loc > 0 && pk[i] * 100 < loc * 15) quiet++;
    }
    return total > 0 ? (float)quiet / (float)total : 0.0f;
}

static void test_the_five_farts_are_five_different_farts(void)
{
    /* The owner: *"fart should have five different kinds of farts, different tones, length,
       squeakiness, etc. The kids really love the farts."*
     *
     * The variant machinery the other cues use is NOT enough here and that is the point of
     * this test. It moves pitch by up to two semitones and length by a tenth, which for a
     * giggle is plenty and for a fart is nothing — a fart a semitone higher is the same
     * fart. So the five are five rows rather than one row and a knob, and what is pinned is
     * that they still differ on each axis SEPARATELY. Checking only that the waveforms differ
     * would pass on five rows that vary in one number, which is the failure this guards. */
    int16_t buf[CUE_MAX_SAMPLES];
    int len[5];
    float low[5], spu[5];
    for (unsigned v = 0; v < 5; v++) {
        len[v] = cue_render(CUE_FART, buf, CUE_RATE, 100, v);
        CHECK(len[v] > 0, "every fart renders");
        low[v] = cue_low_share(buf, len[v], 250.0f);
        spu[v] = cue_sputter(buf, len[v]);
    }

    /* LENGTH — the axis a listener notices first and the cheapest one to be lazy about. */
    int shortest = len[0], longest = len[0];
    for (int v = 1; v < 5; v++) {
        if (len[v] < shortest) shortest = len[v];
        if (len[v] > longest) longest = len[v];
    }
    CHECK(longest > shortest * 3, "the farts are not all the same length");

    /* REGISTER. A rumble and a squeak are nearly two octaves apart, which is an order of
       magnitude more than the variant knob offers — so this margin is wide on purpose and a
       narrow one would mean the rows had quietly converged. Measured as an energy share
       rather than a pitch, because three of the five carry noise and a crossing-rate estimate
       on a noisy signal reports the NOISE bandwidth, not the fundamental. */
    float lowest = low[0], highest = low[0];
    for (int v = 1; v < 5; v++) {
        if (low[v] > lowest) lowest = low[v];
        if (low[v] < highest) highest = low[v];
    }
    CHECK(lowest - highest > 0.35f, "the farts are not all in the same register");

    /* TEXTURE. Exactly one of them breaks into separate bursts, and it has to be the one
       declared to — `depth` past 0.5 is what does it, and the clamp that makes the tremolo
       reach zero instead of inverting is what makes it a gap rather than a harshness. If a
       refactor drops that clamp the waveform still differs and only this notices. */
    for (unsigned v = 0; v < 40; v++) {
        const int n = cue_render(CUE_FART, buf, CUE_RATE, 100, v);
        const float s = cue_sputter(buf, n);
        if (v % 5 == 2) {
            CHECK(s > 0.35f, "the sputtering one sputters, at every variant");
        } else {
            CHECK(s < 0.30f, "and none of the others does");
        }
    }

    /* And they are still five distinct waveforms, which the axes above imply but do not
       state — two rows could differ in length and register and still be the same recording
       played at two speeds. */
    for (int i = 0; i < 5; i++) {
        for (int j = i + 1; j < 5; j++) {
            const float dl = low[i] > low[j] ? low[i] - low[j] : low[j] - low[i];
            const float ds = spu[i] > spu[j] ? spu[i] - spu[j] : spu[j] - spu[i];
            const int dn = len[i] > len[j] ? len[i] - len[j] : len[j] - len[i];
            CHECK(dl > 0.05f || ds > 0.10f || dn > CUE_RATE / 20,
                  "no two farts are the same fart");
        }
    }

    /* The burp is not one of them. It kept its single character, and a refactor that made it
       index the fart table would be silent otherwise. */
    const int bn = cue_render(CUE_BURP, buf, CUE_RATE, 100, 0);
    CHECK(cue_sputter(buf, bn) < 0.30f, "the burp does not sputter");
    for (int v = 0; v < 5; v++) {
        CHECK(bn != len[v] || cue_low_share(buf, bn, 250.0f) != low[v],
              "the burp is not simply one of the farts");
    }
}

static void test_no_two_cues_are_the_same_sound(void)
{
    /* The whole reason this file exists. The owner: *"You can't all just be the same little
       coin sound effect."* Twenty-six events shared one 880 Hz blip; two cues that measure
       alike on every axis are that failure returning quietly. */
    int16_t buf[CUE_MAX_SAMPLES];
    float rate[CUE_COUNT], low[CUE_COUNT];
    int len[CUE_COUNT];
    for (int c = 0; c < CUE_COUNT; c++) {
        len[c] = cue_fill((cue_t)c, buf);
        rate[c] = cue_rate(buf, len[c] / 16, len[c] / 2);
        low[c] = cue_low_share(buf, len[c], 500.0f);
    }
    for (int i = 0; i < CUE_COUNT; i++) {
        for (int j = i + 1; j < CUE_COUNT; j++) {
            /* The song's phrases are one sound in pieces, two beats each since 0.4.16. */
            if (cue_is_tune((cue_t)i) && cue_is_tune((cue_t)j)) continue;
            const float rr = rate[i] > rate[j] ? rate[i] / rate[j] : rate[j] / rate[i];
            const float dl = low[i] > low[j] ? low[i] - low[j] : low[j] - low[i];
            const int dn = len[i] > len[j] ? len[i] - len[j] : len[j] - len[i];
            CHECK(rr > 1.06f || dl > 0.08f || dn > CUE_RATE / 40,
                  "no two cues are the same sound");
        }
    }
}

static void test_cue_busy_distinct(void)
{
    /* A refusal used to borrow CUE_STOP, so a child whose press was refused heard the panel say
       she had cancelled. CUE_BUSY must be its own sound — apart from the stop, the apology and
       a plain tap on the same measures `test_no_two_cues_are_the_same_sound` uses — and it must
       not move, since a refusal is neither an ending nor a question. */
    int16_t a[CUE_MAX_SAMPLES], b[CUE_MAX_SAMPLES];
    const int n = cue_fill(CUE_BUSY, a);
    const cue_t near[] = {CUE_STOP, CUE_OOPS, CUE_BLIP, CUE_NOBODY};
    for (unsigned k = 0; k < sizeof(near) / sizeof(near[0]); k++) {
        const int m = cue_fill(near[k], b);
        const float ra = cue_rate(a, n / 16, n / 2), rb = cue_rate(b, m / 16, m / 2);
        const float rr = ra > rb ? ra / rb : rb / ra;
        const float la = cue_low_share(a, n, 500.0f), lb = cue_low_share(b, m, 500.0f);
        const float dl = la > lb ? la - lb : lb - la;
        CHECK(rr > 1.06f || dl > 0.08f || abs(n - m) > CUE_RATE / 40,
              "a refusal does not sound like a stop, an apology, a tap or nobody-there");
    }
    const float early = cue_rate(a, n / 16, n / 4);
    const float late = cue_rate(a, (n * 5) / 8, (n * 7) / 8);
    CHECK(late > early * 0.9f && late < early * 1.1f, "a refusal holds its pitch");
}

static void test_every_action_has_its_own_voice(void)
{
    /* The sound follows the ACTION, not the tap — which is why poking the head coos without
       anything special-casing the head: the head's likeliest action is a blush. If an action
       fell back to the generic blip, that zone would quietly go back to sounding the same.
       Walked over `ACT_COUNT` rather than listed, so an action added later is held to it too:
       a hand-kept list stopped at ACT_SPIN while DIZZY and LOVE were added after it. */
    for (int a = ACT_NONE + 1; a < ACT_COUNT; a++) {
        const cue_t cue = cue_for_action(a);
        CHECK(cue != CUE_BLIP, "every action has a sound of its own, not the generic blip");
        for (int b = a + 1; b < ACT_COUNT; b++) {
            CHECK(cue != cue_for_action(b), "and no two actions share one");
        }
    }
    /* ACT_NONE is not an action and must not claim a voice. */
    CHECK(cue_for_action(ACT_NONE) == CUE_BLIP, "nothing to do sounds like nothing to do");
}

static void test_the_gain_is_the_only_loudness_control(void)
{
    int16_t loud[CUE_MAX_SAMPLES], quiet[CUE_MAX_SAMPLES];
    const int n = cue_render(CUE_BLIP, loud, CUE_RATE, 100, 0);
    CHECK(cue_render(CUE_BLIP, quiet, CUE_RATE, 20, 0) == n, "gain does not change the length");
    int pl = 0, pq = 0;
    for (int i = 0; i < n; i++) {
        const int a = loud[i] < 0 ? -loud[i] : loud[i];
        const int b = quiet[i] < 0 ? -quiet[i] : quiet[i];
        if (a > pl) pl = a;
        if (b > pq) pq = b;
    }
    CHECK(pq * 4 < pl, "a fifth of the gain is audibly quieter");
    CHECK(pq > 0, "but not silent");
    CHECK(cue_render(CUE_BLIP, quiet, CUE_RATE, -5, 0) == n, "a silly gain is clamped");
    CHECK(cue_render((cue_t)CUE_COUNT, quiet, CUE_RATE, 50, 0) == 0, "an unknown cue is nothing");
}

static void test_every_action_can_be_asked_for_in_more_than_one_word(void)
{
    /* The owner, on the twins: *"burp has been on there. It never actually activates them.
       The kids say the word — like the code word is wrong."*

       A one-word phrase is the FRAGILE form. "burp" is three phonemes against ten for "come
       and boogie", it is always live because WakeNet is disabled, and MultiNet can refuse it
       outright at registration — a path the firmware used to discard the return value of, so
       a refused phrase still counted as accepted. Whatever the model decides about any single
       word, no action may depend on it: `eat`, `jump`, `kick` and `spin` had a single word as
       their ONLY phrasing, and `fart`'s alternate was "make a rude noise", which is not a
       sentence a four-year-old has ever produced.

       This does not assert that single words work. It asserts that nothing BREAKS if they
       don't. */
    const vocab_t *v = vocab_all();
    for (int i = 0; i < vocab_count(); i++) {
        if (v[i].kind != VOCAB_ACTION) continue;
        if (strchr(v[i].phrase, ' ') != NULL) continue; /* already a multi-word phrase */
        bool has_long_form = false;
        for (int j = 0; j < vocab_count(); j++) {
            if (j == i || v[j].kind != VOCAB_ACTION || v[j].arg != v[i].arg) continue;
            if (strchr(v[j].phrase, ' ') != NULL) has_long_form = true;
        }
        CHECK(has_long_form, "a one-word action is never the only way to ask for it");
    }
}

static void test_the_way_out_is_the_word_a_child_would_actually_say(void)
{
    /* THIS IS THE ONE PHRASE THAT HAS TO WORK WHEN A CHILD IS UPSET, which is a different
       requirement from the rest of the table and the reason it gets its own test.

       It has been three things: bare "stop" (one word, always live, fires at the television),
       then "fish stop" (the pet's name, mirroring "hey fish"), now "stop stop". The name
       version read well and was wrong about the user: a four-year-old who wants it to stop is
       not composing a phrase, they are repeating a word. So what is pinned here is no longer
       "carries the name" — that premise is gone — but the two properties that survive every
       rewording of it, because both are how this gets broken by accident:

       it must be MORE THAN ONE WORD, or it is always live and the television ends
       conversations; and it must be REACHABLE, which for the stop word specifically means
       nothing else in the table may shadow it. A stop phrase MultiNet will not resolve is a
       child shouting at a toy that keeps talking, and that failure is silent. */
    const vocab_t *v = vocab_all();
    const char *stop = NULL;
    int stops = 0;
    for (int i = 0; i < vocab_count(); i++) {
        if (v[i].kind == VOCAB_STOP) {
            stop = v[i].phrase;
            stops++;
        }
    }
    CHECK(stops == 1, "there is exactly one way to end a conversation");
    CHECK(stop != NULL && strchr(stop, ' ') != NULL, "and it is more than one word");

    /* Rule 3 is checked across the whole table elsewhere; asserted again HERE, against the
       stop phrase alone, because the general test failing tells you the table is wrong while
       this one tells you the way out is gone. */
    for (int i = 0; i < vocab_count(); i++) {
        if (v[i].kind == VOCAB_STOP) continue;
        const size_t n = strlen(v[i].phrase);
        CHECK(strncmp(stop, v[i].phrase, n) != 0,
              "nothing in the table shadows the way out of a conversation");
    }
}

static void test_vocab_arguments_are_real(void)
{
    const vocab_t *v = vocab_all();
    int forms = 0, actions = 0, colours = 0, named_colours = 0, listens = 0, stops = 0;
    int to_panel = 0, to_dad = 0, games = 0;
    for (int i = 0; i < vocab_count(); i++) {
        switch (v[i].kind) {
        case VOCAB_ACTION:
            CHECK(v[i].arg > ACT_NONE && v[i].arg < ACT_COUNT, "an action command names a real action");
            CHECK(rig_spec((action_t)v[i].arg)->dur_ms > 0, "and one with a duration");
            actions++;
            break;
        case VOCAB_FORM:
            CHECK(v[i].arg >= 0 && v[i].arg < FORM_COUNT, "a form command names a real form");
            forms++;
            break;
        case VOCAB_COLOUR:
            /* A named colour must land on a colour that EXISTS. "turn red" resolving past the
               end of the palette would wrap to some other colour and look like the recogniser
               mishearing — a bug that would be chased in the microphone for hours. */
            CHECK(v[i].arg < face_colour_count(), "a named colour is in the palette");
            if (v[i].arg >= 0) named_colours++;
            colours++;
            break;
        case VOCAB_STOP:
            /* No argument to be wrong: it names no action, form or colour. Counted so the
               table cannot lose the only way out of a self-continuing conversation. */
            stops++;
            break;
        case VOCAB_GAME:
            /* No argument: the game is the game. Counted, so the table cannot lose its only
               way in (the game has no other). */
            games++;
            break;
        case VOCAB_SEND:
            /* THE ARGUMENT IS A RECIPIENT, and `vocab.c` spells it as a bare 0 or 1. So the
               values are pinned HERE, against the enum in `jpanel_types.h`, which is the only
               place both spellings can be seen at once. */
            CHECK(v[i].arg == (int)JP_TO_PANEL || v[i].arg == (int)JP_TO_DAD,
                  "a send command names a real recipient");
            if (v[i].arg == (int)JP_TO_PANEL) to_panel++;
            else to_dad++;
            break;
        case VOCAB_LISTEN:
            /* THE NAME, and there must be EXACTLY ONE of it. Two wake phrases would give the
               panel two names and the twins no way to know which one worked; zero would leave
               the hands-free path unreachable with nothing to say so. Counted below. */
            listens++;
            /* And it must be more than one word. Every other phrase here costs an animation
               when it misfires; this one opens a microphone and calls a model, which is the
               whole argument in `vocab.c` for a carrier word in front of the name. */
            {
                const char *sp = v[i].phrase;
                bool spaced = false;
                while (*sp != '\0') {
                    if (*sp == ' ') spaced = true;
                    sp++;
                }
                CHECK(spaced, "the wake phrase carries a word in front of the name");
            }
            break;
        }
        CHECK(vocab_get(i) == &v[i], "ids are indices, which is what MultiNet hands back");
    }
    CHECK(vocab_get(-1) == NULL && vocab_get(vocab_count()) == NULL, "a bad id is NULL, not a read off the end");
    /* Both forms must be reachable BY VOICE, which is the request that started this: the
       ostrich is the default, so "change into robot" is the only way back without five taps. */
    CHECK(listens == 1, "the panel has exactly one name");
    CHECK(stops == 1, "and exactly one way to end a conversation");
    /* AND THAT NAME IS WHAT THE GLASS SHOWS. The label defaults to it now, derived from the
       wake phrase rather than stored twice — so this pins the derivation: the word after the
       carrier, drawable in a font that has uppercase and digits and nothing else. */
    {
        const char *nm = vocab_name();
        CHECK(nm != NULL && nm[0] != '\0', "the panel's name is derivable from its phrase");
        bool spaced = false;
        for (const char *q = nm; *q != '\0'; q++) {
            if (*q == ' ') spaced = true;
            CHECK(*q >= 'a' && *q <= 'z', "and is plain lowercase letters, which the font can shout");
        }
        CHECK(!spaced, "the name is the last word, not the whole phrase");
    }
    CHECK(forms >= 2, "both bodies can be asked for");
    CHECK(actions >= 8 && colours >= 1, "there is something worth saying");
    /* The owner asked for "turn [color]" by name, so a palette command that only ever steps
       to the next colour no longer satisfies the request. */
    CHECK(named_colours >= 6, "colours can be asked for by name, not only cycled");
    /* ONE PHRASE PER RECIPIENT, EXACTLY. Two ways to reach the same person would be harmless;
       two recipients behind one phrase would not — a message posted to the wrong sibling is
       the failure the 409 refusal in `jpanel.c` exists to prevent, and it must not be
       reintroduced here by a table that offers a choice the child cannot see. */
    CHECK(to_panel == 1, "there is one way to send to the other panel");
    CHECK(to_dad == 1, "and one way to send to dad");
    CHECK(games >= 1, "the game can be asked for");
}

/* THE SEND PHRASES ARE "tell <recipient>", AND THE RECIPIENT IS THE LAST WORD.
 *
 * This replaces a test that pinned the opposite shape. The phrases were "send a message" and
 * "send dad a message", and that test required the recipient BEFORE the noun so a third one
 * ("send quorra a message") could not become a prefix of an existing phrase. The shape was
 * sound; the phrases simply never fired — measured on two panels on 0.3.00, alongside `do a
 * dance` firing and `dance` not — and the leading suspicion is that the pair sounded so alike
 * (differing only at `a` against `dad`) that they split the confidence between them.
 *
 * The new shape moves the recipient to the end, which brings back the hazard the old one was
 * built to avoid, in a form `test_vocab_has_no_ambiguity` CANNOT catch: that test only flags a
 * prefix at a word boundary, so "tell ann" and "tell anna" would pass it while being exactly
 * the collision rule 3 forbids — one phrase complete inside another. So this checks the
 * recipients against each other directly, character by character.
 *
 * The next person to add a recipient reads this before choosing a name. */
static void test_send_phrases_are_tell_plus_a_distinct_recipient(void)
{
    const vocab_t *v = vocab_all();
    const char *who[8];
    int n = 0;
    for (int i = 0; i < vocab_count(); i++) {
        if (v[i].kind != VOCAB_SEND) continue;
        CHECK(strncmp(v[i].phrase, "tell ", 5) == 0, "a send phrase starts with the carrier");
        const char *recipient = v[i].phrase + 5;
        CHECK(*recipient != '\0', "and names somebody after it");
        CHECK(strchr(recipient, ' ') == NULL, "the recipient is one word, and the last one");
        CHECK(n < (int)(sizeof(who) / sizeof(who[0])), "more recipients than this test holds");
        who[n++] = recipient;
    }
    CHECK(n >= 2, "there are send phrases to check at all");
    for (int i = 0; i < n; i++) {
        for (int j = 0; j < n; j++) {
            if (i == j) continue;
            const size_t len = strlen(who[i]);
            /* NOT a word-boundary check. `strncmp` alone is the point: "ann" inside "anna" is
               the failure, and it carries no space to be found by. */
            CHECK(!(strlen(who[j]) >= len && strncmp(who[i], who[j], len) == 0),
                  "no recipient is a prefix of another");
        }
    }
}

/* THE PET SLEEPS WHILE THE SCREEN IS DIM, and defers to a reply.
 *
 * The second half is the one worth a test rather than a reading. Voice no longer resets the
 * idle timer (the owner: *"you should only be on longer from a poke or accelerometer data"*),
 * so the screen can reach DIM while a conversation is still going — and a pet answering a
 * question with its eyes shut looks broken, not sleepy. The exception is the whole reason this
 * predicate takes three arguments instead of being `stage == SCREEN_DIM`. */
static void test_the_pet_dozes_only_when_dim_and_not_mid_reply(void)
{
    CHECK(screen_dozing(SCREEN_DIM, false, false), "dim and idle: asleep");
    CHECK(!screen_dozing(SCREEN_AWAKE, false, false), "awake is awake");
    /* Dark stops blitting entirely, so there is nothing to draw a zzz onto. Asserted so that
       "dozing" is never quietly widened to mean "not awake". */
    CHECK(!screen_dozing(SCREEN_DARK, false, false), "dark draws nothing at all");
    CHECK(!screen_dozing(SCREEN_DIM, true, false), "not while a conversation is live");
    CHECK(!screen_dozing(SCREEN_DIM, false, true), "nor while a reply is coming out");
    CHECK(!screen_dozing(SCREEN_DIM, true, true), "nor both at once");
}

/* HOW DIM "DIM" IS, now that the box chooses it.
 *
 * The owner: *"the bird was sleeping when I saw it this morning I think, but the screen wasn't
 * dimmed."* It was — at brightness 255 a quarter is 63, and 63 does not read as dim in a
 * bedroom. The fraction is a setting now, so what needs pinning is that it cannot be turned
 * into something harmful: not brighter than configured, not off, and not trusting a number a
 * box might send wrong. */
/* --- cadence ----------------------------------------------------------------------------- */

/* The property the update loop depends on and cannot assert for itself: slicing a long period
   into short ones must not move where the long period ENDS. Before settings had their own
   cadence the loop was a single `vTaskDelay`, so there was nothing here to get wrong; now the
   manifest fetch happens after a loop of slices, and a slice that overshoots would push the
   update check later every cycle — fifteen minutes, then fifteen and ten seconds, then fifteen
   and twenty, on a panel nobody can reach to notice.

   THE PERIOD IS DELIBERATELY NOT A WHOLE NUMBER OF SLICES. The shipped constants (fifteen
   minutes, ten seconds) divide evenly, so an overshooting slice is invisible against them —
   the first version of this test used them and passed against a `cadence_slice_ms` with its
   tail case deleted. A ragged period is the only shape that can see the fault.

   `slice <= left` IS CHECKED BEFORE THE SUBTRACTION, and that ordering is the test's own
   safety: these are `uint32_t`, so subtracting an overshooting slice underflows to ~4.29e9 and
   the loop spins forever instead of failing. A test that hangs reports nothing and burns CI's
   timeout; CHECK exits on the spot instead. */
/* The backoff the fast poll made necessary. `ota_apply` has no cap of its own, and the install
   fires whenever the served version differs from the running one — so at a three-second poll a
   FAILING install would retry twelve hundred times an hour, each pulling a 3.25 MB image, of a
   failure the plan calls silent. Noticing stays fast; retrying does not. */
/* --- confirm ------------------------------------------------------------------------------ */

/* THE TWO TARGETS MUST NOT OVERLAP, and this is the assertion that matters most in the file:
   the finger that means "send this" is one bad aim from the one that destroys it, and the
   reader is four. A gap between them means a miss does NOTHING, which is the only safe thing
   a miss can do. */
/* --- the precomputed phonemes ------------------------------------------------------------- */

/* THE ALPHABET IS NOT FREE TEXT. These strings are consumed by `esp_mn_commands_phoneme_add`
   and MultiNet7's own `vocab` is a language model over exactly these classes, so a character
   outside the set is not a typo that degrades recognition — it is a phrase the model cannot
   represent. The set is the value half of the map in Espressif's `tool/multinet_g2p.py`. */
static void test_every_phoneme_is_in_the_alphabet(void)
{
    static const char *ALPHABET = "abcdefghijklmnopqrstuvwNVLFSBRDGKWTMZPY ";
    const vocab_t *all = vocab_all();
    for (int i = 0; i < vocab_count(); i++) {
        /* EMPTY IS A STATE, NOT A STRING, and the test below is what pins which entry may be
           in it: the wake phrase's buffer starts empty and fills when the box sends the name's
           phonemes. Checking it for a trailing space before it holds anything would be
           checking nothing. */
        if (all[i].phonemes == NULL || all[i].phonemes[0] == '\0') continue;
        for (const char *c = all[i].phonemes; *c != '\0'; c++) {
            CHECK(strchr(ALPHABET, *c) != NULL, "phoneme character is in the g2p alphabet");
        }
        CHECK(all[i].phonemes[0] != ' ', "no leading space");
        const size_t n = strlen(all[i].phonemes);
        CHECK(all[i].phonemes[n - 1] != ' ', "no trailing space");
    }
}

/* EXACTLY ONE ENTRY MAY LACK THEM, and it is the wake phrase, because it carries a name the
   owner can change from the PWA and a name that does not exist at build time cannot have been
   converted at build time. Any OTHER null is a table entry that quietly dropped back to the
   runtime converter — the path Espressif warn reduces accuracy, and the one this firmware was
   accidentally on for its whole life. */
static void test_only_the_wake_phrase_converts_at_runtime(void)
{
    const vocab_t *all = vocab_all();
    int listen = 0;
    for (int i = 0; i < vocab_count(); i++) {
        if (all[i].kind == VOCAB_LISTEN) listen++;
        if (all[i].phonemes != NULL && all[i].phonemes[0] != '\0') continue;
        CHECK(all[i].kind == VOCAB_LISTEN, "only the wake phrase has no precomputed phonemes");
    }
    /* Counted by KIND rather than by emptiness, because the wake phrase's own string is no
       longer a fixed state: it is empty until the box sends the name's phonemes and filled
       afterwards, so a count of empty entries would depend on whether another test in this
       file had already renamed the pet. What must hold either way is that no OTHER entry is
       ever in that state. */
    CHECK(listen == 1, "and there is exactly one wake phrase");
}

/* A WORD'S ENCODING IS THE SAME WHEREVER IT APPEARS. "tell" opens two phrases and "change
   into" opens two more; if a transcription slipped in one of them the pair would disagree, and
   nothing else in this suite would notice. Checks the shared prefix rather than the whole
   string, which is the part a hand-edit is most likely to break. */
static void test_a_shared_word_encodes_identically(void)
{
    const vocab_t *all = vocab_all();
    const char *tell = NULL;
    for (int i = 0; i < vocab_count(); i++) {
        if (all[i].phonemes == NULL) continue;
        if (strncmp(all[i].phrase, "tell ", 5) != 0) continue;
        CHECK(strncmp(all[i].phonemes, "TfL ", 4) == 0, "'tell' encodes as TfL every time");
        if (tell == NULL) tell = all[i].phonemes;
    }
    CHECK(tell != NULL, "there is at least one 'tell' phrase to check");
}

/* The two the owner reported on, pinned literally. `tell dad` fires and `tell sister` does
   not; these are the strings that were handed to the model when that was measured, so a change
   to either should be a deliberate edit rather than a silent drift. */
static void test_the_two_send_phrases_are_what_was_measured(void)
{
    const vocab_t *all = vocab_all();
    int seen = 0;
    for (int i = 0; i < vocab_count(); i++) {
        if (all[i].phonemes == NULL) continue;
        if (strcmp(all[i].phrase, "tell dad") == 0) {
            CHECK(strcmp(all[i].phonemes, "TfL DaD") == 0, "tell dad is TfL DaD");
            seen++;
        }
        if (strcmp(all[i].phrase, "tell sister") == 0) {
            CHECK(strcmp(all[i].phonemes, "TfL SgSTk") == 0, "tell sister is TfL SgSTk");
            seen++;
        }
    }
    CHECK(seen == 2, "both send phrases are present");
}

/* --- the one phrase whose phonemes come from the box ---------------------------------------
 *
 * The wake phrase carries the pet's NAME, the owner changes that from the PWA, and MultiNet7
 * matches phonemes rather than words — so this is the only entry that could not be converted
 * when the firmware was built, and it was consequently the only one still going through the
 * runtime converter Espressif warn about. The box converts it now and sends the answer on the
 * settings poll. These pin the panel's half of that: what it accepts, what it refuses, and —
 * the case that actually bites — what it does when the answer goes AWAY. */

/* The entry as MultiNet will see it. */
static const vocab_t *wake_entry(void)
{
    const vocab_t *all = vocab_all();
    for (int i = 0; i < vocab_count(); i++) {
        if (all[i].kind == VOCAB_LISTEN) return &all[i];
    }
    return NULL;
}

static void test_the_boxs_phonemes_reach_the_wake_phrase_behind_the_carrier(void)
{
    CHECK(vocab_set_name("fish", "Fgs"), "a new name and pronunciation is a change");
    const vocab_t *w = wake_entry();
    CHECK(w != NULL, "there is a wake entry");
    CHECK(strcmp(w->phrase, "hey fish") == 0, "the carrier word is still in front");
    /* THE CARRIER'S PHONEMES ARE THE FIRMWARE'S, not the box's: it sends the name alone
       because "hey" is this file's word, and a box that sent the whole phrase would be
       encoding a decision it cannot see. `hd` is `HH EY1`. */
    CHECK(strcmp(w->phonemes, "hd Fgs") == 0, "phrase and phonemes agree word for word");
}

static void test_a_name_the_box_cannot_pronounce_leaves_the_entry_empty(void)
{
    CHECK(vocab_set_name("bloop", ""), "the name changed even though the phonemes did not");
    const vocab_t *w = wake_entry();
    CHECK(w->phonemes[0] == '\0', "empty, which speech.c reads as 'convert it at runtime'");
    CHECK(strcmp(w->phrase, "hey bloop") == 0, "and the panel still answers to the name");
}

/* THE CASE THAT BITES. The owner renames the pet from one the dictionary knows to one it does
   not. If the old phonemes survived, the panel would be listening for the sound of the
   PREVIOUS name while showing the new one — deaf in a way nothing on the glass explains, and
   worse than never having had them. */
static void test_losing_the_pronunciation_clears_the_old_one(void)
{
    CHECK(vocab_set_name("fish", "Fgs"), "start from a name the box could pronounce");
    CHECK(strcmp(wake_entry()->phonemes, "hd Fgs") == 0, "it took");
    CHECK(vocab_set_name("bloop", NULL), "renaming to one it cannot is still a change");
    CHECK(wake_entry()->phonemes[0] == '\0', "the old pronunciation must not survive it");
}

/* The name can stay put while its pronunciation changes — the box gains a dictionary entry,
   or loses one. Re-registering is the only way that reaches the model, and the caller
   re-registers on a true, so answering false here would strand the panel. */
static void test_a_new_pronunciation_for_the_same_name_is_a_change(void)
{
    (void)vocab_set_name("fish", NULL);
    CHECK(vocab_set_name("fish", "Fgs"), "same name, newly pronounceable: re-register");
    CHECK(!vocab_set_name("fish", "Fgs"), "and saying it twice is not");
}

/* A phoneme string is unreadable to the person who would have to spot it was wrong, so the
   panel refuses rather than repairs. Being converted on-chip is a known working state;
   registering a pronunciation nobody says is a panel gone deaf for no visible reason. */
static void test_a_phoneme_string_outside_the_alphabet_is_refused_whole(void)
{
    (void)vocab_set_name("fish", "Fgs");
    CHECK(vocab_set_name("fish", "Fg5"), "a digit is not a phoneme class: back to empty");
    CHECK(wake_entry()->phonemes[0] == '\0', "refused whole rather than sanitised");
}

static void test_phonemes_too_long_to_hold_are_refused_rather_than_truncated(void)
{
    char huge[128];
    memset(huge, 'a', sizeof(huge) - 1);
    huge[sizeof(huge) - 1] = '\0';
    (void)vocab_set_name("fish", "Fgs");
    (void)vocab_set_name("fish", huge);
    /* A TRUNCATED PRONUNCIATION IS A WRONG ONE, and it is the failure mode that would look
       most like working: the first several classes match, so it would half-recognise. */
    CHECK(wake_entry()->phonemes[0] == '\0', "a half-string is worse than none");
    (void)vocab_set_name("fish", NULL); /* leave the table as the firmware ships it */
}

/* --- THE "WHO?" GRID ------------------------------------------------------------------------
 *
 * The recipient stops being something a four-year-old has to pronounce, because measured on
 * 0.3.14 `tell sister` never fired ONCE while `tell dad` fired nine times out of nine. These
 * pin the geometry that replaces it: a finger that lands between targets must do NOTHING, and
 * the empty corner must stay empty.
 */
/* THE QSPI COMMAND WORD, PINNED — the encoding whose absence meant brightness never once
 * changed on real hardware, from boot in August until it was found on 2026-09-27.
 *
 * On this bus a command is a 32-bit prologue, not a byte. CO5300 datasheet V0.01 p.21:
 * instruction 02h, then AD[23:0] = {8'h00, CMD[7:0], 8'h00}. `display.c` sent a bare `0x51`,
 * which goes out as instruction 0x00 — not a defined QSPI instruction — and the controller
 * discarded it while the SPI layer returned ESP_OK. An error nothing could falsify.
 *
 * `display.c` cannot be linked here (it is all ESP), so this pins the arithmetic the macro
 * does, read out of the firmware, against the datasheet's own words. A change that breaks the
 * framing again fails here rather than on a panel in a bedroom that no longer dims. */
/* ONE FACE, EVERYWHERE A PERSON IS NAMED. The faces follow the person around now — the menu a
 * child picks from, the indicator while they record, the pop-up when a message lands and the
 * badge it shrinks into. That only works if it is literally the same drawing: four versions of
 * Dad would drift, and a picture that is nearly him is worse than a word, because a word at
 * least fails honestly. */
static void test_a_face_is_the_same_drawing_wherever_it_is_used(void)
{
    const int over_h = FACE_H;
    const int r = CONFIRM_R;

    /* Drawn through the shared entry point at the grid's own size and position... */
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    sendto_draw_face(fb, FACE_W, FACE_H, CONFIRM_CX_SEND, sendto_cy_top(over_h), r, SENDTO_DAD);
    uint16_t *alone = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(alone != NULL, "scratch allocated");
    if (alone == NULL) return;
    memcpy(alone, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));

    /* ...must be pixel-identical to what the whole grid draws in that corner. */
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    sendto_draw(fb, FACE_W, FACE_H, over_h);
    int differs = 0;
    const int cy = sendto_cy_top(over_h);
    for (int y = cy - r; y <= cy + r; y++) {
        for (int x = CONFIRM_CX_SEND - r; x <= CONFIRM_CX_SEND + r; x++) {
            if (fb[y * FACE_W + x] != alone[y * FACE_W + x]) differs++;
        }
    }
    CHECK(differs == 0, "the grid's dad and a lone dad are the same pixels");
    free(alone);
}

/* THE GAMES PAGE (0.4.17): a pad on violet top left, the same cancel bottom left as the first
 * page; Jetpack's card on orange top right (0.4.18); the bottom right empty until a third. */
static void test_the_games_page_draws_the_game_and_the_cancel_only(void)
{
    const int over_h = FACE_H, r = CONFIRM_R;
    const int top = sendto_cy_top(over_h), bottom = sendto_cy_bottom(over_h);
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    sendto_draw_games(fb, FACE_W, FACE_H, over_h);
    int violet = 0, white = 0, orange = 0, card = 0, pipe = 0, spare = 0;
    for (int y = top - r; y <= top + r; y++) {
        for (int x = CONFIRM_CX_CANCEL - r; x <= CONFIRM_CX_CANCEL + r; x++) {
            violet += fb[y * FACE_W + x] == SENDTO_GAME_COLOUR;
            white += fb[y * FACE_W + x] == CONFIRM_GLYPH;
        }
        for (int x = CONFIRM_CX_SEND - r; x <= CONFIRM_CX_SEND + r; x++) {
            orange += fb[y * FACE_W + x] == SENDTO_JET_COLOUR;
            card += fb[y * FACE_W + x] == CONFIRM_GLYPH;
            pipe += fb[y * FACE_W + x] == SENDTO_PIPE;
        }
    }
    for (int y = top + r + 1; y < over_h; y++) {
        for (int x = FACE_W / 2; x < FACE_W; x++) spare += fb[y * FACE_W + x] != 0;
    }
    CHECK(violet > 0 && white > 0, "Dodge is a pad on its own disc");
    CHECK(orange > 0 && card > 0 && pipe > 0, "Jetpack is a card with pipes on its own disc");
    CHECK(spare == 0, "the bottom right is spare");
    CHECK(fb[bottom * FACE_W + CONFIRM_CX_CANCEL - r + 4] == CONFIRM_RED,
          "the cancel is where it is on the first page");
}

/* AND IT SCALES, because the four places that draw it want four sizes: a quarter of the glass
 * on the indicator, 50 px on the pop-up, smaller again on the badge. A face that only worked at
 * one radius would have to be re-drawn per surface, which is the drift this avoids. */
static void test_a_face_survives_being_resized(void)
{
    const int sizes[] = {18, 30, 42, 50, 62, CONFIRM_R};
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++) {
        const int r = sizes[i];
        memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
        sendto_draw_face(fb, FACE_W, FACE_H, FACE_W / 2, FACE_H / 2, r, SENDTO_SISTER);
        int skin = 0, blonde = 0, blue = 0;
        for (int y = FACE_H / 2 - r; y <= FACE_H / 2 + r; y++) {
            for (int x = FACE_W / 2 - r; x <= FACE_W / 2 + r; x++) {
                const uint16_t px = fb[y * FACE_W + x];
                if (px == SENDTO_SKIN) skin++;
                if (px == SENDTO_BLONDE) blonde++;
                if (px == SENDTO_BLUE_EYE) blue++;
            }
        }
        CHECK(skin > 0, "she has a face at every size");
        CHECK(blonde > 0, "and hair at every size");
        /* The eyes are the first thing to vanish when a face is scaled down, and a blank stare
           is exactly what would ship unnoticed. */
        CHECK(blue > 0, "and blue eyes that do not disappear when shrunk");
    }
}

/* NOTHING IS DRAWN FOR THE TWO THAT ARE NOT PEOPLE, which is what lets a caller pass whatever
 * it has without checking first. */
static void test_a_face_of_nobody_draws_nothing(void)
{
    const sendto_hit_t nobody[] = {SENDTO_NONE, SENDTO_CANCEL};
    for (size_t i = 0; i < sizeof(nobody) / sizeof(nobody[0]); i++) {
        memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
        sendto_draw_face(fb, FACE_W, FACE_H, FACE_W / 2, FACE_H / 2, 40, nobody[i]);
        int touched = 0;
        for (int j = 0; j < FACE_W * FACE_H; j++) {
            if (fb[j] != 0) touched++;
        }
        CHECK(touched == 0, "cancel and nobody have no face");
    }
}

/* THE TRANSPORT PAIR IS ONE CONTROL IN TWO STATES, and the owner asked for exactly that: the
 * playing screen should look like the ended one *"but instead of the play button we have a
 * pause button"*. So the discs must not move between them — only the glyph may differ. A
 * control that shifted by a few pixels when a message ended would be a second button as far as
 * a four-year-old's finger is concerned. */
/* THE RING FILLS CLOCKWISE FROM TWELVE, as a clock hand does: half heard is the right half of the
 * ring lit and the left half still the dim track, all of it outside the button so the glyph and
 * its target are untouched. With no length to go on there is no ring at all. */
static void test_the_play_button_ring_fills_clockwise_from_the_top(void)
{
    static uint16_t fb[FACE_W * FACE_H];
    static uint16_t bare[FACE_W * FACE_H];
    const int over_h = FACE_H, cx = CONFIRM_CX_CANCEL, cy = confirm_cy(over_h);
    const int r = CONFIRM_R + 7; /* the middle of the ring */
#define AT(dx, dy) fb[(cy + (dy)) * FACE_W + cx + (dx)]
    memset(bare, 0, sizeof(bare));
    confirm_draw_transport(bare, FACE_W, FACE_H, over_h, true, false, -1);

    memset(fb, 0, sizeof(fb));
    confirm_draw_transport(fb, FACE_W, FACE_H, over_h, true, false, 500);
    CHECK(AT(r, 0) == CONFIRM_GLYPH, "half heard: three o'clock is lit");
    CHECK(AT(5, r) == CONFIRM_GLYPH, "and on round to just short of six");
    CHECK(AT(-r, 0) != CONFIRM_GLYPH && AT(-r, 0) != 0, "nine o'clock is still the track");
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W; x++) {
            const int dx = x - cx, dy = y - cy;
            if (dx * dx + dy * dy <= CONFIRM_R * CONFIRM_R) {
                CHECK(fb[y * FACE_W + x] == bare[y * FACE_W + x], "the button itself is untouched");
            }
        }
    }

    memset(fb, 0, sizeof(fb));
    confirm_draw_transport(fb, FACE_W, FACE_H, over_h, true, false, 0);
    CHECK(AT(r, 0) != CONFIRM_GLYPH && AT(r, 0) != 0, "nothing heard: the whole track, unlit");
    memset(fb, 0, sizeof(fb));
    confirm_draw_transport(fb, FACE_W, FACE_H, over_h, true, false, 1000);
    CHECK(AT(-r, 0) == CONFIRM_GLYPH && AT(-3, -r) == CONFIRM_GLYPH, "all heard: all the way round");
    CHECK(memcmp(fb, bare, sizeof(fb)) != 0, "a ring is drawn");
    memset(fb, 0, sizeof(fb));
    confirm_draw_transport(fb, FACE_W, FACE_H, over_h, true, false, -1);
    CHECK(memcmp(fb, bare, sizeof(fb)) == 0, "no length, no ring");
#undef AT
}

static void test_the_transport_discs_do_not_move_between_play_and_pause(void)
{
    static uint16_t a[FACE_W * FACE_H];
    static uint16_t b[FACE_W * FACE_H];
    const int over_h = FACE_H;
    memset(a, 0, sizeof(a));
    memset(b, 0, sizeof(b));
    confirm_draw_transport(a, FACE_W, FACE_H, over_h, false, true, -1); /* play */
    confirm_draw_transport(b, FACE_W, FACE_H, over_h, true, true, -1); /* pause */

    /* The RIGHT half is the reply envelope in both, so it must be pixel-identical. */
    int right_diff = 0, left_diff = 0;
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W; x++) {
            const int i = y * FACE_W + x;
            if (a[i] == b[i]) continue;
            if (x >= FACE_W / 2) right_diff++;
            else left_diff++;
        }
    }
    CHECK(right_diff == 0, "the reply half is identical in both states");
    CHECK(left_diff > 0, "the left glyph actually changes");

    /* And the DISC underneath is the same in both — only the white glyph inside may differ, so
       every differing pixel has to be one of the two glyph colours or the blue it sits on. */
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W / 2; x++) {
            const int i = y * FACE_W + x;
            if (a[i] == b[i]) continue;
            const bool ok = (a[i] == CONFIRM_SWAP(CONFIRM_GLYPH) || a[i] == CONFIRM_BLUE) &&
                            (b[i] == CONFIRM_SWAP(CONFIRM_GLYPH) || b[i] == CONFIRM_BLUE);
            CHECK(ok, "only the glyph changes, never the disc");
        }
    }
}

/* PAUSE IS TWO BARS AND PLAY IS ONE TRIANGLE, which is the one thing the child actually reads.
 * Counted by scanning the row through the disc's centre: the triangle crosses it as a single
 * run of glyph pixels, the bars as two separated ones. A test that merely asserted "some
 * pixels differ" would pass on a pause glyph that had come out as a solid block. */
static void test_pause_reads_as_two_bars_and_play_as_one_shape(void)
{
    static uint16_t fbt[FACE_W * FACE_H];
    const int over_h = FACE_H;
    const int cy = confirm_cy(over_h);
    const int glyph = (int)CONFIRM_SWAP(CONFIRM_GLYPH);

    for (int pass = 0; pass < 2; pass++) {
        memset(fbt, 0, sizeof(fbt));
        confirm_draw_transport(fbt, FACE_W, FACE_H, over_h, pass == 1, true, -1);
        int runs = 0;
        bool in_run = false;
        for (int x = 0; x < FACE_W / 2; x++) {
            const bool on = fbt[cy * FACE_W + x] == (uint16_t)glyph;
            if (on && !in_run) runs++;
            in_run = on;
        }
        if (pass == 0) {
            CHECK(runs == 1, "play is one shape across its centre");
        } else {
            CHECK(runs == 2, "pause is two bars across its centre");
        }
    }
}

/* THE COUNTS A HOLD MAY NOT MEAN "OPEN THE MENU", stated once so the renderer and this file
 * cannot drift. The menu is what a hold means at every other count — that is the whole point of
 * moving reboot and calibrate up — so this test is really about what is FREE. */
static void test_the_low_tap_counts_are_free_for_the_menu(void)
{
    /* Nought through four: a child poking the pet and then holding it. Every one of these must
       reach the grid, which means none of them may be claimed here. */
    for (int n = 0; n <= 4; n++) {
        CHECK(!gesture_reserved(n), "a hold after 0-4 taps belongs to the menu");
    }
    CHECK(gesture_reserved(GESTURE_TAPS_REBOOT), "five is the restart");
    CHECK(gesture_reserved(GESTURE_TAPS_CALIBRATE), "six is the calibration");
    CHECK(gesture_reserved(GESTURE_TAPS_FORM), "seven is the body swap");

    /* THE OWNER ASKED FOR THESE TWO NUMBERS BY NAME, so they are pinned as numbers rather than
       through the macros: a test written only in terms of the constants would follow them
       wherever they went and never notice they had moved. */
    CHECK(GESTURE_TAPS_REBOOT == 5, "restart is five presses then a hold");
    CHECK(GESTURE_TAPS_CALIBRATE == 6, "calibration is six presses then a hold");

    /* And nothing beyond the counter's own ceiling can be reserved, or it would be a gesture
       with no way to perform it — `gesture_poll` stops counting at GESTURE_TAPS_MAX. */
    for (int n = GESTURE_TAPS_MAX + 1; n <= GESTURE_TAPS_MAX + 4; n++) {
        CHECK(!gesture_reserved(n), "nothing above the ceiling is reachable");
    }
}

/* AND THE SEQUENCES STILL FIRE AT THEIR NEW LENGTHS — the renumbering is only safe if a real
 * five-tap and six-tap rhythm still reaches the action, rather than the counter topping out
 * somewhere on the way. */
static void test_the_moved_gestures_still_fire_end_to_end(void)
{
    gesture_t g;
    gesture_reset(&g);
    CHECK(do_sequence_n(&g, GESTURE_TAPS_REBOOT, 200, GESTURE_HOLD_MS + 200) == GESTURE_REBOOT,
          "five taps and a hold restarts");
    gesture_reset(&g);
    CHECK(do_sequence_n(&g, GESTURE_TAPS_CALIBRATE, 200, GESTURE_HOLD_MS + 200) ==
              GESTURE_CALIBRATE,
          "six taps and a hold calibrates");
    /* The counts a child actually produces reach a hold that does NOTHING here, which is what
       lets the renderer treat that hold as the menu. */
    for (int n = 0; n <= 4; n++) {
        gesture_reset(&g);
        CHECK(do_sequence_n(&g, n, 200, GESTURE_HOLD_MS + 200) == GESTURE_NONE,
              "a hold after 0-4 taps does no maintenance");
    }
}

static void test_the_qspi_command_word_matches_the_datasheet(void)
{
    /* Exactly the form on p.21, spelled out rather than reusing the macro's own expression:
       a test that restates the implementation proves only that C is deterministic. */
    const unsigned brightness = (0x02u << 24) | (0x51u << 8);
    const unsigned display_on = (0x02u << 24) | (0x29u << 8);
    CHECK(brightness == 0x02005100u, "brightness is 02h + {00, 51, 00}");
    CHECK(display_on == 0x02002900u, "display-on is 02h + {00, 29, 00}");
    /* The opcode byte is the whole of what was missing: without it the instruction is 0x00. */
    CHECK((brightness >> 24) == 0x02u, "the write opcode is present");
    CHECK((brightness & 0xFFu) == 0x00u, "and the low address byte is zero");
    /* The command survives in the middle byte, which is what a reader needs to see. */
    CHECK(((brightness >> 8) & 0xFFu) == 0x51u, "0x51 is still recoverable from the word");

    /* That the FIRMWARE still builds it this way is pinned from the backend suite, which
       already reads firmware source for the other cross-package couplings — this harness has
       no file reader and does not need one. */
}

static void test_the_who_grid_has_four_distinct_answers(void)
{
    const int over_h = FACE_H;
    const int top = sendto_cy_top(over_h), bottom = sendto_cy_bottom(over_h);

    CHECK(sendto_hit(CONFIRM_CX_CANCEL, top, over_h) == SENDTO_SISTER, "top left is the sister");
    CHECK(sendto_hit(CONFIRM_CX_SEND, top, over_h) == SENDTO_DAD, "top right is dad");
    CHECK(sendto_hit(CONFIRM_CX_CANCEL, bottom, over_h) == SENDTO_CANCEL, "bottom left exits");

    /* THE FOURTH CORNER IS THE PET, and pressing it starts the same conversation turn the wake
       phrase does — which matters most for the child who cannot get a phrase recognised at all. */
    CHECK(sendto_hit(CONFIRM_CX_SEND, bottom, over_h) == SENDTO_PET, "bottom right is the pet");

    /* THE GRID IS MODAL AND THE WHOLE BAND IS LIVE, which is the opposite of the tick and
       cross's rule and is right for the opposite reason: this menu was asked for by holding a
       button, there is nothing underneath it that a press could mean instead, and a press that
       resolved to nothing would just be the panel ignoring a child who aimed badly. The pet
       IS protected — but by `confirm_hit`, in the state where it is on screen. */
    CHECK(sendto_hit(FACE_W / 2, FACE_H / 2 - 40, over_h) != SENDTO_NONE,
          "there is nowhere inside the menu that does nothing");
}

static void test_the_who_grid_leaves_nowhere_to_miss(void)
{
    /* FOUR QUADRANTS, AND EVERY POINT IN THE BAND BELONGS TO ONE. The discs were tuned against
       a fingertip with dead bands between them; the children's aim is worse than that, and a
       press that resolves to nothing is indistinguishable from a panel that has stopped
       working. The menu is modal, so there is nothing underneath to poke by mistake. */
    const int over_h = FACE_H;
    for (int y = 0; y < over_h; y += 3) {
        for (int x = 0; x < FACE_W; x += 7) {
            const sendto_hit_t h = sendto_hit(x, y, over_h);
            const bool lower = y >= over_h / 2, right = x >= FACE_W / 2;
            const sendto_hit_t want = !lower ? (right ? SENDTO_DAD : SENDTO_SISTER)
                                             : (right ? SENDTO_PET : SENDTO_CANCEL);
            CHECK(h == want, "every point is its own quadrant");
        }
    }
    /* Nothing outside the band, which on a side-mounted panel is most of the frame. */
    CHECK(sendto_hit(-1, 10, over_h) == SENDTO_NONE, "off the left edge is nothing");
    CHECK(sendto_hit(FACE_W, 10, over_h) == SENDTO_NONE, "off the right edge is nothing");
    CHECK(sendto_hit(10, over_h, over_h) == SENDTO_NONE, "below the band is nothing");
}

static void test_the_who_grid_fits_a_side_mounted_panel(void)
{
    /* THE BAND, NOT THE FRAME. A side-mounted panel's overlay band is the SQUARE, so a grid
       measured from the frame's bottom would put its top row off the glass — the bug the
       caption and the label were both moved to avoid. Checked at the smallest band the
       firmware ever draws into. */
    /* `SQ` and `SQ_Y0` live in `display.c` rather than a header, so the band is spelled out
       here: the square a quarter turn preserves is FACE_W wide, centred in the frame, so the
       band runs from (FACE_H - FACE_W) / 2 to the bottom of that square. */
    const int over_h = (FACE_H - FACE_W) / 2 + FACE_W;
    CHECK(over_h == 408, "the side-mounted band is the square, 40..408");
    CHECK(sendto_cy_top(over_h) - CONFIRM_R >= 0, "the top row is on the glass");
    CHECK(sendto_cy_bottom(over_h) + CONFIRM_R <= over_h, "the bottom row is inside the band");
    CHECK(sendto_cy_top(over_h) < sendto_cy_bottom(over_h), "the top row is above the bottom");
}

static void test_the_who_grid_shares_the_learned_centre_line(void)
{
    /* The one control a child has been observed hitting reliably must not move: cancel sits
       exactly where the cross already was. */
    for (int over_h = (FACE_H - FACE_W) / 2 + FACE_W; over_h <= FACE_H; over_h++) {
        CHECK(sendto_cy_bottom(over_h) == confirm_cy(over_h), "cancel keeps the cross's line");
    }
}

static void test_the_who_grid_draws_two_faces_told_apart_by_where_the_hair_is(void)
{
    /* THE BUG THIS PINS WAS FOUND BY EYE, TWICE. The owner, on the second attempt: *"it kind
       of looks like the girl has a beard too."* She did — her hair was drawn as a mass below
       the face, which is exactly where a beard goes. The two icons are now told apart by WHERE
       the dark is, and that is what is checked here rather than how much of it there is. */
    const int over_h = FACE_H;
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    sendto_draw(fb, FACE_W, FACE_H, over_h);

    const int top = sendto_cy_top(over_h), bottom = sendto_cy_bottom(over_h);
    const int gx = CONFIRM_CX_CANCEL, dx = CONFIRM_CX_SEND;

    /* Both are faces: skin in the middle of each. */
    CHECK(fb[top * FACE_W + gx] == SENDTO_SKIN, "the girl has a face");
    CHECK(fb[top * FACE_W + dx] == SENDTO_SKIN, "the man has a face");

    /* HER CHIN IS BARE, HIS IS NOT. One column, straight down the middle of each face, just
       below the jaw: this single pair of samples is the whole of the owner's complaint. */
    const int chin = 22 * CONFIRM_R / 32;
    /* Neither dark hair NOR blonde: a blonde mass under her chin would read as a beard just as
       well as a brown one, which is the whole of what the owner caught. */
    CHECK(fb[(top + chin) * FACE_W + gx] != SENDTO_HAIR &&
              fb[(top + chin) * FACE_W + gx] != SENDTO_BLONDE,
          "the girl must NOT have a beard");
    CHECK(fb[(top + chin) * FACE_W + dx] == SENDTO_HAIR, "the man must have a beard");

    /* HER HAIR IS AT THE SIDES AND IT IS LONG: dark well out from the centre and well below
       the jaw, which is the cue his beard does not have. */
    int side = 0;
    for (int y = top; y <= top + CONFIRM_R; y++) {
        if (fb[y * FACE_W + gx - 13 * CONFIRM_R / 32] == SENDTO_BLONDE) side++;
    }
    CHECK(side > 8, "the girl's hair falls down her side");

    /* HIS BEARD HANGS PAST THE FACE, so the dark continues below where hers has stopped. */
    const int low = 27 * CONFIRM_R / 32;
    CHECK(fb[(top + low) * FACE_W + dx] == SENDTO_HAIR, "the beard hangs past the jaw");

    /* THE GLASSES. Dark on the bare band across his eyes, and nothing like it on hers. */
    int frames = 0;
    for (int x = dx - CONFIRM_R; x <= dx + CONFIRM_R; x++) {
        if (fb[(top - 5 * CONFIRM_R / 32) * FACE_W + x] == SENDTO_HAIR) frames++;
    }
    CHECK(frames >= 4, "the man is wearing glasses");

    /* SHE IS BLONDE WITH BLUE EYES, because these icons are pictures of two specific people:
       a picture that is not of them is a picture of somebody else. */
    int blonde = 0, blue = 0;
    for (int y = top - CONFIRM_R; y <= top + CONFIRM_R; y++) {
        for (int x = gx - CONFIRM_R; x <= gx + CONFIRM_R; x++) {
            const uint16_t px = fb[y * FACE_W + x];
            if (px == SENDTO_BLONDE) blonde++;
            if (px == SENDTO_BLUE_EYE) blue++;
        }
    }
    CHECK(blonde > 200, "her hair is blonde");
    CHECK(blue > 8, "her eyes are blue");
    /* And no blonde anywhere on his icon, or the two would read as the same person. */
    int his_blonde = 0;
    for (int y = top - CONFIRM_R; y <= top + CONFIRM_R; y++) {
        for (int x = dx - CONFIRM_R; x <= dx + CONFIRM_R; x++) {
            if (fb[y * FACE_W + x] == SENDTO_BLONDE) his_blonde++;
        }
    }
    CHECK(his_blonde == 0, "dad is not blonde");

    /* THE PET IS A ROBOT, bottom right: a silver head with lit eyes, which is what the owner
       asked for in place of the ostrich the panel wears by default. */
    int silver = 0, lit = 0;
    for (int y = bottom - CONFIRM_R; y <= bottom + CONFIRM_R; y++) {
        for (int x = dx - CONFIRM_R; x <= dx + CONFIRM_R; x++) {
            if (fb[y * FACE_W + x] == SENDTO_ROBOT) silver++;
            if (fb[y * FACE_W + x] == SENDTO_ROBOT_EYE) lit++;
        }
    }
    CHECK(silver > 400, "the robot has a head");
    CHECK(lit > 20, "and lit eyes");

    /* And cancel is untouched by any of it. */
    CHECK(fb[bottom * FACE_W + gx - CONFIRM_R + 4] == CONFIRM_RED, "cancel is still red");
}

static void test_the_tick_and_the_cross_split_the_bottom_half(void)
{
    /* QUADRANTS NOW, AND THE DEAD BAND IS GONE ON PURPOSE. It existed so a finger landing
       between the two discs did nothing rather than guessing — but the owner watched the twins
       use this and the real failure was the opposite one: *"the children's press accuracy is
       not great."* A miss that does nothing reads, to a four-year-old, as the panel ignoring
       them. Half the bottom of the glass each. */
    const int over_h = FACE_H;
    const int cy = confirm_cy(over_h);
    CHECK(confirm_hit(CONFIRM_CX_CANCEL, cy, over_h) == CONFIRM_CANCEL, "the cross cancels");
    CHECK(confirm_hit(CONFIRM_CX_SEND, cy, over_h) == CONFIRM_SEND, "the tick sends");

    /* EVERY point in the bottom half is one or the other; there is nowhere left to miss. */
    for (int y = over_h / 2; y < over_h; y++) {
        for (int x = 0; x < FACE_W; x += 7) {
            const confirm_hit_t h = confirm_hit(x, y, over_h);
            CHECK(h == (x < FACE_W / 2 ? CONFIRM_CANCEL : CONFIRM_SEND), "its own half");
        }
    }
    /* Including the point that used to be the dead band, which is where an excited finger
       aiming between two icons actually lands. */
    CHECK(confirm_hit(FACE_W / 2 - 1, cy, over_h) == CONFIRM_CANCEL, "the old dead band cancels");
    CHECK(confirm_hit(FACE_W / 2, cy, over_h) == CONFIRM_SEND, "and its other side sends");
}

/* THE TOP HALF IS STILL NOTHING, and that half of the old design was right. The pet is up there
   and a child talks to it while a recording runs; a stray palm on its face must not be able to
   send a half-finished message or throw one away. The reach grew to a quarter of the glass and
   stopped. */
static void test_the_pet_is_still_not_a_button(void)
{
    const int over_h = FACE_H;
    CHECK(confirm_hit(FACE_W / 2, over_h / 2 - 1, over_h) == CONFIRM_NONE, "just above the line");
    CHECK(confirm_hit(FACE_W / 2, FACE_H / 4, over_h) == CONFIRM_NONE, "the pet is not a button");
    CHECK(confirm_hit(0, 0, over_h) == CONFIRM_NONE, "nor the top corner");
    /* And nothing outside the band, which on a side-mounted panel is most of the frame. */
    CHECK(confirm_hit(-1, over_h - 1, over_h) == CONFIRM_NONE, "nor off the left edge");
    CHECK(confirm_hit(FACE_W, over_h - 1, over_h) == CONFIRM_NONE, "nor off the right");
    CHECK(confirm_hit(FACE_W / 4, over_h, over_h) == CONFIRM_NONE, "nor below the band");
}

/* ANCHORED TO THE BAND, NOT THE FRAME. A side-mounted panel draws its overlays in the square
   the quarter turn preserves, so the icons have to move with it — measured from the bottom of
   whatever band they are given, they land in its bottom third either way. A version that
   hardcoded the frame would put these off the edge of a turned panel, where a child would
   press glass that does nothing and a message would have no way out but silence. */
static void test_the_targets_follow_a_turned_panel(void)
{
    const int portrait = FACE_H;      /* the whole frame */
    const int square = 40 + 368;      /* SQ_Y0 + SQ, what a quarter turn keeps */
    CHECK(confirm_cy(portrait) != confirm_cy(square), "a turned panel puts them somewhere else");
    /* In the bottom third of whichever band, and inside it. */
    CHECK(confirm_cy(portrait) > portrait * 2 / 3, "portrait: in the bottom third");
    CHECK(confirm_cy(portrait) + CONFIRM_R <= portrait, "portrait: and on the glass");
    CHECK(confirm_cy(square) > square - (square - 40) / 3, "turned: in the bottom third");
    CHECK(confirm_cy(square) + CONFIRM_R <= square, "turned: and inside the square");
    /* The same press that sends on a portrait panel must not cancel on a turned one. */
    CHECK(confirm_hit(CONFIRM_CX_SEND, confirm_cy(square), square) == CONFIRM_SEND,
          "the tick is still the tick a quarter turn later");
}

static void test_a_failed_install_waits_out_its_backoff(void)
{
    const uint32_t backoff = 15u * 60u * 1000u;
    CHECK(cadence_retry_due(0, 0, backoff), "never having tried is always due");
    CHECK(cadence_retry_due(1000, 0, backoff), "and stays due whatever the clock says");
    CHECK(!cadence_retry_due(1000, 1, backoff), "a fresh attempt is not retried a second later");
    CHECK(!cadence_retry_due(backoff, 1, backoff), "nor one millisecond early");
    CHECK(cadence_retry_due(backoff + 1, 1, backoff), "and is due exactly on the backoff");
    CHECK(cadence_retry_due(backoff * 4, 1, backoff), "long past it, still due");
}

/* WRAP-SAFE, because the alternative is a panel that stops accepting updates for seven weeks.
   `esp_timer` is read into a uint32 of milliseconds here, which rolls over about every 49 days,
   and a panel in a bedroom is exactly the device that gets there.

   THE BUG THIS CATCHES is the plausible-looking guard `if (now_ms < last_ms) return false;` —
   "the clock went backwards, so don't retry". After a rollover `now` IS less than `last`, so
   that reads a due retry as a clock fault and blocks every update until the timer wraps again.
   Verified by writing it: the third assertion below fails against that version.

   It does NOT catch a signed difference, and the first draft of this comment claimed it did.
   `(int32_t)now - (int32_t)last` is the standard timer idiom and gives the right answer for any
   gap under 2^31; its problem is signed-overflow UB at the extremes, which is a reason to keep
   the subtraction unsigned but not something a value assertion can see. */
static void test_the_backoff_survives_a_clock_rollover(void)
{
    const uint32_t backoff = 15u * 60u * 1000u;
    const uint32_t before = 0xFFFFFF00u; /* moments from the top of the range */
    CHECK(!cadence_retry_due(before + 10u, before, backoff), "just after the attempt, not due");
    /* `now` has wrapped past zero; the elapsed time is small and unsigned arithmetic says so. */
    CHECK(!cadence_retry_due(0x00000100u, before, backoff), "a wrap is not a licence to retry");
    CHECK(cadence_retry_due(before + backoff + 1u, before, backoff),
          "and a genuine backoff across the wrap is still due");
}

static void test_slicing_a_period_does_not_move_its_end(void)
{
    const uint32_t period = 15u * 60u * 1000u + 3000u;
    const uint32_t slice_ms = 10u * 1000u;
    uint32_t left = period, total = 0, passes = 0;
    while (left > 0 && passes < period / slice_ms + 8) {
        const uint32_t slice = cadence_slice_ms(left, slice_ms);
        CHECK(slice > 0, "a slice is never zero while time remains");
        CHECK(slice <= left, "and never overshoots what is left, so the manifest is not late");
        CHECK(slice <= slice_ms, "nor outlasts the short cadence");
        left -= slice; /* safe: the CHECK above has proven it fits */
        total += slice;
        passes++;
    }
    CHECK(left == 0, "the loop drains the period rather than spinning");
    CHECK(total == period, "the slices sum to exactly the period, to the millisecond");
    CHECK(passes == period / slice_ms + 1, "a ragged period spends one extra, shorter pass");
}

/* The tail is the remainder rather than the period being rounded up to the next whole slice. */
static void test_the_tail_of_a_period_is_short(void)
{
    CHECK(cadence_slice_ms(3000, 10000) == 3000, "the tail is what is left, not a full slice");
    CHECK(cadence_slice_ms(10000, 10000) == 10000, "an exact fit is not shortened");
    CHECK(cadence_slice_ms(10001, 10000) == 10000, "and one past it is still a full slice");
}

/* Zero means "no short cadence", which is what an OFFLINE panel asks for: there is nobody to
   fetch settings from, so the retry should be one sleep rather than six wakeups a minute. */
static void test_no_short_cadence_sleeps_the_whole_remainder(void)
{
    CHECK(cadence_slice_ms(60000, 0) == 60000, "offline, the retry is a single sleep");
    CHECK(cadence_slice_ms(0, 10000) == 0, "and nothing left is nothing to wait for");
}

/* --- the backoff, and the fifteen minutes it replaces ------------------------------------- */

static void test_a_failing_box_is_asked_less_often_but_is_still_asked(void)
{
    /* THE BUG THIS REPLACES COST AN HOUR OF A THREE-SECOND CADENCE. `main.c` latched
       `box_answering = false` on the first failed settings fetch and then slept out the rest of
       the fifteen-minute period. On 2026-09-29 that fired on a box that was answering the panel's
       OTHER task every thirty seconds throughout, so the panel asked three times in an hour for
       settings it could have had — and the waiting count rides that same fetch, so a message that
       should land in three seconds would have landed in fifteen minutes. */
    const uint32_t base = 3u * 1000u;
    const uint32_t cap = 60u * 1000u;
    CHECK(cadence_backoff_ms(base, 0, cap) == base, "a box that answers is asked at the base rate");
    CHECK(cadence_backoff_ms(base, 1, cap) == 2 * base, "the first retry is one ordinary slice on");
    CHECK(cadence_backoff_ms(base, 2, cap) == 4 * base, "and it doubles from there");
    CHECK(cadence_backoff_ms(base, 3, cap) == 8 * base, "and again");
    CHECK(cadence_backoff_ms(base, 4, cap) == 16 * base, "and again, 48 s");
    CHECK(cadence_backoff_ms(base, 5, cap) == cap, "until the cap, which 32 s would overshoot");
    CHECK(cadence_backoff_ms(base, 9, cap) == cap, "and it stays there");

    /* THE PROPERTY THAT MATTERS, stated as the trade it is: a panel whose box is genuinely gone
       must not spend a period hammering it, and a panel whose box blinked must not lose the
       period. Counted over a real fifteen-minute cycle. */
    uint32_t spent = 0;
    int asks = 0;
    for (int fails = 0; spent < 15u * 60u * 1000u; fails++) {
        spent += cadence_backoff_ms(base, fails, cap);
        asks++;
    }
    CHECK(asks > 10 && asks < 25, "about seventeen asks a period, not three hundred and not one");

    /* Unbounded `fails` is the input here — a panel offline for a week climbs as high as its int
       goes — and an unguarded `1 << 32` is undefined behaviour, not a big number. */
    CHECK(cadence_backoff_ms(base, 31, cap) == cap, "a long outage saturates rather than shifting");
    CHECK(cadence_backoff_ms(base, 1000000, cap) == cap, "and stays saturated however long it is");
    CHECK(cadence_backoff_ms(base, -1, cap) == base, "a negative streak is no streak");
}

static void test_one_success_ends_the_backoff_immediately(void)
{
    /* The streak is CONSECUTIVE failures, so recovery is a step and not a climb back down: the
       panel that just heard from its box is a panel that should be asking every three seconds
       again, not in fifty. `reach_ok` is what resets it; this pins the arithmetic's half. */
    const uint32_t base = 3u * 1000u;
    CHECK(cadence_backoff_ms(base, 5, 60000) == 60000, "deep in a backoff");
    CHECK(cadence_backoff_ms(base, 0, 60000) == base, "one success and it is back to the base");
}

/* --- reach: what the panel could not get to, kept until it can say so --------------------- */

static void test_a_reason_survives_the_success_that_follows_it(void)
{
    /* THE WHOLE POINT, AND THE BUG IT FIXES. `s_set_err` was cleared on success so that reports
       described the CURRENT state — but a report only goes out at the end of a cycle, right
       after a fetch that succeeded, so the string was empty in every report ever sent. Tamsin's
       panel, with the fetch failing for an hour: `set_fails: 3, set_err: ""`. */
    reach_reset_for_test();
    reach_fail(REACH_SETTINGS, "connect", 1000);
    reach_ok(REACH_SETTINGS, 2000);

    int fails = 0;
    const char *err = "";
    uint32_t ago = 0;
    reach_faults(REACH_SETTINGS, &fails, &err, &ago, 5000);
    CHECK(fails == 1, "the count survives, as it always did");
    CHECK(strcmp(err, "connect") == 0, "and so does the reason, which is what was missing");
    CHECK(ago == 4000, "with its age, which is how a caller tells current from historical");
}

static void test_the_three_paths_are_counted_apart(void)
{
    /* THE SPLIT IS THE DIAGNOSIS. On 2026-09-29 the settings fetch failed for an hour while the
       jpanel poll, on another task, kept succeeding against the same box — and that is what ruled
       out the network and pointed at the panel. Merged into one counter it would have read as
       "some requests fail sometimes", which is not a finding. */
    reach_reset_for_test();
    reach_fail(REACH_SETTINGS, "connect", 1000);
    reach_fail(REACH_SETTINGS, "connect", 2000);
    reach_ok(REACH_POLL, 2500);
    reach_fail(REACH_TALK, "http-503", 3000);

    int sf = 0, pf = 0, tf = 0;
    const char *se = "", *pe = "", *te = "";
    reach_faults(REACH_SETTINGS, &sf, &se, NULL, 3000);
    reach_faults(REACH_POLL, &pf, &pe, NULL, 3000);
    reach_faults(REACH_TALK, &tf, &te, NULL, 3000);
    CHECK(sf == 2 && strcmp(se, "connect") == 0, "settings failed twice, with a reason");
    CHECK(pf == 0 && pe[0] == '\0', "the poll was fine, and says so with an empty reason");
    CHECK(tf == 1 && strcmp(te, "http-503") == 0, "and the conversation carries the status");
}

static void test_never_having_reached_the_box_is_not_zero_seconds_ago(void)
{
    /* A panel that has NEVER reached its box is a different fault from one that has gone quiet —
       a wrong key, a wrong URL, a box that has never been up — and reporting it as 0 would make
       it the healthiest-looking row on the page. */
    reach_reset_for_test();
    CHECK(reach_quiet_ms(50000) == REACH_NEVER, "never reached is never, not just now");
    reach_ok(REACH_POLL, 10000);
    CHECK(reach_quiet_ms(50000) == 40000, "and once it has, the clock is since the last success");

    /* ANY path counts, because the question is whether the panel can talk to the box at all. */
    reach_ok(REACH_TALK, 45000);
    CHECK(reach_quiet_ms(50000) == 5000, "a success on any path is a success");

    /* A failure does not make the box quieter or louder — only a success moves this. */
    reach_fail(REACH_SETTINGS, "connect", 49000);
    CHECK(reach_quiet_ms(50000) == 5000, "a failure is not a contact");
}

static void test_a_never_failed_path_reports_an_age_of_zero_and_says_so(void)
{
    /* `ago_ms` has no sentinel and does not need one: `fails == 0` is the unambiguous reading of
       "there has never been a failure", and a caller that reports the age without the count is
       the one making the mistake. Pinned so the pair is not split later. */
    reach_reset_for_test();
    int fails = 1;
    uint32_t ago = 999;
    const char *err = "x";
    reach_faults(REACH_TALK, &fails, &err, &ago, 60000);
    CHECK(fails == 0, "no failures");
    CHECK(ago == 0, "so no age");
    CHECK(err[0] == '\0', "and no reason, rather than a stale one");
}

static void test_the_fault_clocks_survive_a_rollover(void)
{
    /* A millisecond clock wraps at about 49 days, and a panel up seven weeks is exactly the one
       whose faults nobody has looked at. Unsigned subtraction throughout, like
       `cadence_retry_due` — a signed one would report a negative age as an enormous one. */
    reach_reset_for_test();
    const uint32_t before = 0xFFFFFF00u;
    reach_fail(REACH_POLL, "connect", before);
    reach_ok(REACH_POLL, before);
    const uint32_t after = before + 5000u; /* wraps */
    uint32_t ago = 0;
    reach_faults(REACH_POLL, NULL, NULL, &ago, after);
    CHECK(ago == 5000, "the failure was five seconds ago, across the wrap");
    CHECK(reach_quiet_ms(after) == 5000, "and so was the last contact");
}

/* ---- wsproto: the panel socket's framing, window and fallback ---------------------------- */

static void test_a_frame_id_round_trips_little_endian(void)
{
    /* The box reads it with `struct.unpack_from("<I", ...)`; the bytes, not just the round trip,
       are the contract. */
    uint8_t b[WSP_ID_BYTES];
    wsp_put_id(b, 0x11223344u);
    CHECK(b[0] == 0x44 && b[1] == 0x33 && b[2] == 0x22 && b[3] == 0x11, "little-endian on the wire");
    CHECK(wsp_get_id(b) == 0x11223344u, "and back");
    wsp_put_id(b, 0xFFFFFFFFu);
    CHECK(wsp_get_id(b) == 0xFFFFFFFFu, "the top of the range survives");
}

static void test_a_request_frame_is_the_json_the_box_parses(void)
{
    char out[256];
    const int n = wsp_req(out, sizeof(out), 7, "POST", "/jpanel/send?to=dad",
                          "application/octet-stream", "X-Jpanel-Sha256", "ab12", 960000, 0);
    CHECK(n > 0 && (size_t)n == strlen(out), "it fits and says how long it is");
    CHECK(strcmp(out, "{\"t\":\"req\",\"id\":7,\"m\":\"POST\",\"p\":\"/jpanel/send?to=dad\","
                      "\"h\":{\"Content-Type\":\"application/octet-stream\","
                      "\"X-Jpanel-Sha256\":\"ab12\"},\"len\":960000,\"win\":0}") == 0,
          "exactly the shape panel_ws.py reads");
    CHECK(wsp_req(out, sizeof(out), 1, "GET", "/endpoint/settings", NULL, NULL, NULL, 0, 4096) > 0,
          "no headers at all is fine");
    CHECK(strstr(out, "\"h\":{}") != NULL && strstr(out, "\"win\":4096") != NULL,
          "an empty header object, and the window");
}

static void test_a_request_frame_refuses_what_it_cannot_say_plainly(void)
{
    char out[256];
    CHECK(wsp_req(out, sizeof(out), 1, "GET", "/a\"b", NULL, NULL, NULL, 0, 0) == -1,
          "a quote would need escaping, and nothing the firmware sends should");
    CHECK(wsp_req(out, sizeof(out), 1, "GET", "/a\nb", NULL, NULL, NULL, 0, 0) == -1,
          "nor a control character");
    CHECK(wsp_req(out, 40, 1, "GET", "/endpoint/settings", NULL, NULL, NULL, 0, 0) == -1,
          "a frame that does not fit is refused, never sent truncated");
}

static void test_the_small_frames_are_spelled_right(void)
{
    char out[64];
    CHECK(wsp_ack(out, sizeof(out), 3, 8192) > 0 &&
              strcmp(out, "{\"t\":\"ack\",\"id\":3,\"n\":8192}") == 0, "ack");
    CHECK(wsp_cancel(out, sizeof(out), 3) > 0 && strcmp(out, "{\"t\":\"cancel\",\"id\":3}") == 0,
          "cancel");
    CHECK(wsp_hb(out, sizeof(out)) > 0 && strcmp(out, "{\"t\":\"hb\"}") == 0, "heartbeat");
}

static void test_a_frame_in_one_piece_yields_its_payload(void)
{
    uint8_t f[10];
    wsp_put_id(f, 42);
    memcpy(f + 4, "abcdef", 6);
    wsp_rx_t rx = {0};
    uint32_t id = 0;
    const uint8_t *p = NULL;
    CHECK(wsp_rx_feed(&rx, 0, f, 10, &id, &p) == 6, "six payload bytes");
    CHECK(id == 42 && memcmp(p, "abcdef", 6) == 0, "the right id and bytes");
}

static void test_a_frame_split_inside_its_id_still_finds_it(void)
{
    /* The receive buffer can cut a frame anywhere, including two bytes into the id. */
    uint8_t f[8];
    wsp_put_id(f, 0x01020304u);
    memcpy(f + 4, "wxyz", 4);
    wsp_rx_t rx = {0};
    uint32_t id = 0;
    const uint8_t *p = NULL;
    CHECK(wsp_rx_feed(&rx, 0, f, 2, &id, &p) == 0, "half an id is no payload yet");
    CHECK(wsp_rx_feed(&rx, 2, f + 2, 4, &id, &p) == 2, "the rest of the id and two bytes");
    CHECK(id == 0x01020304u && memcmp(p, "wx", 2) == 0, "assembled across the cut");
    CHECK(wsp_rx_feed(&rx, 6, f + 6, 2, &id, &p) == 2 && memcmp(p, "yz", 2) == 0 &&
              id == 0x01020304u, "and later pieces keep the id");
}

static void test_a_continuation_with_no_start_is_refused(void)
{
    wsp_rx_t rx = {0};
    uint32_t id = 0;
    const uint8_t *p = NULL;
    const uint8_t junk[4] = {1, 2, 3, 4};
    CHECK(wsp_rx_feed(&rx, 100, junk, 4, &id, &p) == -1, "a middle with no beginning");
    CHECK(wsp_rx_feed(&rx, 0, junk, 2, &id, &p) == 0, "a fresh frame starts over");
    CHECK(wsp_rx_feed(&rx, 3, junk, 1, &id, &p) == -1, "a piece that skips part of the id");
}

static void test_the_window_is_acked_at_half_and_never_twice(void)
{
    size_t acked = 0;
    CHECK(wsp_credit(1000, &acked, 8192) == 0, "a little drained is not worth a frame");
    CHECK(wsp_credit(4096, &acked, 8192) == 4096, "half the window drained is acked");
    CHECK(acked == 4096, "and remembered");
    CHECK(wsp_credit(4096, &acked, 8192) == 0, "the same bytes are not acked twice");
    CHECK(wsp_credit(9000, &acked, 8192) == 4904, "the next half, exactly what was drained");
    CHECK(wsp_credit(5, &acked, 0) == 0, "no window means nothing to ack");
}

static void test_the_window_never_lets_the_box_outrun_the_buffer(void)
{
    /* Model the box: it may have at most `granted - drained` bytes in flight. With acks at half,
       the most ever outstanding is the window itself — which is what lets the panel size its
       stream buffer to the window and never block the socket task on a full one. */
    const size_t win = 8192;
    size_t granted = win, sent = 0, drained = 0, acked = 0, worst = 0;
    for (int step = 0; step < 1000; step++) {
        const size_t room = granted - sent;
        const size_t n = room < 2044 ? room : 2044;
        sent += n;
        if (sent - drained > worst) worst = sent - drained;
        const size_t eat = (sent - drained) < 1500 ? (sent - drained) : 1500;
        drained += eat;
        granted += wsp_credit(drained, &acked, win);
    }
    CHECK(worst <= win, "nothing in flight beyond the window");
    CHECK(drained > 100000, "and it keeps flowing");
}

static void test_the_socket_falls_back_after_three_failures_and_comes_back(void)
{
    wsp_policy_t p;
    wsp_policy_init(&p);
    CHECK(wsp_policy_try_ws(&p, 0), "a fresh panel tries the socket");
    wsp_policy_failed(&p, 0, 1000);
    wsp_policy_failed(&p, 0, 2000);
    CHECK(!p.fallback && wsp_policy_try_ws(&p, 2000), "two failures are weather");
    wsp_policy_failed(&p, 0, 3000);
    CHECK(p.fallback && !wsp_policy_try_ws(&p, 3001), "three are a fallback");
    CHECK(!wsp_policy_try_ws(&p, 3000 + WSP_FALLBACK_RETRY_MS - 1), "held for the retry period");
    CHECK(wsp_policy_try_ws(&p, 3000 + WSP_FALLBACK_RETRY_MS), "then the socket is tried again");
    wsp_policy_up(&p);
    CHECK(!p.fallback && p.fails == 0, "and one success ends it");
}

static void test_a_box_with_no_socket_route_falls_back_at_once(void)
{
    /* A 404 on the upgrade is a box older than this firmware: not weather, and not worth three
       handshakes to learn. */
    wsp_policy_t p;
    wsp_policy_init(&p);
    wsp_policy_failed(&p, 404, 50);
    CHECK(p.fallback, "404 falls back on the first try");
    /* And 403 is what an old box ACTUALLY says: Starlette refuses an unrouted WebSocket so. */
    wsp_policy_init(&p);
    wsp_policy_failed(&p, 403, 50);
    CHECK(p.fallback, "403 falls back on the first try");
    wsp_policy_init(&p);
    wsp_policy_failed(&p, 502, 50);
    CHECK(!p.fallback, "a proxy's bad moment is weather, not a missing route");
}

static void test_a_retry_from_the_fallback_waits_for_a_quiet_moment(void)
{
    CHECK(!wsp_retry_quiet(100000, 99000, 0), "not a second after a request");
    CHECK(!wsp_retry_quiet(100000, 0, 1), "never while a request waits for the session");
    CHECK(wsp_retry_quiet(100000, 100000 - WSP_RETRY_QUIET_MS, 0), "after a quiet gap, yes");
    CHECK(!wsp_retry_quiet(1000u, 0xFFFFFF00u, 0), "and the gap is measured across the wrap");
}

static void test_the_fallback_clock_survives_a_rollover(void)
{
    wsp_policy_t p;
    wsp_policy_init(&p);
    wsp_policy_failed(&p, 404, 0xFFFFFF00u);
    CHECK(!wsp_policy_try_ws(&p, 0xFFFFFF00u + 1000u), "a second later, across the wrap, still held");
}

static void test_the_reconnect_backs_off_and_is_capped(void)
{
    CHECK(wsp_backoff_ms(0) == WSP_BACKOFF_MIN_MS && wsp_backoff_ms(1) == WSP_BACKOFF_MIN_MS,
          "the first retry is quick");
    CHECK(wsp_backoff_ms(2) == 2 * WSP_BACKOFF_MIN_MS, "and doubles");
    CHECK(wsp_backoff_ms(50) == WSP_BACKOFF_MAX_MS, "up to the cap, never past it");
}

static void test_the_socket_uri_comes_from_the_api_base(void)
{
    char out[128];
    CHECK(wsp_ws_uri(out, sizeof(out), "https://jbrain.local/api", "/endpoint/ws") > 0 &&
              strcmp(out, "wss://jbrain.local/api/endpoint/ws") == 0, "TLS stays TLS");
    CHECK(wsp_ws_uri(out, sizeof(out), "http://10.0.0.2:8000/api", "/endpoint/ws") > 0 &&
              strcmp(out, "ws://10.0.0.2:8000/api/endpoint/ws") == 0, "plain stays plain");
    CHECK(wsp_ws_uri(out, sizeof(out), "ftp://x", "/endpoint/ws") == -1, "nothing else");
    CHECK(wsp_ws_uri(out, 10, "https://jbrain.local/api", "/endpoint/ws") == -1, "nor truncated");
}

static void test_the_reason_says_more_than_connect(void)
{
    char out[96];
    CHECK(wsp_err_str(out, sizeof(out), "connect", 0x8006, -0x7780, 113, 0) > 0, "fits");
    CHECK(strcmp(out, "connect tls=0x8006 mbed=-0x7780 sock=113") == 0, "every nonzero field");
    CHECK(wsp_err_str(out, sizeof(out), "upgrade", 0, 0, 0, 403) > 0 &&
              strcmp(out, "upgrade hs=403") == 0, "and only those");
}

static void test_a_failure_with_nothing_to_say_keeps_the_last_real_reason(void)
{
    /* A caller that passes NULL or "" must not blank a name an earlier failure gave: the reason
       is the scarce thing here, and a later failure that cannot describe itself is not evidence
       that the earlier one did not happen. */
    reach_reset_for_test();
    reach_fail(REACH_TALK, "connect", 1000);
    reach_fail(REACH_TALK, NULL, 2000);
    reach_fail(REACH_TALK, "", 3000);
    int fails = 0;
    const char *err = "";
    uint32_t ago = 0;
    reach_faults(REACH_TALK, &fails, &err, &ago, 3000);
    CHECK(fails == 3, "all three are counted");
    CHECK(strcmp(err, "connect") == 0, "and the one reason anybody gave is kept");
    CHECK(ago == 0, "with the age of the most recent failure, not of the named one");
}

static void test_the_streak_is_consecutive_and_the_total_is_not(void)
{
    /* Two different jobs: the STREAK drives the backoff and must forget, the TOTAL is the report
       and must not. Conflating them would either report a wrong count or back off from a box
       that recovered hours ago. */
    reach_reset_for_test();
    for (int i = 0; i < 4; i++) reach_fail(REACH_SETTINGS, "connect", (uint32_t)(i * 1000));
    CHECK(reach_streak(REACH_SETTINGS) == 4, "four in a row");
    reach_ok(REACH_SETTINGS, 5000);
    CHECK(reach_streak(REACH_SETTINGS) == 0, "and a success ends the run");
    int fails = 0;
    reach_faults(REACH_SETTINGS, &fails, NULL, NULL, 5000);
    CHECK(fails == 4, "but the total remembers every one of them");
}

static void test_a_bad_path_is_ignored_rather_than_scribbling(void)
{
    /* The enum comes from calling code, and an out-of-range index would write past a four-entry
       array of pointers. Cheap to bound, and the alternative is a corruption whose symptom is a
       garbage reason string in a telemetry report. */
    reach_reset_for_test();
    reach_fail((reach_path_t)REACH_PATHS, "nope", 1000);
    reach_fail((reach_path_t)-1, "nope", 1000);
    reach_ok((reach_path_t)99, 1000);
    CHECK(reach_streak((reach_path_t)REACH_PATHS) == 0, "an unknown path has no streak");
    CHECK(reach_quiet_ms(2000) == REACH_NEVER, "and a bad success is not a contact");
    int fails = 0;
    reach_faults(REACH_SETTINGS, &fails, NULL, NULL, 2000);
    CHECK(fails == 0, "and no real path was touched");
}

static void test_the_dim_fraction_is_the_boxs_to_choose(void)
{
    CHECK(screen_level(200, SCREEN_DIM, 25) == 50, "a quarter is what it always was");
    CHECK(screen_level(200, SCREEN_DIM, 10) == 20, "and a bedroom can ask for a tenth");
    CHECK(screen_level(200, SCREEN_DIM, 100) == 200, "100% is no dimming, not an error");
    /* THE CLAMPS, which matter because this runs on whatever a box sent. A negative would
       underflow the cast and a screen meant to dim would come back black or bright. */
    CHECK(screen_level(200, SCREEN_DIM, -5) >= SCREEN_DIM_FLOOR, "a negative cannot black it out");
    CHECK(screen_level(200, SCREEN_DIM, 500) <= 200, "nor can an absurd one brighten it");
    /* The floor still only ever lifts a rounding-to-zero, never raises a genuinely dim screen. */
    CHECK(screen_level(4, SCREEN_DIM, 1) == 4, "an already-dim panel is left alone");
    CHECK(screen_level(0, SCREEN_DIM, 50) == 0, "and an off one stays off");
}

/* ---- the caption ticker -------------------------------------------------------------- */

static void test_caption_starts_empty_and_silent(void)
{
    caption_t c;
    caption_reset(&c);
    CHECK(caption_idle(&c), "nothing to show at boot");
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    caption_draw(&c, fb, FACE_W, FACE_H, 0xFFFF);
    CHECK(non_black() == 0, "and nothing drawn");
}

static void test_the_ticker_draws_nothing_of_its_own(void)
{
    /* THIS REPLACES `test_caption_indicator_tracks_the_microphone`, which asserted that an
       open microphone is always indicated. That was the right assertion for a feature that no
       longer exists: the owner had the dot removed (0.2.66), so the property to hold now is
       the opposite one — with no phrase to show, this row is empty, and the pet underneath it
       is untouched. A leftover pixel from a removed feature is exactly the kind of thing that
       survives a deletion. */
    caption_t c;
    caption_reset(&c);
    for (int i = 0; i < 60; i++) caption_tick(&c, (uint32_t)(i * 40), FACE_W);
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    caption_draw(&c, fb, FACE_W, FACE_H, 0xFFFF);
    CHECK(non_black() == 0, "an idle ticker draws nothing at all");

    /* And it still draws the thing it is for. */
    CHECK(caption_say(&c, "HELLO"), "a phrase is accepted");
    caption_tick(&c, 2400, FACE_W);
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    caption_draw(&c, fb, FACE_W, FACE_H, 0xFFFF);
    CHECK(non_black() > 0, "but a phrase still reaches the glass");
}

static void test_caption_scrolls_and_drains(void)
{
    caption_t c;
    caption_reset(&c);
    CHECK(caption_say(&c, "PLAY PEEKABOO"), "a phrase is accepted");
    CHECK(!caption_idle(&c), "and is now pending");

    /* It must ARRIVE, travel, and LEAVE. A ticker that never empties leaves a word parked
       across the bottom sixth of a 29 mm panel forever. */
    uint32_t t = 0;
    int seen = 0;
    for (int i = 0; i < 1000 && !caption_idle(&c); i++) {
        t += 40;
        caption_tick(&c, t, FACE_W);
        memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
        caption_draw(&c, fb, FACE_W, FACE_H, 0xFFFF);
        if (non_black() > 0) seen++;
    }
    CHECK(caption_idle(&c), "the ticker drains");
    CHECK(seen > 25, "and the text was on the glass long enough to read");
    CHECK(t < 40000u, "without taking the better part of a minute");
}

static void test_caption_is_bounded_by_a_talkative_room(void)
{
    /* Nothing here may grow without limit, and nothing may corrupt: this is fed by whatever
       a room says for as long as it says it. */
    caption_t c;
    caption_reset(&c);
    int taken = 0;
    for (int i = 0; i < 200; i++) {
        if (caption_say(&c, "MAKE A RUDE NOISE")) taken++;
        CHECK(c.len <= CAPTION_MAX, "the buffer never overruns");
        CHECK(c.buf[c.len] == '\0', "and stays a string");
    }
    CHECK(taken > 0 && taken < 200, "a full ticker refuses rather than dropping what is on screen");

    /* And it CATCHES UP: a backlog scrolls faster than a single phrase, or the last thing
       said arrives after the child has stopped looking. */
    caption_t one;
    caption_reset(&one);
    caption_say(&one, "WAVE HELLO");
    CHECK(caption_speed(&c, FACE_W) > caption_speed(&one, FACE_W),
          "a long backlog drains faster than a short one");
}

static void test_caption_survives_a_stalled_clock(void)
{
    /* `now_ms` comes from the render loop, which the OTA path and the calibration routine can
       both hold for seconds. A resumed clock must not teleport the text. */
    caption_t c;
    caption_reset(&c);
    caption_say(&c, "DO A DANCE");
    caption_tick(&c, 1000, FACE_W);
    const float before = c.scrolled;
    caption_tick(&c, 31000, FACE_W); /* thirty seconds later */
    CHECK(c.scrolled == before, "a long stall advances nothing");
    caption_tick(&c, 31040, FACE_W);
    CHECK(c.scrolled > before, "and the next ordinary frame resumes");
}

static void test_caption_ignores_nonsense(void)
{
    caption_t c;
    caption_reset(&c);
    CHECK(!caption_say(&c, ""), "an empty phrase is not a phrase");
    CHECK(!caption_say(&c, NULL), "nor is nothing at all");
    CHECK(caption_idle(&c), "and neither put anything in the ticker");
    caption_reset(NULL);
    caption_tick(NULL, 0, FACE_W);
    caption_draw(NULL, fb, FACE_W, FACE_H, 0);
    CHECK(caption_idle(NULL), "a null ticker is an empty one, not a crash");
}

static void test_the_font_can_spell_the_vocabulary(void)
{
    /* THE TICKER IS THE FEATURE. A glyph the font lacks renders as a blank of the right
       width, so a missing letter would show as a gap in the middle of a word — legible as
       "broken", never as the word. Every character the panel can be told to say must have
       one, uppercased as `speech.c` publishes it. */
    const vocab_t *v = vocab_all();
    for (int i = 0; i < vocab_count(); i++) {
        for (const char *p = v[i].phrase; *p; p++) {
            char up[2] = {(char)toupper((unsigned char)*p), '\0'};
            if (up[0] == ' ') continue;
            memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
            font_draw(fb, FACE_W, FACE_H, 10, 10, 2, up, 0xFFFF);
            CHECK(non_black() > 0, "every letter in the vocabulary has a glyph");
        }
    }
}

static void test_the_font_can_spell_what_the_screen_says(void)
{
    /* THE SAME ARGUMENT AS THE VOCABULARY ABOVE, FOR THE OTHER HALF OF THE GLASS, and it earns its
       own test because it has already caught a change: the waiting count became a POSITION —
       `2/3` — and the font had 44 glyphs and no `/`. An unknown character draws a blank cell of the
       right width, so `2/3` would have rendered as `2 3` and read as two numbers.
     *
       Every string `display.c` hands to `font_draw` is listed here, including the format
       characters, because a literal that only appears in a `snprintf` is exactly the one nobody
       remembers to check. `vocab` covers what the panel HEARS; this covers what it SAYS. */
    static const char *SAID[] = {
        /* The notice, the badge and the playback numeral. */
        "- SWIPE -", "TAP TO HEAR", "SENT YOU ONE", "0123456789/",
        /* The recording indicator and the grid. */
        "TO DAD", "MESSAGE", "SOMEONE",
        /* The sleeping animal, the version label's separators, and the failure words. */
        "ZZZ", "0.3.33", "v", "-",
    };
    for (unsigned i = 0; i < sizeof(SAID) / sizeof(SAID[0]); i++) {
        for (const char *p = SAID[i]; *p; p++) {
            if (*p == ' ') continue;
            char one[2] = {*p, '\0'};
            memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
            font_draw(fb, FACE_W, FACE_H, 10, 10, 2, one, 0xFFFF);
            CHECK(non_black() > 0, "every character the screen draws has a glyph");
        }
    }
}

static void test_the_font_glyphs_are_distinct(void)
{
    /* Copy-paste is the failure mode of a hand-entered bitmap table, and two letters sharing
       a shape is invisible until someone reads a word on the glass. */
    /* THE PUNCTUATION IS IN HERE TOO, and `/` is why: it was added for `2/3` and the nearest
       shapes in the table are `-` and `1`, either of which it could plausibly have been typed as.
       `v` is the font's one lowercase letter and is deliberately not `V`. */
    static const char *SET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/-.,'?!v";
    uint16_t *seen = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(seen != NULL, "scratch frame allocated");
    for (const char *a = SET; *a; a++) {
        char sa[2] = {*a, '\0'};
        memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
        font_draw(fb, FACE_W, FACE_H, 10, 10, 1, sa, 0xFFFF);
        memcpy(seen, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
        for (const char *b = a + 1; *b; b++) {
            char sb[2] = {*b, '\0'};
            memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
            font_draw(fb, FACE_W, FACE_H, 10, 10, 1, sb, 0xFFFF);
            CHECK(memcmp(seen, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t)) != 0,
                  "no two glyphs draw the same shape");
        }
    }
    free(seen);
}

/* ── 0.4.4: the row-run disc and limb against the per-pixel loops they replaced ──────────────── */

static void ref_px(uint16_t *fb, int x, int y, uint16_t c)
{
    if (x >= 0 && x < FACE_W && y >= 0 && y < FACE_H) fb[y * FACE_W + x] = c;
}

static void ref_fill_circle(uint16_t *fb, int cx, int cy, int r, uint16_t c)
{
    for (int j = -r; j <= r; j++)
        for (int i = -r; i <= r; i++)
            if (i * i + j * j <= r * r) ref_px(fb, cx + i, cy + j, c);
}

static void ref_draw_limb(uint16_t *fb, int x, int y, float deg, int len, int w, uint16_t c)
{
    const float a = deg * (float)M_PI / 180.0f;
    const float ex = -sinf(a), ey = cosf(a);
    for (int i = 0; i <= len; i++) {
        ref_fill_circle(fb, x + (int)lrintf(ex * (float)i), y + (int)lrintf(ey * (float)i), w / 2, c);
    }
    ref_fill_circle(fb, x + (int)lrintf(ex * (float)len), y + (int)lrintf(ey * (float)len),
                    (int)(w * 0.62f), c);
}

/* Same pixels, every one: a sweep of radii and positions for the disc, and of angle, length,
   width and position for the limb, including limbs that leave the glass on every side. The
   background is a pattern, so a pixel written that should not be is caught as surely as one
   missed. */
static void test_row_runs_match_the_pixel_loops(void)
{
    static uint16_t a[FACE_W * FACE_H], b[FACE_W * FACE_H];
    int bad = 0, cases = 0;
    for (int r = 0; r <= 70; r += (r < 12 ? 1 : 7)) {
        for (int k = 0; k < 9; k++) {
            const int cx = (int[]){0, 5, 183, 367, 380, -20, 200, 100, 300}[k];
            const int cy = (int[]){0, 447, 224, 3, 460, 100, -30, 440, 10}[k];
            for (size_t p = 0; p < FACE_W * FACE_H; p++) a[p] = b[p] = (uint16_t)(p * 2654435761u);
            ref_fill_circle(a, cx, cy, r, 0xBEEF);
            face_fill_circle(b, cx, cy, r, 0xBEEF);
            cases++;
            if (memcmp(a, b, sizeof(a)) != 0) bad++;
        }
    }
    uint32_t seed = 12345;
    for (int n = 0; n < 1500; n++) {
        seed = seed * 1103515245u + 12345u;
        const float deg = (float)(seed % 3600) / 10.0f - 180.0f;
        seed = seed * 1103515245u + 12345u;
        const int len = (int)(seed % 220) - 4; /* a few negative, as the clip may produce */
        seed = seed * 1103515245u + 12345u;
        const int w = (int)(seed % 40);
        seed = seed * 1103515245u + 12345u;
        const int x = (int)(seed % (FACE_W + 120)) - 60;
        seed = seed * 1103515245u + 12345u;
        const int y = (int)(seed % (FACE_H + 120)) - 60;
        for (size_t p = 0; p < FACE_W * FACE_H; p++) a[p] = b[p] = (uint16_t)(p * 40503u + n);
        ref_draw_limb(a, x, y, deg, len, w, 0x1234);
        face_draw_limb(b, x, y, deg, len, w, 0x1234);
        cases++;
        if (memcmp(a, b, sizeof(a)) != 0) {
            if (bad < 5) {
                fprintf(stderr, "limb differs: x=%d y=%d deg=%.1f len=%d w=%d\n", x, y,
                        (double)deg, len, w);
            }
            bad++;
        }
    }
    CHECK(bad == 0, "the row-run disc and limb draw exactly the pixels the per-pixel loops did");
    CHECK(cases > 1500, "over the whole sweep");
}


/* ---- the round glass's rim bands (rim.c) ---- */

/* Every corner of every turned band is on the round glass, and inside the frame the blit sends:
   a band that crossed the rim would cut its own letters, which is the fault it exists to fix. */
static void test_rim_bands_sit_inside_the_circle(void)
{
    const float R = GLASS_ROUND_SIDE / 2.0f;
    for (int b = 0; b < RIM_BANDS; b++) {
        const rim_geom_t *g = rim_geom((rim_band_t)b);
        const float a = (float)g->rot_deg * (float)M_PI / 180.0f;
        for (int k = 0; k < 4; k++) {
            const float u = (k & 1 ? 0.5f : -0.5f) * (float)g->sw;
            const float v = (k & 2 ? 0.5f : -0.5f) * (float)g->sh;
            const float fx = (float)g->cx + u * cosf(a) - v * sinf(a);
            const float fy = (float)g->cy + u * sinf(a) + v * cosf(a);
            const float gx = fx + GLASS_ROUND_OX, gy = fy + GLASS_ROUND_OY;
            CHECK(hypotf(gx - R, gy - R) <= R + 0.5f, "a rim band corner is on the round glass");
            CHECK(fx > -1.0f && fx < FACE_W + 1.0f && fy > -1.0f && fy < FACE_H + 1.0f,
                  "a rim band lands inside the frame");
        }
    }
}

/* The band draws where the glass shows it, not where the corner was, and black is transparent:
   a pixel the band leaves dark keeps whatever the pet put there. */
static void test_rim_text_moves_the_corner_and_keeps_the_pet(void)
{
    const uint16_t pet = 0x1234, ink = 0xFFFF;
    for (int i = 0; i < FACE_W * FACE_H; i++) fb[i] = pet;
    rim_text(fb, RIM_TOP_LEFT, 0, 16, 18, 2, "QUORRA", ink);
    int lit = 0, in_corner = 0, kept = 0;
    for (int y = 0; y < FACE_H; y++) {
        for (int x = 0; x < FACE_W; x++) {
            if (fb[y * FACE_W + x] == ink) {
                lit++;
                if (x < 12 && y < 12) in_corner++;
            } else if (fb[y * FACE_W + x] == pet) {
                kept++;
            }
        }
    }
    CHECK(lit > 100, "the name is drawn through the band");
    CHECK(in_corner == 0, "nothing of it is left in the corner the circle hides");
    CHECK(lit + kept == FACE_W * FACE_H, "the band's black never paints over the pet");
    const rim_geom_t *g = rim_geom(RIM_TOP_LEFT);
    CHECK(rim_hit(RIM_TOP_LEFT, 0, g->cx, g->cy, 0), "the band's centre is a hit");
    CHECK(!rim_hit(RIM_TOP_LEFT, 0, FACE_W / 2, FACE_H / 2, 14), "the pet's middle is not");
}

/* The name is level, every lit pixel on the round glass, clear of the pet at rest and behind him
   when he reaches up: slanted along the rim it made a pet standing straight look tilted (owner,
   2026-12-25), and centred at the top it sat on the crest. */
static void test_the_round_name_is_level_inside_the_circle(void)
{
    static uint16_t pet[FACE_W * FACE_H];
    const uint16_t ink = 0xFFFF;
    const char *names[] = {"QUORRA", "TAMSIN QU", "QUORRA TAMSIN QQ"}; /* 6, 9, 16 letters */
    for (int k = 0; k < 3; k++) {
        memset(fb, 0, sizeof(uint16_t) * FACE_W * FACE_H);
        rim_level_text(fb, 0, 2, names[k], ink);
        int lit = 0, off_glass = 0, rows_lo = FACE_H, rows_hi = -1;
        for (int y = 0; y < FACE_H; y++) {
            for (int x = 0; x < FACE_W; x++) {
                if (fb[y * FACE_W + x] != ink) continue;
                lit++;
                const float gx = (float)(x + GLASS_ROUND_OX) - GLASS_ROUND_SIDE / 2.0f;
                const float gy = (float)(y + GLASS_ROUND_OY) - GLASS_ROUND_SIDE / 2.0f;
                if (gx * gx + gy * gy > (GLASS_ROUND_SIDE / 2.0f) * (GLASS_ROUND_SIDE / 2.0f)) {
                    off_glass++;
                }
                if (y < rows_lo) rows_lo = y;
                if (y > rows_hi) rows_hi = y;
            }
        }
        CHECK(lit > 50, "the name is drawn");
        CHECK(rows_lo >= RIM_LEVEL_Y && rows_hi < RIM_LEVEL_Y + FONT_H * 2,
              "it is one level line, not a slant");
        CHECK(off_glass == 0, "it is wholly on the round glass, up to 16 letters");
        if (k == 2) continue; /* past 9 letters it may reach the crest */
        int over = 0;
        for (int f = 0; f < FORM_COUNT; f++) {
            for (int bob = -6; bob <= 6; bob += 3) {
                face_state_t st;
                face_rest(&st);
                st.form = f;
                st.bob = (float)bob;
                memset(pet, 0, sizeof(pet));
                face_draw(pet, 0, &st);
                for (int i = 0; i < FACE_W * FACE_H; i++) over += fb[i] == ink && pet[i] != 0;
            }
        }
        CHECK(over == 0, "a name of up to 9 letters never lands on the pet at rest");
    }
    /* A jump or a tilt brings the head up into the name's row: the pet stays in front. */
    for (int i = 0; i < FACE_W * FACE_H; i++) fb[i] = (i & 1) ? 0x1234 : 0;
    rim_level_text(fb, 0, 2, "QUORRA TAMSIN QQ", ink);
    int painted_over = 0, drawn = 0;
    for (int i = 0; i < FACE_W * FACE_H; i++) {
        painted_over += (i & 1) && fb[i] != 0x1234;
        drawn += fb[i] == ink;
    }
    CHECK(painted_over == 0 && drawn > 50, "the name goes behind the pet, never over it");
    CHECK(rim_level_hit(0, 60, RIM_LEVEL_Y + 7, 0, 2, "QUORRA"), "the name is a hit");
    CHECK(!rim_level_hit(0, FACE_W / 2, 20, 14, 2, "QUORRA"), "the crest is not");
    CHECK(!rim_level_hit(0, FACE_W / 2, FACE_H / 2, 14, 2, "QUORRA"), "the pet's middle is not");
}

/* The 1.75C has no expander at 0x20 and its master clock on 16; with the 1.75's 42 driven
   instead, the first unit's codecs took every setting and played and heard nothing. */
static void test_the_round_master_clock_follows_the_board(void)
{
    CHECK(board_round_mclk_gpio(1) == 42, "the 1.75, with its expander, clocks on 42");
    CHECK(board_round_mclk_gpio(0) == 16, "the 1.75C, without one, clocks on 16");
}

#if JP_ROUND
/* On its side the game's field starts lower in the frame, and the score's band moves down with
   it: drawn at the field's top through a band left at the frame's top, it fell below the band and
   was clipped to nothing. Two scores must draw two different pictures. */
static void test_round_score_survives_the_panel_on_its_side(void)
{
    face_set_fit((float)ORIENT_SQ / (float)FACE_H, ORIENT_SQ_Y0 + (int)(ORIENT_SQ * 0.545f));
    float hw, hh;
    face_game_field(&hw, &hh);
    game_t g;
    game_reset(&g);
    game_start_as(&g, GAME_JET, 0, 21u, 0.0f, 20.0f);
    uint32_t t = 0;
    for (; t <= GAME_WALK_MS + 40; t += 40) game_step(&g, t, 40, 0, 0, hw, hh);
    g.phase = GAME_PLAY;
    face_state_t st;
    face_rest(&st);
    st.game = &g;
    st.game_ms = t;
    uint16_t *a = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(a != NULL, "second framebuffer allocated");
    g.score = 1;
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    face_draw(fb, 0, &st);
    memcpy(a, fb, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    g.score = 888;
    memset(fb, 0, (size_t)FACE_W * FACE_H * sizeof(uint16_t));
    face_draw(fb, 0, &st);
    int differ = 0;
    for (int i = 0; i < FACE_W * FACE_H; i++) differ += a[i] != fb[i];
    CHECK(differ > 50, "on its side the round glass still shows the score");
    free(a);
    face_set_fit(1.0f, -1);
}
#endif

/* The other band, the one with two lines, lies the other way along the other side. */
static void test_rim_bands_mirror_each_other(void)
{
    const rim_geom_t *l = rim_geom(RIM_TOP_LEFT), *r = rim_geom(RIM_TOP_RIGHT);
    CHECK(l->rot_deg < 0 && r->rot_deg > 0, "the two bands turn opposite ways");
    CHECK(l->cx < FACE_W / 2 && r->cx > FACE_W / 2, "left is left and right is right");
    CHECK(l->cy < FACE_H / 4 && r->cy < FACE_H / 4, "both stay at the top");
}

int main(void)
{
    fb = malloc((size_t)FACE_W * FACE_H * sizeof(uint16_t));
    CHECK(fb != NULL, "framebuffer allocated");

    test_row_runs_match_the_pixel_loops();
    test_emotion_mirror();
    test_emotion_asymmetry();
    test_emotion_distinct();
    test_emotion_bad_key();
    test_approach();
    test_idle_never_still();
    test_gag_has_a_hold();
    test_peekaboo();
    test_every_action_moves();
    test_pick_always_answers();
    test_cooldown_suppresses_recency();
    test_pool_spreads();
    test_penalty();
    test_the_default_form_is_the_ostrich();
    test_both_forms_draw_and_differ();
    test_draw_produces_a_robot();
    test_every_face_and_action_draws();
    test_every_action_changes_the_picture();
    test_peekaboo_covers_the_eyes();
    test_the_caption_does_not_black_out_the_pet();
    test_the_side_mounted_fit_stays_in_the_square();
    test_a_quarter_turn_is_a_permutation();
    test_a_tap_lands_where_the_pixel_it_touched_came_from();
    test_the_zones_follow_the_scaled_figure();
    test_the_lean_limits_are_the_room_that_exists();
    test_the_square_slides_into_the_bands_with_one_mapping();
    test_a_shake_is_several_jerks_not_one_bump();
    test_dizzy_sits_down_and_love_shows_hearts();
    test_dizzy_and_love_last_twice_as_long_at_the_same_speed();
    test_tickle_tickle_makes_him_laugh_and_laugh_again();
    test_a_meal_is_three_bites_of_a_cookie();
    test_a_snack_is_one_of_eight_and_never_the_same_twice();
    test_one_fart_in_ten_goes_on_for_seven_seconds();
    test_eight_poops_each_its_own();
    test_tickled_out_he_farts_and_sits_dazed();
    test_cue_voices_match_their_fourier_series();
    test_happy_birthday_sings_with_a_hat_and_confetti();
    test_the_dodging_game();
    test_jetpack_walks_in_and_flies_on_the_tilt();
    test_jetpack_edges_are_safe();
    test_jetpack_pipes_jump_and_a_world_leads_to_the_next();
    test_jetpack_each_world_brings_its_own_kind();
    test_jetpack_every_obstacle_can_hit_and_be_passed();
    test_jetpack_rocks_drop_as_he_nears();
    test_jetpack_a_bump_and_a_retry();
    test_jetpack_draws_each_world_inside_its_field();
    test_three_meals_in_a_minute_and_he_has_to_go();
    test_the_head_rights_itself_against_the_tilt();
    test_the_righted_head_turns_its_eyes_and_beak_too();
    test_the_case_geometry_is_the_case();
    test_the_mouth_moves_only_while_talking();
    test_the_open_mouth_is_the_smile_opening();
    test_the_shuffle_is_driven_by_distance_not_by_a_clock();
    test_the_orientation_needs_a_band_crossed_on_purpose();
    test_an_empty_ring_and_a_full_one_are_not_the_same_answer();
    test_what_goes_in_comes_out_in_order_across_the_wrap();
    test_a_partial_write_reports_what_it_took();
    test_a_lone_byte_is_refused_so_the_caller_must_carry_it();
    test_a_read_run_never_crosses_the_seam();
    test_an_empty_ring_offers_nothing_rather_than_garbage();
    test_the_cursors_survive_their_own_wrap();
    test_a_reset_empties_it_without_touching_the_bytes();
    test_the_screen_only_ever_gets_darker_with_time();
    test_each_stage_arrives_exactly_when_it_says();
    test_a_long_night_does_not_wrap_back_to_a_lit_screen();
    test_the_battery_panel_dims_at_five_and_switches_off_at_seven();
    test_sleeping_never_makes_the_screen_brighter();
    test_dim_is_dimmer_but_still_a_visible_pet();
    test_a_still_panel_is_not_moving();
    test_a_hand_picking_it_up_is_movement();
    test_movement_does_not_overflow_at_full_scale();
    test_the_bird_moves_between_frames();
    test_the_three_dances_differ_on_the_bird();
    test_the_bird_keeps_its_head_on_its_neck();
    test_the_blush_lands_on_the_face();
    test_the_gag_puff_shows_on_both_forms();
    test_blink_is_a_line_not_a_hole();
    test_samples_need_agreement_not_just_count();
    test_samples_use_the_median_not_the_mean();
    test_samples_recover_from_a_bad_start();
    test_samples_always_yield_something();
    test_samples_beat_single_taps_on_a_noisy_panel();
    test_agreement_removes_the_bad_tail();
    test_calib_identity_until_built();
    test_calib_exact_at_the_knots();
    test_calib_corrects_the_edges();
    test_calib_extends_past_the_outer_targets();
    test_calib_is_monotone_everywhere();
    test_calib_rejects_a_folded_grid();
    test_calib_round_trips_through_nvs();
    test_zones_hit_the_right_parts();
    test_zones_follow_the_flip();
    test_zones_follow_the_lean();
    test_every_zone_is_reachable();
    test_every_pool_answers();
    test_gesture_happy_path();
    test_gesture_hold_alone_does_nothing();
    test_gesture_slow_taps_do_not_count();
    test_gesture_long_taps_do_not_count();
    test_gesture_release_abandons();
    test_gesture_fires_once();
    test_gesture_child_mashing();
    test_gesture_selects_by_tap_count();
    test_gesture_five_taps_survive_the_reboot_threshold();
    test_gesture_no_cue_for_a_count_that_does_nothing();
    test_gesture_cue();
    test_vocab_phrases_are_sayable();
    test_send_phrases_are_tell_plus_a_distinct_recipient();
    test_vocab_has_no_ambiguity();
    test_vocab_arguments_are_real();
    test_the_way_out_is_the_word_a_child_would_actually_say();
    test_every_action_can_be_asked_for_in_more_than_one_word();
    test_every_cue_renders_something_audible();
    test_no_cue_starts_or_ends_with_a_step();
    test_no_cue_clips_or_sits_off_centre();
    test_every_cue_fits_the_buffer_a_caller_sizes();
    test_a_cue_is_pure_for_a_given_variant();
    test_repeats_do_not_sound_like_a_recording();
    test_the_contour_says_what_the_cue_means();
    test_the_neutral_cues_do_not_move_at_all();
    test_the_coo_arcs_rather_than_climbing();
    test_an_apology_sits_low_where_roughness_is_felt();
    test_the_body_noises_are_the_lowest_things_here();
    test_no_two_cues_are_the_same_sound();
    test_cue_busy_distinct();
    test_the_five_farts_are_five_different_farts();
    test_every_action_has_its_own_voice();
    test_the_gain_is_the_only_loudness_control();
    test_the_pet_dozes_only_when_dim_and_not_mid_reply();
    test_every_phoneme_is_in_the_alphabet();
    test_only_the_wake_phrase_converts_at_runtime();
    test_a_shared_word_encodes_identically();
    test_the_two_send_phrases_are_what_was_measured();
    test_the_boxs_phonemes_reach_the_wake_phrase_behind_the_carrier();
    test_a_name_the_box_cannot_pronounce_leaves_the_entry_empty();
    test_losing_the_pronunciation_clears_the_old_one();
    test_a_new_pronunciation_for_the_same_name_is_a_change();
    test_a_phoneme_string_outside_the_alphabet_is_refused_whole();
    test_phonemes_too_long_to_hold_are_refused_rather_than_truncated();
    test_the_tick_and_the_cross_split_the_bottom_half();
    test_a_face_is_the_same_drawing_wherever_it_is_used();
    test_the_games_page_draws_the_game_and_the_cancel_only();
    test_a_face_survives_being_resized();
    test_a_face_of_nobody_draws_nothing();
    test_the_transport_discs_do_not_move_between_play_and_pause();
    test_the_play_button_ring_fills_clockwise_from_the_top();
    test_the_low_tap_counts_are_free_for_the_menu();
    test_the_moved_gestures_still_fire_end_to_end();
    test_pause_reads_as_two_bars_and_play_as_one_shape();
    test_the_qspi_command_word_matches_the_datasheet();
    test_the_who_grid_has_four_distinct_answers();
    test_the_who_grid_leaves_nowhere_to_miss();
    test_the_who_grid_fits_a_side_mounted_panel();
    test_the_who_grid_shares_the_learned_centre_line();
    test_the_who_grid_draws_two_faces_told_apart_by_where_the_hair_is();
    test_the_pet_is_still_not_a_button();
    test_the_targets_follow_a_turned_panel();
    test_a_failed_install_waits_out_its_backoff();
    test_the_backoff_survives_a_clock_rollover();
    test_slicing_a_period_does_not_move_its_end();
    test_the_tail_of_a_period_is_short();
    test_no_short_cadence_sleeps_the_whole_remainder();
    test_a_failing_box_is_asked_less_often_but_is_still_asked();
    test_one_success_ends_the_backoff_immediately();
    test_a_reason_survives_the_success_that_follows_it();
    test_the_three_paths_are_counted_apart();
    test_never_having_reached_the_box_is_not_zero_seconds_ago();
    test_a_never_failed_path_reports_an_age_of_zero_and_says_so();
    test_the_fault_clocks_survive_a_rollover();
    test_a_frame_id_round_trips_little_endian();
    test_a_request_frame_is_the_json_the_box_parses();
    test_a_request_frame_refuses_what_it_cannot_say_plainly();
    test_the_small_frames_are_spelled_right();
    test_a_frame_in_one_piece_yields_its_payload();
    test_a_frame_split_inside_its_id_still_finds_it();
    test_a_continuation_with_no_start_is_refused();
    test_the_window_is_acked_at_half_and_never_twice();
    test_the_window_never_lets_the_box_outrun_the_buffer();
    test_the_socket_falls_back_after_three_failures_and_comes_back();
    test_a_box_with_no_socket_route_falls_back_at_once();
    test_a_retry_from_the_fallback_waits_for_a_quiet_moment();
    test_the_fallback_clock_survives_a_rollover();
    test_the_reconnect_backs_off_and_is_capped();
    test_the_socket_uri_comes_from_the_api_base();
    test_the_reason_says_more_than_connect();
    test_a_failure_with_nothing_to_say_keeps_the_last_real_reason();
    test_the_streak_is_consecutive_and_the_total_is_not();
    test_a_bad_path_is_ignored_rather_than_scribbling();
    test_the_dim_fraction_is_the_boxs_to_choose();
    test_caption_starts_empty_and_silent();
    test_the_ticker_draws_nothing_of_its_own();
    test_caption_scrolls_and_drains();
    test_caption_is_bounded_by_a_talkative_room();
    test_caption_survives_a_stalled_clock();
    test_caption_ignores_nonsense();
    test_the_font_can_spell_the_vocabulary();
    test_the_font_can_spell_what_the_screen_says();
    test_the_font_glyphs_are_distinct();
    test_rim_bands_sit_inside_the_circle();
    test_rim_text_moves_the_corner_and_keeps_the_pet();
    test_the_round_master_clock_follows_the_board();
    test_the_round_name_is_level_inside_the_circle();
#if JP_ROUND
    test_round_score_survives_the_panel_on_its_side();
#endif
    test_rim_bands_mirror_each_other();

    free(fb);
    printf("ok — %d checks\n", checks);
    return 0;
}
