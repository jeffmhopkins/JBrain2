/* THE TWINS' PANEL IN A BROWSER, RUNNING ITS OWN CODE.
 *
 * Compiled to WebAssembly by `build.sh` and driven by `docs/mocks/jpanel-s3/index.html`. Nothing
 * on the page is a picture of the panel: the state machine (`panel_sm.c`), the voice-post engine
 * (`jpanel_core.c`), the speaker's arbiter (`stream.c`), the cues (`cue.c`), the pet (`face.c`,
 * `rig.c`, `emotion.c`) and every overlay (`overlay.c`, `confirm.c`, `font.c`) are the firmware's
 * own files, wired the way `display.c` wires them. The box is `host/jpanel_tests.c`'s scripted box,
 * included whole as `host/e2e_tests.c` includes it.
 *
 * WHAT IS NOT THE FIRMWARE, and so is where the mock can lie: this file's frame (the input
 * sampling and the executor are copies of `display.c`'s, not calls into it), the talk turn (a timer
 * standing in for `talk.c`'s request), the recogniser (the page's buttons stand in for the
 * phrases and the VAD), the screen's dim/dark stages, and the accelerometer (a tilt slider, upright
 * only — the lean and the head's righting, not the quarter turns). Calibration, the maintenance
 * gestures, voice actions and colours are not modelled at all.
 *
 * TIME IS THE SCRIPTED BOX'S CLOCK. Everything — the engine's waits, the box's latency, the
 * render frame — advances through `advance()`, which ticks the arbiter and calls the frame every
 * 40 ms of fake time. The frame calls `js_frame(now)`, which Asyncify turns into a suspension: the page
 * resumes it when the wall clock has caught up, so the panel runs at real speed (or faster). */

#define JP_E2E 1
#define JP_MOCK_VOICE mock_voice
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
static int16_t mock_voice(bool dad, uint32_t i);

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"
#pragma GCC diagnostic ignored "-Wunused-variable"
#include "../host/jpanel_tests.c"
#pragma GCC diagnostic pop

#include <math.h>

#include "caption.h"
#include "poop.h"
#include "game.h"
#include "tickle.h"
#include "confirm.h"
#include "cue_names.gen.h"
#include "emotion.h"
#include "face.h"
#include "font.h"
#include "orient.h"
#include "board.h"
#include "rim.h"
#include "overlay.h"
#include "panel_sm.h"
#include "rig.h"
#include "screen.h"

#define EXPORT(name) __attribute__((export_name(#name)))
#define IMPORT(name) __attribute__((import_module("env"), import_name(#name)))

IMPORT(js_frame) void js_frame(uint32_t now_ms);
IMPORT(js_audio) void js_audio(const int16_t *pcm, uint32_t n);
IMPORT(js_event) void js_event(const char *line);

bool fake_stream_clip_busy;

/* The panel's own name and its twin's: placeholders, never a child's real name. */
#define MOCK_NAME "QUORRA"

static uint16_t s_fb[FACE_W * FACE_H];
static sm_t s_sm;
static sm_in_t s_in;
static sm_out_t s_out;
static jp_view_t s_snap;
static int16_t s_play[CUE_MAX_SAMPLES];
static stream_cue_buf_t s_bufs[STREAM_SLOT_N];
static char s_line[256];

/* Asyncify's save area: the suspended C stack lives here while the page waits. */
static uint8_t s_async[64 * 1024] __attribute__((aligned(8)));

/* ── what the page sets ────────────────────────────────────────────────────────────────────── */

static bool p_down_edge, p_up_edge, p_finger, p_hearing;
/* She talks for this long each time a microphone opens, then goes quiet; 0 leaves it to the
   page's hold button. On by default: a recording that hears nothing for RECORD_LEAD_MS is
   dropped, which is right on the glass and baffling on a bench nobody told. */
static uint32_t p_autotalk_ms = 2500;
static uint32_t r_frame_at;
static int p_x = -1, p_y = -1, p_down_x = -1, p_down_y = -1;
static bool p_swipe_latched;
static sm_voice_t p_voice;
static bool p_btn_short, p_btn_hold;
static bool p_speech_ok = true;
static int p_talk_outcome;        /* 0 a reply, 1 the request fails, 2 nothing was understood */
static uint32_t p_talk_ms = 4000; /* the box's turn: whisper, the model, the voice */
static uint32_t p_reply_ms = 2500;
static int p_msgs;

/* ── the render side's own state, as `display.c` keeps it ──────────────────────────────────── */

static uint32_t r_post_failed = JP_SEQ_NONE;
static bool r_refused, r_capture;
static uint32_t r_capture_at;
static bool r_wake_next, r_dark_wake_next;
static screen_stage_t r_sleep = SCREEN_AWAKE;
static uint32_t r_active_at;
static const char *r_result_word;
static uint16_t r_result_colour;
static uint32_t r_result_until;
static sm_net_t r_net = SM_NET_IDLE;
static uint32_t r_net_at;
static bool r_talk_leased;
static int16_t r_reply[8000 * 4];
static uint32_t r_reply_id;
static face_state_t r_fst;
static rig_walk_t r_walk;
static action_t r_action;
static uint32_t r_action_at;
static uint32_t r_recue_from;
/* A random number for the bench's 1-in-10 fart and its poops, from the panel clock: the bench has no RNG,
   and a fixed sequence would make "Fart" always the same one. */
static uint32_t r_now_rnd(void)
{
    return (g_now / 40u) * 2654435761u >> 7;
}

/* As the panel does: three snacks in a minute and he has to go (`poop.h`). */
static poop_t r_poop;
static tickle_t r_tickle; /* "I'm going to tickle you", then pokes (`tickle.h`) */
static rig_run_t r_run; /* what follows r_action (`rig_run_next`) */
static float r_mag = 1.0f; /* the action's magnitude: the tickles rise */
/* As the panel does: the game (`game.h`), the forward tilt slider it steers by, the tilts it
   started from, and which "happy birthday" this is (`cue_is_tune`). */
static game_t r_game;
static int r_fwd_deg;
static float r_game_tx0, r_game_ty0;
static unsigned r_song;
static bool r_game_ask;
static uint8_t r_game_menu; /* SM_GAME_*: picked on the menu's games page, already sounded */
static uint32_t r_poop_last;
static float r_recue_p;
static float r_flinch;
static int r_frame;
/* The page's tilt slider, in degrees right-side down. Upright only: the bench does not turn. */
static int r_tilt_deg;
/* The page's Shake and "I love you" buttons: the action `display.c` starts for a shake and for
   the phrase, taken on the next frame. */
static action_t r_pending_act;
static int r_lean;
static float r_upright;
static caption_t r_cap;
static sm_mode_t r_mode_was;
static int r_log_seen;

static void say(const char *kind, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void say(const char *kind, const char *fmt, ...)
{
    int n = snprintf(s_line, sizeof(s_line), "%u %s ", (unsigned)g_now, kind);
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(s_line + n, sizeof(s_line) - (size_t)n, fmt, ap);
    va_end(ap);
    js_event(s_line);
}

static const char *cue_name(int c)
{
    return c >= 0 && c < CUE_COUNT && CUE_NAMES[c] != NULL ? CUE_NAMES[c] : "?";
}

static const char *const SLOT_NAMES[STREAM_SLOT_N] = {"press", "result", "fail", "refusal", "chime"};
static const char *const MODE_NAMES[] = {"PET", "GRID", "LISTEN", "RECORD", "PLAY"};

/* A voice, not a tone: a pitch that wanders, in syllables, so a message reads as somebody talking. */
static int16_t mock_voice(bool dad, uint32_t i)
{
    const float t = (float)i / (float)AUDIO_RATE;
    const float f0 = (dad ? 120.0f : 260.0f) * (1.0f + 0.12f * sinf(t * 2.1f) + 0.05f * sinf(t * 7.3f));
    const float syll = 0.5f + 0.5f * sinf(t * 2.0f * (float)M_PI * 3.2f);
    const float env = syll * syll * (0.6f + 0.4f * sinf(t * 1.3f));
    const float ph = 2.0f * (float)M_PI * f0 * t;
    const float v = sinf(ph) + 0.5f * sinf(2.0f * ph) + 0.25f * sinf(3.0f * ph);
    return (int16_t)(v * env * 2600.0f);
}

static void codec(const int16_t *pcm, size_t n) { js_audio(pcm, (uint32_t)n); }

/* ── the talk turn, standing in for `talk.c` ──────────────────────────────────────────────── */

static void talk_tick(void)
{
    if (r_net != SM_NET_BUSY) return;
    /* The upload is over a second in: the capture buffer is free again (lease 2). */
    if (r_talk_leased && jp_due(g_now, r_net_at + 1000)) {
        stream_lease_release(&g_st, STREAM_LEASE_TALK);
        r_talk_leased = false;
    }
    if (!jp_due(g_now, r_net_at + p_talk_ms)) return;
    if (p_talk_outcome == 1) {
        r_net = SM_NET_FAILED;
        say("talk", "the turn failed");
        return;
    }
    if (p_talk_outcome == 2) {
        r_net = SM_NET_IDLE;
        say("talk", "nothing was understood");
        return;
    }
    uint32_t samples = p_reply_ms * (AUDIO_RATE / 1000);
    if (samples > sizeof(r_reply) / 2) samples = sizeof(r_reply) / 2;
    for (uint32_t k = 0; k < samples; k++) r_reply[k] = mock_voice(false, k + 40000);
    stream_reply(&g_st, r_reply, samples, ++r_reply_id);
    r_net = SM_NET_SPOKE;
    say("talk", "the pet answers (%u ms)", (unsigned)p_reply_ms);
}

/* ── the executor, as `display.c` runs it ─────────────────────────────────────────────────── */

static bool execute(uint32_t now)
{
    bool nod = false;
    bool hoisted[SM_FX_MAX] = {false};
    for (int i = 0; i < s_out.n; i++) {
        const sm_fx_t *f = &s_out.fx[i];
        switch (f->kind) {
        case SM_FX_SILENCE: {
            bool any = false, heard = false;
            for (int j = i + 1; j < s_out.n; j++) {
                if (s_out.fx[j].kind != SM_FX_STOP || hoisted[j]) continue;
                any = true;
                heard |= s_out.fx[j].arg != 0;
                hoisted[j] = true;
            }
            if (any) stream_stop(&g_st, heard);
            stream_silence(&g_st);
            say("fx", "silence%s", any ? (heard ? " + stop (heard)" : " + stop") : "");
            break;
        }
        case SM_FX_STOP:
            if (!hoisted[i]) {
                stream_stop(&g_st, f->arg != 0);
                say("fx", "stop%s", f->arg ? " (heard)" : "");
            }
            break;
        case SM_FX_CUE:
            (void)stream_cue_play(&g_st, (stream_slot_t)f->slot, (cue_t)f->arg);
            say("cue", "%s (%s slot)", cue_name(f->arg), SLOT_NAMES[f->slot]);
            if (f->slot == STREAM_SLOT_SEND_RESULT) {
                overlay_result((cue_t)f->arg, s_out.say != NULL, &r_result_word, &r_result_colour);
                r_result_until = now + 2500;
            }
            break;
        case SM_FX_PAUSE:
            stream_pause_req(&g_st, (uint8_t)f->slot, f->arg != 0);
            say("fx", "%s", f->arg ? "pause" : "resume");
            break;
        case SM_FX_CAPTURE_OPEN:
            if (stream_leased(&g_st)) {
                r_refused = true;
                say("fx", "microphone refused (leased)");
            } else {
                r_capture = true;
                r_capture_at = now;
                if (p_autotalk_ms) say("voice", "she talks for %u ms", (unsigned)p_autotalk_ms);
                say("fx", "microphone open");
            }
            break;
        case SM_FX_CAPTURE_DROP:
            if (r_capture) say("fx", "microphone dropped");
            r_capture = false;
            break;
        case SM_FX_POST: {
            jp_cmd_t c = s_out.post;
            if (c.kind == JP_CMD_SEND) {
                size_t bytes = (size_t)(now - r_capture_at) * (AUDIO_RATE / 1000) * 2;
                r_capture = false;
                if (!stream_lease_take(&g_st, STREAM_LEASE_SEND)) {
                    r_post_failed = c.seq;
                    say("fx", "send refused: the buffer is leased");
                    break;
                }
                if (bytes > sizeof(g_capture)) bytes = sizeof(g_capture);
                for (size_t k = 0; k < bytes / 2; k++) g_capture[k] = mock_voice(false, (uint32_t)k);
                c.pcm = g_capture;
                c.bytes = bytes;
                if (!post(c)) {
                    stream_lease_release(&g_st, STREAM_LEASE_SEND);
                    r_post_failed = c.seq;
                }
                say("post", "SEND to %s, %u ms of audio", c.to == JP_TO_DAD ? "dad" : "sister",
                    (unsigned)(bytes / 2 / (AUDIO_RATE / 1000)));
            } else {
                c.gen = stream_gen(&g_st);
                if (!post(c)) r_post_failed = c.seq;
                say("post", "%s", c.kind == JP_CMD_PLAY ? "PLAY" : "REPLAY");
            }
            if (g_nposted > 200) g_nposted = 0;
            break;
        }
        case SM_FX_SEND_TALK:
            r_capture = false;
            if (!stream_lease_take(&g_st, STREAM_LEASE_TALK)) {
                say("talk", "capture lease held — not sending");
                break;
            }
            r_talk_leased = true;
            r_net = SM_NET_BUSY;
            r_net_at = now;
            say("talk", "asking the box");
            break;
        case SM_FX_TALK_CLEAR:
            if (r_net != SM_NET_BUSY) r_net = SM_NET_IDLE;
            break;
        case SM_FX_POLL_SOON:
            jpanel_core_poll_soon();
            break;
        case SM_FX_STANDBY:
            if (f->arg) {
                r_sleep = SCREEN_DARK;
                say("fx", "standby: screen off");
            } else {
                r_sleep = SCREEN_AWAKE;
                r_active_at = now;
                say("fx", "standby ends");
            }
            break;
        case SM_FX_BLANK:
            break;
        case SM_FX_DEEP_SLEEP:
            say("fx", "deep sleep (the panel would power off here)");
            break;
        case SM_FX_NOD:
            nod = true;
            break;
        case SM_FX_FLINCH:
            r_flinch = 1.0f;
            break;
        case SM_FX_MUTE_COMMANDS:
            break;
        }
    }
    return nod;
}

/* ── one frame: sample, step, execute, draw ───────────────────────────────────────────────── */

static int bob_step(int frame)
{
    const int k = frame % 20;
    if (k <= 5) return k;
    if (k <= 15) return 10 - k;
    return k - 20;
}

static void sweep_box(void)
{
    /* The scripted box was written for suites that end; a page left open must not run off its
       arrays. Heard and withdrawn messages go, and the request log is only read for new lines. */
    int w = 0;
    for (int i = 0; i < g_nmsgs; i++) {
        if (g_msgs[i].played || g_msgs[i].gone) continue;
        g_msgs[w++] = g_msgs[i];
    }
    g_nmsgs = w;
    for (; r_log_seen < g_nlog && r_log_seen < 511; r_log_seen++) {
        const req_log_t *l = &g_log[r_log_seen];
        say("http", "%s %s", l->method, l->path);
    }
    if (g_nlog >= 400) {
        g_nlog = 0;
        r_log_seen = 0;
    }
    if (g_npubs > 4000) g_npubs = 0;
    if (g_nouts > 60) g_nouts = 0;
}

/* As the panel does (`display.c` `play_action_cue`): a tune's piece in this song's key. */
static void r_play_cue(action_t a, float p, const char *how)
{
    const cue_t c = cue_for_action_at((int)a, p);
    if (cue_is_tune(c)) {
        (void)stream_cue(&g_st, STREAM_SLOT_PRESS, c, STREAM_CUE_GAIN, r_song);
    } else {
        (void)stream_cue_play(&g_st, STREAM_SLOT_PRESS, c);
    }
    say("cue", "%s (%s)", cue_name(c), how);
}

static void frame(void)
{
    /* ONE RENDER FRAME PER 40 ms OF PANEL TIME, as `display.c` runs. The box's waits advance the
       clock in steps that are not multiples of 40, and a frame on each of them ran every per-frame
       animation (the bob, the flinch, the eyes' easing) up to twice as fast. Presses wait in their
       latches for the next frame, as they do on the glass. */
    if (r_frame_at != 0 && !jp_due(g_now, r_frame_at + 40)) return;
    r_frame_at = g_now;
    const uint32_t now = g_now;
    talk_tick();
    sweep_box();

    bool tapped = p_down_edge, up = p_up_edge;
    p_down_edge = p_up_edge = false;
    bool wake = r_wake_next, dark_wake = r_dark_wake_next;
    r_wake_next = r_dark_wake_next = false;
    bool woke_by_touch = false;
    if (r_sleep == SCREEN_DARK && (tapped || p_finger)) {
        /* A finger on a dark screen buys the screen and nothing else. */
        woke_by_touch = true;
        dark_wake = true;
        if (s_sm.standby) wake = true;
        r_sleep = SCREEN_AWAKE;
        tapped = up = false;
        p_finger = false;
        p_down_x = p_down_y = -1;
    }
    if (tapped) {
        p_down_x = p_x;
        p_down_y = p_y;
        p_swipe_latched = false;
    }
    int swipe = 0;
    if (p_finger && !p_swipe_latched && p_down_x >= 0) {
        const int dx = p_x - p_down_x, dy = p_y - p_down_y;
        const int adx = dx < 0 ? -dx : dx, ady = dy < 0 ? -dy : dy;
        if (adx >= SWIPE_MIN_PX && adx > ady) {
            swipe = dx > 0 ? 1 : -1;
            p_swipe_latched = true;
        }
    }

    (void)jpanel_core_snapshot(&s_snap);
    const stream_facts_t facts = stream_facts(&g_st);
    memset(&s_in, 0, sizeof(s_in));
    s_in.now = now;
    s_in.snap = s_snap;
    s_in.post_failed = r_post_failed;
    s_in.capture_refused = r_refused;
    r_post_failed = JP_SEQ_NONE;
    r_refused = false;
    s_in.audio = facts;
    s_in.down = tapped;
    s_in.up = up;
    s_in.x = p_x;
    s_in.y = p_y;
    s_in.on_pet = p_down_x >= TALK_MARGIN_PX && p_down_x < FACE_W - TALK_MARGIN_PX &&
                  p_down_y >= TALK_MARGIN_PX && p_down_y < FACE_H - TALK_MARGIN_PX;
    s_in.swipe = swipe;
    /* As the panel does (`game_deaf`): playing, "stop" ends the game and nothing else is heard. */
    if (p_voice != SM_VOICE_NONE && p_voice != SM_VOICE_STOP && game_deaf(&r_game)) {
        say("game", "not for the pet: a phrase");
        p_voice = SM_VOICE_NONE;
    }
    if (p_voice == SM_VOICE_STOP) game_stop(&r_game, g_now);
    s_in.voice = p_voice;
    s_in.btn_short = p_btn_short;
    s_in.btn_hold = p_btn_hold;
    p_voice = SM_VOICE_NONE;
    p_btn_short = p_btn_hold = false;
    s_in.over_y0 = 0;
    s_in.over_h = FACE_H;
    s_in.wake = wake;
    s_in.hearing = r_capture && (p_hearing || (p_autotalk_ms && now - r_capture_at < p_autotalk_ms));
    s_in.capture_ms = r_capture ? (int)(now - r_capture_at) : 0;
    s_in.leased = stream_leased(&g_st);
    s_in.net = r_net;
    s_in.speech_ok = p_speech_ok;
    s_in.dark_wake = dark_wake;
    s_in.sound = true;
    sm_step(&s_sm, &s_in, &s_out);
    if (s_out.violations != 0) say("bug", "invariant broken: 0x%x", (unsigned)s_out.violations);
    if (s_out.start_game != SM_GAME_NONE && !game_on(&r_game)) r_game_menu = s_out.start_game;
    if (s_out.tap_missed) say("touch", "press ignored (a grace, or not a target)");
    if (s_out.rim_hold) say("touch", "hold on the rim, not the pet");
    if (s_out.backstop) say("bug", "a UI backstop fired");
    if (s_out.late_outcome) say("note", "an outcome arrived after its backstop");
    if (s_out.dash_why != SM_DASH_NONE) say("talk", "no reply (%s)", sm_dash_name(s_out.dash_why));
    if (s_out.say != NULL) {
        caption_say(&r_cap, s_out.say);
        say("say", "%s", s_out.say);
    }
    if ((r_mode_was == SM_RECORD || r_mode_was == SM_LISTEN) && s_sm.mode == SM_PET && !s_in.hearing &&
        r_capture && !s_out.view.sending) {
        bool posted = false;
        for (int i = 0; i < s_out.n; i++) posted |= s_out.fx[i].kind == SM_FX_POST || s_out.fx[i].kind == SM_FX_SEND_TALK;
        if (!posted) say("note", "nothing was heard, so it was dropped (the panel waits %d s for a first word)",
                         (r_mode_was == SM_RECORD ? RECORD_LEAD_MS : LISTEN_LEAD_MS) / 1000);
    }
    if (s_sm.mode != r_mode_was) {
        say("mode", "%s -> %s", MODE_NAMES[r_mode_was], MODE_NAMES[s_sm.mode]);
        r_mode_was = s_sm.mode;
    }
    if (execute(now)) {
        r_mag = 1.0f;
        r_action = ACT_NOD;
        r_action_at = now;
    }
    /* As the panel does: an action phrase mid-game goes by unheeded. */
    if (r_pending_act != ACT_NONE && game_deaf(&r_game)) {
        say("game", "not for the pet: an action");
        r_pending_act = ACT_NONE;
    }
    if (r_pending_act != ACT_NONE) {
        r_mag = 1.0f;
        r_action = r_pending_act;
        r_action_at = now;
        r_pending_act = ACT_NONE;
        if (r_action == ACT_EAT && poop_ate(&r_poop, now)) say("pet", "three meals in a minute");
        if (r_action == ACT_BRACE) tickle_arm(&r_tickle, now);
        if (r_action == ACT_BIRTHDAY) r_song++;
        if (r_action == ACT_EAT) {
            static const char *const FOOD[FOOD_COUNT] = {"cookie", "apple",  "banana", "pizza",
                                                         "donut",  "carrot", "watermelon",
                                                         "strawberry"};
            r_fst.food = food_pick(r_fst.food, now * 2654435761u);
            say("pet", "eats a %s", FOOD[r_fst.food]);
        }
        /* As the panel does: the shake's cue only when nothing else owns the speaker; a phrase
           is a voice command, and those are deaf while a message plays. */
        if (s_sm.mode == SM_PET && !facts.speaker_busy && rig_cue_on_start(r_action)) {
            r_play_cue(r_action, 0.0f, "press slot");
        }
        say("pet", "%s", r_action == ACT_DIZZY  ? "shaken: dizzy"
                         : r_action == ACT_BIRTHDAY ? "heard \"happy birthday\""
                         : r_action == ACT_LOVE ? "heard \"i love you\""
                         : r_action == ACT_EAT  ? "heard \"have a snack\""
                         : r_action == ACT_FART ? "heard \"fart\": a short one"
                         : r_action == ACT_MEGAFART ? "heard \"fart\": THE LONG ONE"
                                                : "heard \"im going to tickle you\"");
    }
    /* As the panel does: "lets play a game" walks him to the middle, shrinking; the tilt he is
       held at now is level. */
    if (r_game_ask || r_game_menu != SM_GAME_NONE) {
        const bool said = r_game_ask;
        const game_kind_t kind = !said && r_game_menu == SM_GAME_JET ? GAME_JET : GAME_DODGE;
        r_game_ask = false;
        r_game_menu = SM_GAME_NONE;
        if (s_sm.mode == SM_PET) {
            float hx, hy;
            face_game_home(r_lean, &hx, &hy);
            r_action = ACT_NONE;
            game_start_as(&r_game, kind, now, r_now_rnd() | 1u, hx, hy);
            r_game_tx0 = sinf((float)r_tilt_deg * (float)M_PI / 180.0f) * 8192.0f / 2400.0f;
            r_game_ty0 = (float)r_fwd_deg * (float)M_PI / 180.0f; /* the pitch it started at */
            if (said) {
                (void)stream_cue_play(&g_st, STREAM_SLOT_PRESS, CUE_HEARD);
                say("pet", "heard \"lets play a game\"");
            } else {
                say("pet", kind == GAME_JET ? "jetpack, from the menu" : "the game, from the menu");
            }
        }
    }
    /* As the panel does: playing, a tap is the game's. */
    const bool poke = s_out.pet_press && !game_on(&r_game);
    if (s_out.pet_press && game_on(&r_game)) game_tap(&r_game, now);
    if (poke && r_action == ACT_NONE) r_flinch = 1.0f;
    /* As the panel does: warned, a poke is a tickle. The bench has no poke pools, so an
       unwarned poke stays a flinch. */
    if (poke && facts.pet_only && !rig_holds_pokes(r_action)) {
        const tickle_poke_t tk = tickle_poke(&r_tickle, now);
        if (tk != TICKLE_NO) {
            r_action = tk == TICKLE_BIG ? ACT_TICKLE : ACT_TICKLED;
            r_mag = tk == TICKLE_BIG ? 1.0f : tickle_mag(&r_tickle);
            if (tk == TICKLE_BIG) rig_run_start(&r_run, rig_run_tickled_out(), now);
            r_flinch = 0.0f;
            r_action_at = now;
            const cue_t c = cue_for_action((int)r_action);
            (void)stream_cue_play(&g_st, STREAM_SLOT_PRESS, c);
            say("cue", "%s (press slot)", cue_name(c));
            say("pet", "%s", tk == TICKLE_BIG ? "tickled: the fifth gets him" : "tickled");
        }
    }
    /* As the panel does: the game's step, its sounds; off the pet screen it ends. */
    if (game_on(&r_game)) {
        if (s_sm.mode != SM_PET) game_stop(&r_game, now);
        float hw, hh;
        face_game_field(&hw, &hh);
        const float tx = sinf((float)r_tilt_deg * (float)M_PI / 180.0f) * 8192.0f / 2400.0f - r_game_tx0;
        /* As the panel does: the change in angle (`game_pitch` of az against down). */
        const float fa = (float)r_fwd_deg * (float)M_PI / 180.0f;
        const float ty = game_tilt_y(game_pitch((int)lrintf(sinf(fa) * 8192.0f),
                                                (int)lrintf(cosf(fa) * 8192.0f)),
                                     r_game_ty0);
        static uint32_t last;
        const uint32_t dt = last != 0 && now - last < 200u ? now - last : 40u;
        last = now;
        const unsigned ev = game_step(&r_game, now, dt, tx, ty, hw, hh);
        static const struct {
            unsigned bit;
            cue_t c;
            const char *what;
        } SAY[] = {{GAME_EV_GO, CUE_GAME_GO, "go!"},
                   {GAME_EV_DODGE, CUE_DODGE, "a point"},
                   {GAME_EV_HIT, CUE_GAME_HIT, "hit"}};
        for (unsigned i = 0; i < sizeof(SAY) / sizeof(SAY[0]); i++) {
            if (!(ev & SAY[i].bit)) continue;
            (void)stream_cue_play(&g_st, STREAM_SLOT_PRESS, SAY[i].c);
            say("cue", "%s (press slot)", cue_name(SAY[i].c));
            say("game", "%s, score %d", SAY[i].what, r_game.score);
        }
        if (ev & GAME_EV_WORLD) say("game", "world %d", r_game.jet.world + 1);
        if (ev & GAME_EV_DONE) say("game", "over: back to his own size");
    }
    if (r_poop.owed && r_action == ACT_NONE && s_sm.mode == SM_PET && !game_on(&r_game)) {
        r_mag = 1.0f;
        r_action = ACT_POOP;
        r_action_at = now;
        say("pet", "has to go");
    }

    /* The screen's stages, simplified: standby is pinned dark, anything else dims and darkens on
       the idle clock, and a person or a message brings it back. */
    const bool used = tapped || p_finger || woke_by_touch || facts.speaker_busy || s_out.arrived ||
                      sm_busy(&s_sm, &s_snap);
    if (used) {
        r_active_at = now;
        const bool wanted_back = s_out.arrived || tapped || p_finger || woke_by_touch;
        if (r_sleep != SCREEN_AWAKE && (!s_sm.standby || wanted_back)) {
            if (s_sm.standby) r_wake_next = true;
            if (r_sleep == SCREEN_DARK) r_dark_wake_next = true;
            r_sleep = SCREEN_AWAKE;
        }
    } else if (s_sm.standby) {
        r_sleep = SCREEN_DARK;
    } else {
        r_sleep = screen_stage(now - r_active_at);
    }
    if (r_result_word != NULL && jp_due(now, r_result_until)) r_result_word = NULL;
    caption_tick(&r_cap, now, FACE_W);

    /* ── draw ── */
    const sm_view_t *view = &s_out.view;
    if (r_sleep == SCREEN_DARK) {
        memset(s_fb, 0, sizeof(s_fb));
        js_frame(g_now);
        return;
    }
    float p = 0.0f;
    if (r_action != ACT_NONE) {
        const int dur = rig_spec(r_action)->dur_ms;
        const uint32_t el = now - r_action_at;
        if (dur <= 0 || (int)el >= dur) {
            /* As the panel does: tickled out, the fit leads into a fart and then dazed. */
            r_action = rig_run_next(&r_run, r_action, r_action_at, now);
            if (r_action != ACT_NONE) {
                r_mag = 1.0f;
                r_action_at = now;
                if (s_sm.mode == SM_PET && !facts.speaker_busy && rig_cue_on_start(r_action)) {
                    r_play_cue(r_action, 0.0f, "press slot");
                }
                say("pet", "laughed out: %s", r_action == ACT_FART ? "a fart" : "dazed");
            }
        }
        if (r_action != ACT_NONE) {
            p = (float)(now - r_action_at) / (float)rig_spec(r_action)->dur_ms;
        }
    }
    /* As the panel does: warned and idle, he holds the brace, shivering (`tickle_wait_p`). */
    action_t shown = r_action;
    float shown_p = p;
    float shown_mag = r_mag;
    if (r_action == ACT_NONE && tickle_armed(&r_tickle, now)) {
        shown = ACT_BRACE;
        shown_p = tickle_wait_p(now);
        shown_mag = 1.0f;
    }
    /* As the panel does (`display.c`): an action that outlasts its sound says it again. */
    if (r_action_at != r_recue_from) {
        r_recue_from = r_action_at;
        r_recue_p = 0.0f;
    }
    /* Not on the frame it started: `facts` was read before that start cue went in, so the
       speaker still looks free, where the panel reads its facts after (review). */
    if (r_action != ACT_NONE &&
        (rig_recue(r_action, r_recue_p, p) ||
         (rig_recue_continuous(r_action, p) && r_action_at != now)) &&
        view->mode == SM_PET &&
        cue_may_recue(cue_for_action_at((int)r_action, p), facts.speaker_busy, facts.pet_only)) {
        r_play_cue(r_action, p, "press slot, again");
    }
    if (r_action == ACT_POOP && r_recue_p < POOP_AT && p >= POOP_AT) {
        poop_drop(&r_poop, now, (float)r_lean - POOP_BEHIND, POOP_HALF, r_now_rnd());
        say("pet", "plop (kind %d)", r_poop.kind);
    }
    r_recue_p = p;
    const bool conversing = view->mode == SM_LISTEN || view->mode == SM_RECORD || view->think;
    const bool dozing = screen_dozing(r_sleep, conversing, facts.speaker_busy);
    face_params_t target;
    emotion_resolve(dozing                    ? FACE_SLEEPY
                    : view->mode == SM_LISTEN ? FACE_CURIOUS
                    : view->dash              ? FACE_BEWILDERED
                                              : rig_spec(shown)->face,
                    &target);
    emotion_approach_face(&r_fst.eyes, &target, target.rate);
    emotion_approach_face(&r_fst.eyes, &target, target.rate);
    rig_for(shown, shown_p, shown_mag, now, &r_fst.rig);
    /* `display.c`'s `update_orientation`, upright: the lean and the head's righting from a
       panel turned `r_tilt_deg`, as the accelerometer (one g = 8192) would report it. The
       lean's arithmetic is copied; the axes and the righting are `orient.c`'s own. */
    {
        const float a = (float)r_tilt_deg * (float)M_PI / 180.0f;
        int tilt = 0, down = 0;
        orient_axes(0, (int)lrintf(cosf(a) * 8192.0f), (int)lrintf(-sinf(a) * 8192.0f), &tilt,
                    &down);
        int target = tilt * FACE_LEAN_MAX / 2400;
        if (target > FACE_LEAN_MAX) target = FACE_LEAN_MAX;
        if (target < -FACE_LEAN_MAX) target = -FACE_LEAN_MAX;
        const int was = r_lean;
        r_lean += (target - r_lean) / 4;
        const float up = orient_upright(tilt, down, ORIENT_UPRIGHT_SHARE, ORIENT_UPRIGHT_MAX_DEG);
        r_upright += (up - r_upright) / 4.0f;
        /* As the panel does: playing, the legs go with how far the game moved him. */
        static float gpx, gpy;
        if (game_on(&r_game)) {
            float gx, gy, gs;
            game_figure(&r_game, now, &gx, &gy, &gs);
            rig_walk(&r_walk, hypotf(gx - gpx, gy - gpy) / gs, &r_fst.rig);
            gpx = gx;
            gpy = gy;
        } else {
            rig_walk(&r_walk, (float)(r_lean - was), &r_fst.rig);
        }
        r_fst.lean = r_lean;
        r_fst.upright = r_upright;
        const uint32_t dt = r_poop_last != 0 ? now - r_poop_last : 0u;
        r_poop_last = now;
        /* 2400 is `display.c`'s LEAN_FULL, the same copied number the lean above uses. */
        poop_step(&r_poop, now, (float)tilt / 2400.0f, dt > 100u ? 100u : dt, POOP_HALF);
        r_fst.poop_x = r_poop.x;
        r_fst.poop_size = poop_scale(&r_poop, now);
        r_fst.poop_t = (float)(now - r_poop.born) * 0.001f;
        r_fst.poop_kind = r_poop.kind;
    }
    rig_figure(shown, shown_p, shown_mag, now, r_fst.eyes.face_ang, &r_fst.fig);
    r_fst.game = game_on(&r_game) ? &r_game : NULL;
    r_fst.game_ms = now;
    if (r_game.phase == GAME_OVER) {
        r_fst.fig.extra = EXTRA_STARS;
        r_fst.fig.extra_p = 0.1f + fmodf((float)(now - r_game.since) * 0.0001f, 0.8f);
    }
    r_fst.bob = bob_step(r_frame++);
    const uint32_t blink = now % 4200;
    r_fst.open = dozing ? 0.0f : blink < 120 ? 1.0f - blink / 120.0f : blink < 240 ? (blink - 120) / 120.0f : 1.0f;
    r_fst.startle = r_flinch;
    if (facts.speaker_busy) {
        const float t = (float)now * 0.001f;
        float open = 0.55f + 0.30f * sinf(t * 6.3f) + 0.15f * sinf(t * 2.7f + 1.1f);
        r_fst.talk = open < 0.25f ? 0.25f : open > 1.0f ? 1.0f : open;
    } else {
        r_fst.talk = 0.0f;
    }
    r_fst.fig.oy += 18.0f * r_flinch;
    r_flinch *= 0.82f;
    if (r_flinch < 0.02f) r_flinch = 0.0f;
    face_draw(s_fb, 0, &r_fst);
    /* `display.c`'s label: through the rim band on the round build, as the panel draws it. */
    if (!game_on(&r_game)) {
#if JP_ROUND
        rim_text(s_fb, RIM_TOP_LEFT, 0, 16, 18, 2, MOCK_NAME, SWAP16(0x8410));
#else
        font_draw(s_fb, FACE_W, FACE_H, 16, 18, 2, MOCK_NAME, SWAP16(0x8410));
#endif
    }
    if (dozing) {
        const uint32_t phase = (now / 700u) % 4u;
        char z[4] = {0};
        for (uint32_t i = 0; i < phase && i < 3; i++) z[i] = 'Z';
        if (z[0] != '\0') {
            font_draw(s_fb, FACE_W, FACE_H, FACE_W / 2 + 26 + (int)phase * 4, 40 - (int)phase * 6, 2,
                      z, SWAP16(0x8410));
        }
    }
    caption_draw(&r_cap, s_fb, FACE_W, FACE_H, SWAP16(0xCE79));
    const overlay_ctx_t oc = {
        .over_y0 = 0,
        .over_h = FACE_H,
        .now = now,
        .sibling = s_snap.waiting.sibling,
        .result_word = r_result_word,
        .result_colour = r_result_colour,
    };
    overlay_draw(s_fb, view, &oc);
    js_frame(g_now);
}

/* ── the page's entry points ──────────────────────────────────────────────────────────────── */

EXPORT(sim_fb) uint16_t *sim_fb(void) { return s_fb; }
EXPORT(sim_async) uint8_t *sim_async(void) { return s_async; }
EXPORT(sim_async_size) uint32_t sim_async_size(void) { return sizeof(s_async); }
EXPORT(sim_w) int sim_w(void) { return FACE_W; }
EXPORT(sim_h) int sim_h(void) { return FACE_H; }

EXPORT(sim_init) void sim_init(void)
{
    reset(BOX_NEW);
    stream_cue_buf_t *bufs[STREAM_SLOT_N];
    for (int i = 0; i < STREAM_SLOT_N; i++) bufs[i] = &s_bufs[i];
    stream_init(&g_st, g_ring, s_play, bufs);
    stream_set_arbiter(&g_st, true);
    sm_init(&s_sm, g_now);
    poop_reset(&r_poop);
    face_rest(&r_fst);
    caption_reset(&r_cap);
    r_active_at = g_now;
    g_latency_ms = 150;
    g_upload_bps = 64000;
    g_transcribe_ms = 1500;
    g_quiet = true;
    g_tick = frame;
    g_codec = codec;
}

/* Runs for ever; `js_frame` suspends it every frame. */
EXPORT(sim_run) void sim_run(void)
{
    jpanel_core_poll_soon();
    for (;;) jpanel_core_step();
}

/* 0 down, 1 move, 2 up — in overlay pixels, which upright are the panel's. */
EXPORT(sim_touch) void sim_touch(int kind, int x, int y)
{
    p_x = x;
    p_y = y;
    if (kind == 0) {
        p_down_edge = true;
        p_finger = true;
    } else if (kind == 2) {
        if (p_finger) p_up_edge = true;
        p_finger = false;
    }
}

EXPORT(sim_voice) void sim_voice(int v) { p_voice = (sm_voice_t)v; }
EXPORT(sim_hearing) void sim_hearing(int on) { p_hearing = on != 0; }
EXPORT(sim_button) void sim_button(int hold)
{
    if (hold) {
        p_btn_hold = true;
    } else {
        p_btn_short = true;
    }
}

/* A message arrives on the box, and the box's nudge makes the panel poll for it. */
EXPORT(sim_message) void sim_message(int from_dad, int ms)
{
    if (g_nmsgs >= 15) return;
    char id[16];
    snprintf(id, sizeof(id), "m%d", ++p_msgs);
    add_msg(id, from_dad ? "Dad" : g_sibling, from_dad != 0, (uint32_t)ms);
    say("box", "a message from %s (%d ms)", from_dad ? "Dad" : g_sibling, ms);
    jpanel_core_poll_soon();
}

/* The box's knobs. */

EXPORT(sim_set) void sim_set(int knob, int value)
{
    switch (knob) {
    case 0: /* offline: every request fails to connect */
        g_nov = 0;
        if (value) add_override((override_t){.route = "/jpanel", .status = -1, .times = -1, .cut_after = -1});
        say("box", value ? "unreachable" : "reachable");
        break;
    case 1: g_latency_ms = (uint32_t)value; break;
    case 2: g_upload_bps = (uint32_t)value; break;
    case 3: g_transcribe_ms = (uint32_t)value; break;
    case 4: /* the next SEND's status: 200, 409 (nobody to send to: the box's "no single other panel"), 500 */
        g_nsend_status = 1;
        g_send_at = 0;
        g_send_status[0] = value;
        break;
    case 5: p_speech_ok = value != 0; break;
    case 6: p_talk_outcome = value; break;
    case 7: p_talk_ms = (uint32_t)value; break;
    case 8: g_mode = value ? BOX_NEW : BOX_TODAY; break;
    case 9: p_autotalk_ms = (uint32_t)value; break;
    case 10: r_tilt_deg = value; break; /* the panel tilted, degrees right-side down */
    case 11:
        r_pending_act = value == 1   ? ACT_DIZZY
                        : value == 2 ? ACT_LOVE
                        : value == 3 ? ACT_BRACE
                        : value == 4 ? ACT_EAT
                        : value == 5 ? rig_fart_pick(r_now_rnd())
                        : value == 6 ? ACT_MEGAFART
                        : value == 7 ? ACT_BIRTHDAY
                                     : ACT_NONE;
        if (value == 8) r_game_ask = true; /* "lets play a game" */
        break;
    case 12: r_fwd_deg = value; break; /* the top tipped away from you, degrees */
    }
}

/* One line of JSON the page shows beside the glass. */
static char s_state[2048];
EXPORT(sim_state) const char *sim_state(void)
{
    const sm_view_t *v = &s_out.view;
    int n = snprintf(s_state, sizeof(s_state),
                     "{\"now\":%u,\"mode\":\"%s\",\"think\":%d,\"dash\":%d,\"notice\":%d,"
                     "\"notice_big\":%d,\"offer\":%d,\"standing\":%d,\"pair\":%d,\"exit\":%d,"
                     "\"sel\":\"%d/%d\",\"run_bar\":%d,\"transport\":%d,\"paused\":%d,"
                     "\"sending\":%d,\"grid\":%d,\"page\":%d,\"confirm\":%d,\"dot\":%d,\"standby\":%d,"
                     "\"screen\":%d,\"capture\":%d,\"leased\":%d,\"net\":%d,\"speaker\":%d,"
                     "\"out_ms\":%u,\"phase\":%d,\"waiting\":%d,\"queue\":[",
                     (unsigned)g_now, MODE_NAMES[s_sm.mode], v->think, v->dash, v->notice,
                     v->notice_big, v->offer, v->offer_standing, v->pair, v->exit_corner, v->sel_n,
                     v->sel_m, v->run_bar, v->transport, v->paused, v->sending, v->grid, v->grid_page, v->confirm,
                     v->listen_dot, s_sm.standby, (int)r_sleep, r_capture, stream_leased(&g_st),
                     (int)r_net, s_in.audio.speaker_busy, (unsigned)s_in.audio.out_ms,
                     (int)s_snap.phase, s_snap.waiting.count);
    for (int i = 0; i < g_nmsgs && n < (int)sizeof(s_state) - 80; i++) {
        const msg_t *m = &g_msgs[i];
        n += snprintf(s_state + n, sizeof(s_state) - (size_t)n,
                      "%s{\"id\":\"%s\",\"from\":\"%s\",\"ms\":%u,\"deliveries\":%d}", i ? "," : "",
                      m->id, m->from, (unsigned)m->ms, m->deliveries);
    }
    snprintf(s_state + n, sizeof(s_state) - (size_t)n, "]}");
    return s_state;
}

/* What a press at (x, y) would hit now, by the machine's own hit test: the page paints these over
   the glass, so a control drawn where its target is not (I3) can be seen rather than inferred. */
static const char *const TARGET_NAMES[] = {
    [SM_T_NONE] = "", [SM_T_IGNORED] = "ignored", [SM_T_PET] = "pet", [SM_T_NOTICE] = "notice",
    [SM_T_EXIT] = "exit", [SM_T_AGAIN] = "again", [SM_T_REPLY] = "reply", [SM_T_FACE] = "face",
    [SM_T_PAUSE] = "pause", [SM_T_TICK] = "tick", [SM_T_CROSS] = "cross",
    [SM_T_CELL_SISTER] = "sister", [SM_T_CELL_DAD] = "dad", [SM_T_CELL_CANCEL] = "cancel",
    [SM_T_CELL_PET] = "talk", [SM_T_CELL_GAME] = "game", [SM_T_CELL_JET] = "jetpack",
    [SM_T_SWALLOW] = "swallowed",
};
EXPORT(sim_target) int sim_target(int x, int y) { return (int)sm_target(&s_sm, &s_in, x, y); }
EXPORT(sim_target_name) const char *sim_target_name(int t)
{
    return t >= 0 && t < (int)(sizeof(TARGET_NAMES) / sizeof(TARGET_NAMES[0])) && TARGET_NAMES[t]
               ? TARGET_NAMES[t]
               : "?";
}
