#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "app_thread.h"
#include "convo.h"
#include "svc_audio.h"
#include "svc_convo.h"
#include "svc_messages.h"
#include "svc_rtc.h"
#include "svc_post.h"
#include "svc_siblings.h"
#include "thread_model.h"
#include "ui_kit.h"
#include "ui_pin.h"

/* The bubbles a view tracks for changing in place: a person's thread holds four live (the box's
   last four with the panel's own send among them, svc_post's POST_KEEP), and paged back with Load
   earlier (0.0.21) as many as the window does. */
#define SHOWN HIST_MAX
/* A play's bar moves ten times a second. */
#define PLAY_TICK_MS 100

/* One drawn bubble: its message, the widgets that move, and what they show now. */
typedef struct {
    uint32_t id;
    ui_bubble_parts_t parts; /* glyph NULL: a bubble with no play */
    thread_bubble_t shown;
} drawn_t;

typedef struct {
    lv_obj_t *root, *list;
    lv_timer_t *tick;
    ui_talk_t talk;
    ui_pin_t pin;
    /* What the list was built from (thread_shape_*), the thread's revision and whether the box
       had answered when it was last looked at, and the bubbles drawn. */
    uint32_t shape, rev;
    bool loaded;
    uint8_t n;
    drawn_t drawn[SHOWN];
    uint32_t rebuilds;
    /* Load earlier's anchor (0.0.21): the message that keeps its place while a page lands. */
    uint32_t anchor_id;
    int32_t anchor_y;
    bool anchor_on;
    /* What the tile and the header say, from svc_siblings: app_t points at these, so a sibling
       renamed on the box is renamed here the next time home is drawn. */
    char title[SIB_NAME_BYTES + 1];
    ui_icon_t icon;
} thread_t;

static thread_t s_inst[APP_THREAD_INSTANCES];
static unsigned s_made;

static const app_thread_config_t *cfg(const app_t *self)
{
    return self->config;
}

/* The name, letter and color of whoever this thread is with, now. */
static void refresh_identity(app_t *self)
{
    thread_t *t = self->state;
    svc_siblings_name(cfg(self)->slot, t->title, sizeof t->title);
    t->icon = (ui_icon_t){UI_GLYPH_INITIAL, svc_siblings_initial(cfg(self)->slot)};
    self->accent = svc_siblings_accent(cfg(self)->slot);
}

static void back(lv_event_t *e)
{
    app_t *self = lv_event_get_user_data(e);
    self->host->go_home();
}

/* The bubbles where they stand: the play's glyph, its bar and the dot. Nothing is made or
   deleted, so nothing moves and the reader's scroll is theirs. */
static void update(app_t *self)
{
    thread_t *t = self->state;
    const char *who = cfg(self)->thread;
    const uint32_t playing = svc_audio_playing(), played = svc_audio_played_ms();
    msg_t m;
    for (uint8_t i = 0; i < t->n; i++) {
        drawn_t *d = &t->drawn[i];
        if (!d->parts.glyph || !svc_messages_get(who, i, &m) || m.id != d->id) continue;
        thread_bubble_t tb;
        thread_bubble(&m, playing, played, &tb);
        if (tb.playing == d->shown.playing && tb.prog == d->shown.prog &&
            tb.unplayed == d->shown.unplayed)
            continue;
        ui_bubble_set(&d->parts, tb.playing, tb.prog, tb.unplayed);
        d->shown = tb;
    }
}

static void play(lv_event_t *e);

/* Her panel's device id: who the box's history is asked about. "" before the box named her. */
static const char *device_of(app_t *self, sibling_t *s)
{
    return svc_siblings_slot(cfg(self)->slot, s) ? s->device_id : "";
}

static void anchor_mark(app_t *self, bool top)
{
    thread_t *t = self->state;
    const uint32_t n = lv_obj_get_child_count(t->list);
    for (uint32_t i = 0; i < n; i++) {
        lv_obj_t *ch = lv_obj_get_child(t->list, (int32_t)(top ? i : n - 1 - i));
        const uintptr_t id = (uintptr_t)lv_obj_get_user_data(ch);
        if (!id) continue;
        lv_area_t a;
        lv_obj_get_coords(ch, &a);
        t->anchor_id = (uint32_t)id;
        t->anchor_y = a.y1;
        t->anchor_on = true;
        return;
    }
}

static bool anchor_keep(thread_t *t)
{
    if (!t->anchor_on) return false;
    lv_obj_update_layout(t->list);
    const uint32_t n = lv_obj_get_child_count(t->list);
    for (uint32_t i = 0; i < n; i++) {
        lv_obj_t *ch = lv_obj_get_child(t->list, (int32_t)i);
        if ((uintptr_t)lv_obj_get_user_data(ch) != t->anchor_id) continue;
        lv_area_t a;
        lv_obj_get_coords(ch, &a);
        lv_obj_scroll_by(t->list, 0, t->anchor_y - a.y1, LV_ANIM_OFF);
        return true;
    }
    return false;
}

static void earlier(lv_event_t *e)
{
    app_t *self = lv_event_get_user_data(e);
    sibling_t s;
    anchor_mark(self, true);
    svc_convo_hist_earlier(cfg(self)->thread, device_of(self, &s));
}

static void newer(lv_event_t *e)
{
    app_t *self = lv_event_get_user_data(e);
    sibling_t s;
    anchor_mark(self, false);
    svc_convo_hist_newer(cfg(self)->thread, device_of(self, &s));
}

/* The list from scratch: only when the messages themselves changed (a new one, a transcript, a
   send's status), and then the reader stays where they were, as in convo.c — emptied, the page
   would clamp its scroll to the top. It pins to the end only on opening and when one arrives. */
static void fill_list(app_t *self)
{
    thread_t *t = self->state;
    const char *who = cfg(self)->thread;
    const int32_t y = lv_obj_get_scroll_y(t->list);
    lv_obj_clean(t->list);
    t->rev = svc_messages_rev(who);
    t->loaded = svc_post_loaded(who);
    t->n = 0;
    uint32_t shape = THREAD_SHAPE0;
    const uint32_t playing = svc_audio_playing(), played = svc_audio_played_ms();
    const uint16_t n = svc_messages_count(who);
    hist_view_t h;
    svc_messages_hist(who, &h);
    shape = thread_shape_hist(shape, &h);
    if (h.top == HIST_TOP_LOAD || h.top == HIST_TOP_LOADING) {
        ui_hist_row(t->list, true, h.top == HIST_TOP_LOADING, h.older, earlier, self);
    } else if (h.top == HIST_TOP_START) {
        int64_t now = 0;
        char when[24] = "";
        if (svc_rtc_epoch(&now)) convo_when(h.start_at, now, convo_zone_offset(now), when, sizeof when);
        ui_hist_start(t->list, when);
    }
    msg_t m = {0};
    for (uint16_t i = 0; i < n; i++) {
        if (!svc_messages_get(who, i, &m)) continue;
        shape = thread_shape_msg(shape, &m);
        thread_bubble_t tb;
        thread_bubble(&m, playing, played, &tb);
        drawn_t *d = i < SHOWN ? &t->drawn[t->n++] : NULL;
        if (d) *d = (drawn_t){.id = m.id, .shown = tb};
        ui_bubble_t b = {.mine = m.mine, .voice = m.voice, .pending = m.pending,
                         .playing = tb.playing, .unplayed = tb.unplayed, .prog = tb.prog,
                         .text = m.text, .dur = tb.dur, .status = m.status, .tag = m.id,
                         .parts = d ? &d->parts : NULL};
        lv_obj_t *line = ui_bubble(t->list, &b, self->accent, play, self);
        lv_obj_set_user_data(line, (void *)(uintptr_t)m.id);
    }
    if (h.bottom != HIST_BOTTOM_NONE)
        ui_hist_row(t->list, false, h.bottom == HIST_BOTTOM_LOADING, h.newer, newer, self);
    if (!n) {
        char line[80];
        if (t->loaded)
            snprintf(line, sizeof line, "No messages yet. Hold KEY to send %s one.", t->title);
        else
            snprintf(line, sizeof line, "Fetching messages…");
        ui_label_wrap(t->list, line, 18, UI_C_MUTED);
    }
    t->shape = thread_shape_end(shape, n, t->loaded);
    t->rebuilds++;
    lv_obj_update_layout(t->list);
    lv_obj_scroll_to_y(t->list, y, LV_ANIM_OFF);
    if (anchor_keep(t)) {
        if (h.top != HIST_TOP_LOADING && h.bottom != HIST_BOTTOM_LOADING) t->anchor_on = false;
    } else if (!h.paged && ui_pin_should(&t->pin, n ? m.id : 0)) {
        ui_page_pin_bottom(t->list);
    }
}

/* Rebuilt when what the list is built from changed, else updated where it stands. */
static void refresh(app_t *self)
{
    thread_t *t = self->state;
    const char *who = cfg(self)->thread;
    const uint32_t rev = svc_messages_rev(who);
    const bool loaded = svc_post_loaded(who);
    sibling_t s;
    /* "Load earlier · N more": counted from whatever the oldest message is now. */
    if (loaded) svc_convo_hist_open(who, device_of(self, &s));
    if (rev != t->rev || loaded != t->loaded) {
        hist_view_t h;
        svc_messages_hist(who, &h);
        uint32_t shape = thread_shape_hist(THREAD_SHAPE0, &h);
        const uint16_t n = svc_messages_count(who);
        msg_t m;
        for (uint16_t i = 0; i < n; i++)
            if (svc_messages_get(who, i, &m)) shape = thread_shape_msg(shape, &m);
        t->rev = rev;
        t->loaded = loaded;
        if (thread_shape_end(shape, n, loaded) != t->shape) {
            fill_list(self);
            return;
        }
    }
    update(self);
}

static void tick(lv_timer_t *tm)
{
    refresh(lv_timer_get_user_data(tm));
}

/* Her message streams from the box through the speaker. Once its audio starts it is heard, here,
 * on the box and so in the PWA (0.0.17, owner 2026-10-13: "A message should no longer be
 * considered unread if I even hit play once on it"). Tap again to stop. No auto-play: a message
 * arriving never makes a sound but the chime (owner's default, plan §1). */
static void play(lv_event_t *e)
{
    app_t *self = lv_event_get_user_data(e);
    uint32_t id = (uint32_t)(uintptr_t)lv_obj_get_user_data(lv_event_get_current_target(e));
    if (svc_audio_playing() == id) {
        svc_audio_stop();
    } else if (!svc_audio_play(id)) {
        const char *why = svc_audio_talk_refused();
        self->host->toast(why ? why : "One moment: still finishing the last one");
    }
    /* In place only: a rebuild here would delete the button whose event this is. */
    update(self);
}

static void thread_open(app_t *self, lv_obj_t *root)
{
    thread_t *t = self->state;
    refresh_identity(self);
    t->root = root;
    t->list = NULL;
    t->talk = (ui_talk_t){0};
    t->pin = (ui_pin_t){0};
    t->n = 0;
    t->anchor_on = false;
    ui_header(root, &t->icon, self->accent, t->title, back, self);
    t->list = ui_page(root, true, 60);
    ui_talk_hint(root);
    fill_list(self);
    t->tick = lv_timer_create(tick, PLAY_TICK_MS, self);
    svc_post_open(cfg(self)->thread);
}

static void end_talk(app_t *self, bool send)
{
    thread_t *t = self->state;
    if (!ui_talk_up(&t->talk)) return;
    ui_talk_close(&t->talk);
    talk_outcome_t o = svc_audio_talk_end(send);
    if (o == TALK_CANCELLED) self->host->toast("Cancelled — nothing sent");  /* spelling-ok: respelled with the next firmware build */
    if (o == TALK_TOO_SHORT) self->host->toast("Hold KEY the whole time you talk");
    if (o == TALK_FAILED) self->host->toast("Not sent — the box could not be reached");
}

static void tapped(void *user)
{
    end_talk(user, false);
}

static void capped(void *user)
{
    end_talk(user, true);
}

static void thread_close(app_t *self)
{
    thread_t *t = self->state;
    end_talk(self, false);
    svc_audio_stop();
    if (t->tick) lv_timer_delete(t->tick);
    t->tick = NULL;
    t->n = 0;
    /* Paged back, the thread opens on its newest next time: the window's memory goes now. */
    svc_convo_hist_live(cfg(self)->thread);
}

static bool on_event(app_t *self, const app_event_t *ev)
{
    thread_t *t = self->state;
    switch (ev->type) {
    case APP_EV_KEY_DOWN: {
        if (!svc_audio_talk_begin(TALK_TO_PERSON, cfg(self)->thread)) {
            const char *why = svc_audio_talk_refused();
            if (why) self->host->toast(why);
            return true;
        }
        /* A new message from KEY: the thread jumps back to its newest (owner-approved mock). */
        t->anchor_on = false;
        svc_convo_hist_live(cfg(self)->thread);
        char title[48];
        snprintf(title, sizeof title, "Message to %s", t->title);
        /* The box keeps 30 s of a message: the ring sends at its cap. */
        t->talk = (ui_talk_t){.cap_ms = POST_MAX_MS, .ms = svc_audio_talk_ms,
                              .level = svc_audio_level, .on_tap = tapped, .on_cap = capped,
                              .user = self};
        ui_talk_open(&t->talk, t->root, UI_C_STEEL, title);
        return true;
    }
    case APP_EV_KEY_UP: end_talk(self, true); return true;
    case APP_EV_BOOT:
        if (!ui_talk_up(&t->talk)) return false;
        end_talk(self, false);
        return true;
    case APP_EV_MSG_ARRIVED:
        if (!strcmp(ev->u.principal, cfg(self)->thread)) refresh(self);
        return false;
    default: return false;
    }
}

static void tile_state(app_t *self, ui_tile_state_t *out)
{
    /* Before the shell reads the title and the icon for this tile. */
    refresh_identity(self);
    out->badge = svc_messages_unplayed(cfg(self)->thread);
}

static bool can_clear(app_t *self)
{
    (void)self;
    return true;
}

/* This panel's view only: the messages stay on the box and in the PWA, and the next list from
 * the box (a new message, or the thread opened again) brings the last four back. */
static void clear(app_t *self)
{
    svc_audio_stop();
    svc_messages_clear(cfg(self)->thread);
}

static void describe(app_t *self, dbg_json_t *w)
{
    thread_t *t = self->state;
    sibling_t s;
    dbg_json_str(w, "thread", cfg(self)->thread);
    dbg_json_str(w, "name", t->title);
    dbg_json_str(w, "device_id", svc_siblings_slot(cfg(self)->slot, &s) ? s.device_id : "");
    dbg_json_bool(w, "talking", ui_talk_up(&t->talk));
    dbg_json_int(w, "playing", svc_audio_playing());
    dbg_json_bool(w, "loaded", svc_post_loaded(cfg(self)->thread));
    dbg_json_int(w, "pinned_to", t->pin.last_id);
    /* How often the list was built from scratch: a play must not move it (0.0.17). */
    dbg_json_int(w, "rebuilds", t->rebuilds);
}

bool app_thread_make(app_t *app, const app_thread_config_t *c, uint8_t page, uint8_t slot)
{
    if (s_made >= APP_THREAD_INSTANCES) return false;
    thread_t *t = &s_inst[s_made++];
    *app = (app_t){
        .id = c->thread,
        .title = t->title,
        .icon = &t->icon,
        .page = page,
        .slot = slot,
        .config = c,
        .open = thread_open,
        .close = thread_close,
        .on_event = on_event,
        .tile_state = tile_state,
        .describe = describe,
        .can_clear = can_clear,
        .clear = clear,
        .state = t,
    };
    refresh_identity(app);
    return true;
}
