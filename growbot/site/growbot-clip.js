/* Short clips: Dave watches a moment instead of seeing one picture of it (owner, 2026-12-25:
   "maybe he needs to be able to capture low resolution video when he's interested in a dynamic
   event?"; the plan, its measurements and the owner's two picks are in
   docs/archive/GROWBOT_CLIP_PLAN.md).

   A still answers what is there; a clip answers what just happened. Measured on the box
   (2026-12-26): from one still of a rolled ball he made up the motion, from 8 frames he told
   its way. A 320 px frame is ~65 tokens with its label and ~0.15 s of prefill, so a clip is
   held to CLIP_MAX frames: 8 to 12 keep a turn at about 1.5 to 3 s. A smaller frame saves
   nothing (the engine scales small pictures up to its floor) and loses the detail.

   While the eye is open and the page shows, the camera tick feeds a ring of RING_MS of 320 px
   frames (4 a second, 2 on low power), so a clip holds the start of an event, not only what
   came after he noticed. Three things start one:
   - MOTION: the frame difference jumps past MOTION_FD while he is still (no walk, gesture,
     ride or carry: then everything moves and the frames are blur), awake, not dreaming,
     paused or travelling, and the jump is not the whole picture brightening or darkening
     (a light switched on). At most one every GAP_MS, or ALONE_GAP_MS when nobody is around
     (no face or speech in PERSON_MS): an empty room cannot spend turns on curtains, and he
     still notices the cat (owner's pick, 2026-12-25). The clip runs PRE_MS before the jump
     and POST_MS after it.
   - ASKED: a person's words "watch this" (and the like) film the next AHEAD_MS.
   - HIS OWN: "watch":true in his reply films the next AHEAD_MS, at most once every
     SELF_GAP_MS, and never from a turn his own watch set off.
   A finished clip waits up to TTL_MS for a turn to take it, and asks for one (think) every
   RETRY_MS until one does: a turn in flight or one that just ran refuses, and the next try
   lands.

   The frames live in this page's memory only: they ride the one request that takes them and
   are gone after it. The turn keeps one still of the clip in his looks, like any picture he
   is sent, which a dream clears (owner's pick, 2026-12-25). Nothing here is stored.

   The pure half (the ring, the triggers, the gaps, the pick, the words) runs in node; the page
   half reads the creature page's globals, passed in each tick by the page's own patch. */
(function (root) {
  "use strict";
  var RING_MS = 4000, PRE_MS = 1500, POST_MS = 1500, AHEAD_MS = 3000, CLIP_MAX = 12, CLIP_MIN = 4;
  var MOTION_FD = 3, LIGHT_SHARE = 0.6, GAP_MS = 20000, ALONE_GAP_MS = 120000, PERSON_MS = 60000;
  var ASK_GAP_MS = 5000, SELF_GAP_MS = 30000, TTL_MS = 12000, RETRY_MS = 700, STILL_ACT = 0.8;
  var PX = 320, PX_LOW = 240, Q = 0.55;
  var ASK_RE = /\b(?:watch|look at)\s+(?:this|that|me|what i do|what happens)\b|\bwatch\s+(?:closely|carefully)\b|\bkeep\s+(?:watching|an eye on (?:this|that))\b/i;

  /* The frames of the ring that a clip from `t0` to `t1` holds, oldest first, thinned evenly to
     CLIP_MAX keeping the first and the last. */
  function pick(ring, t0, t1) {
    var got = ring.filter(function (f) { return f.t >= t0 && f.t <= t1; }), out = [], i, k;
    if (got.length <= CLIP_MAX) return got;
    for (i = 0; i < CLIP_MAX; i++) {
      k = Math.round(i * (got.length - 1) / (CLIP_MAX - 1));
      if (out[out.length - 1] !== got[k]) out.push(got[k]);
    }
    return out;
  }

  /* Whether a tick's frame difference is something moving rather than the light changing: a
     lamp switched on moves every pixel the same way, so the mean's own shift is most of it. */
  function moved(fd, lumaShift) {
    if (!(fd > MOTION_FD)) return false;
    return !(Math.abs(lumaShift || 0) >= LIGHT_SHARE * fd);
  }

  /* Whether he may film on motion now: still, awake, and past the gap for who is around. */
  function mayFilm(s) {
    if (!s || !s.camOn || s.hidden || s.asleep || s.dreaming || s.paused || s.travel) return false;
    if (s.selfMove || s.riding || !(s.act < STILL_ACT)) return false;
    var alone = !(s.now - s.personT < PERSON_MS);
    var last = typeof s.lastClipT === "number" ? s.lastClipT : -Infinity;
    return s.now - last >= (alone ? ALONE_GAP_MS : GAP_MS);
  }

  /* The words beside each frame of a clip. They open "[camera" like every picture's, so a lane
     that cannot see drops them with the picture. */
  function label(f, eyeWord, now) {
    var c = f && f.c;
    if (!c) return "";
    var at = ((f.t - c.t0) / 1000).toFixed(1), len = ((c.t1 - c.t0) / 1000).toFixed(1);
    var ago = Math.max(0, Math.round((now - c.t1) / 1000));
    return "[camera clip (" + eyeWord + ") \u2014 frame " + (c.k + 1) + " of " + c.n + ", " + at + " s into " + len +
      " s" + (c.k + 1 === c.n ? ", ended " + (ago <= 1 ? "now" : ago + "s ago") : "") + "]";
  }

  /* The moment line that asks for the turn a clip waits on. */
  function moment(why) {
    var head = why === "asked" ? "your person asked you to watch, so your eye filmed the next few seconds"
      : why === "self" ? "you chose to watch, so your eye filmed the next few seconds"
      : "something moved in front of you, so your eye filmed the moment";
    return head + ". the pictures marked camera clip show it in order, oldest first: say what happened, if it matters to you.";
  }

  function make(opt) {
    opt = opt || {};
    var ring = [], clip = null, lastClipT = -Infinity, lastAskT = -Infinity, lastSelfT = -Infinity;
    var prevLuma = null, faceT = -Infinity, log = opt.log || function () {};
    function start(now, why, t0, t1) {
      clip = { why: why, t0: t0, t1: t1, ready: false, readyT: 0, tryT: 0, taken: false };
      lastClipT = now;
      log("clip_start", { why: why });
    }
    var me = {
      /* One camera tick. `s` carries the page's state: now, camOn, hidden, luma, fd (the 48x36
         frame difference), asleep, dreaming, paused, travel, selfMove (his own gesture or
         walk), riding, act (the phone's motion level), face (a detector sees one) and speechT
         (when someone last started talking). `grab()` returns a fresh base64 frame or "". */
      tick: function (s, grab) {
        var now = s.now, shift = prevLuma === null || !(s.luma >= 0) ? 0 : s.luma - prevLuma;
        prevLuma = s.luma >= 0 ? s.luma : null;
        if (s.face) faceT = now;
        if (!s.camOn || s.hidden) { ring = []; return null; }
        var j = grab ? grab() : "";
        if (j && !(ring.length && ring[ring.length - 1].j === j)) ring.push({ t: now, j: j });
        while (ring.length && now - ring[0].t > RING_MS) ring.shift();
        if (!clip && moved(s.fd, shift) && mayFilm({
          camOn: s.camOn, hidden: s.hidden, asleep: s.asleep, dreaming: s.dreaming, paused: s.paused,
          travel: s.travel, selfMove: s.selfMove, riding: s.riding, act: s.act, now: now,
          personT: Math.max(faceT, s.speechT > 0 ? s.speechT : -Infinity), lastClipT: lastClipT,
        })) start(now, "motion", now - PRE_MS, now + POST_MS);
        if (clip && !clip.ready && now >= clip.t1) {
          var fr = pick(ring, clip.t0, clip.t1);
          if (fr.length < CLIP_MIN) { log("clip_short", { why: clip.why, n: fr.length }); clip = null; return null; }
          clip.frames = fr.map(function (f, k) {
            return { t: f.t, j: f.j, c: { k: k, n: fr.length, t0: fr[0].t, t1: fr[fr.length - 1].t } };
          });
          clip.ready = true; clip.readyT = now;
        }
        if (clip && clip.ready && !clip.taken) {
          if (now - clip.readyT > TTL_MS) { log("clip_dropped", { why: clip.why }); clip = null; return null; }
          if (now - clip.tryT >= RETRY_MS) { clip.tryT = now; return { think: moment(clip.why), why: clip.why }; }
        }
        return null;
      },
      /* A person's words: "watch this" films what comes next. */
      heard: function (txt, now) {
        if (typeof txt !== "string" || !ASK_RE.test(txt) || clip || now - lastAskT < ASK_GAP_MS) return false;
        lastAskT = now; start(now, "asked", now, now + AHEAD_MS); return true;
      },
      /* His reply's "watch":true. `fromSelf`: the turn was one his own watch set off. */
      self: function (now, fromSelf) {
        if (fromSelf || clip || now - lastSelfT < SELF_GAP_MS) return false;
        lastSelfT = now; start(now, "self", now, now + AHEAD_MS); return true;
      },
      /* From think(): the finished clip's frames, which this turn takes, or null. */
      take: function (now) {
        if (!clip || !clip.ready || clip.taken || now - clip.readyT > TTL_MS) return null;
        clip.taken = true;
        var c = clip; clip = null;
        log("clip_sent", { why: c.why, n: c.frames.length, ms: c.frames[c.frames.length - 1].t - c.frames[0].t });
        return { frames: c.frames, why: c.why };
      },
      busy: function () { return !!clip; },
      ringSize: function () { return ring.length; },
    };
    return me;
  }

  var api = { make: make, pick: pick, moved: moved, mayFilm: mayFilm, label: label, moment: moment, ASK_RE: ASK_RE,
    RING_MS: RING_MS, PRE_MS: PRE_MS, POST_MS: POST_MS, AHEAD_MS: AHEAD_MS, CLIP_MAX: CLIP_MAX, CLIP_MIN: CLIP_MIN,
    GAP_MS: GAP_MS, ALONE_GAP_MS: ALONE_GAP_MS, PERSON_MS: PERSON_MS, SELF_GAP_MS: SELF_GAP_MS, TTL_MS: TTL_MS };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

  /* The page half. The camera tick calls gbClip.tick with the page's globals; think() calls
     take and label; heardText calls heard; a reply's "watch" calls self. */
  var canvas = null, clipper = make({ log: function (k, d) { try { root.logEv(k, d); } catch (e) {} } });
  function grab(video, low) {
    try {
      if (!video || !video.videoWidth) return "";
      if (!canvas) canvas = root.document.createElement("canvas");
      var w = low ? PX_LOW : PX, h = Math.round(w * (video.videoHeight || 240) / (video.videoWidth || 320));
      canvas.width = w; canvas.height = h;
      canvas.getContext("2d").drawImage(video, 0, 0, w, h);
      return canvas.toDataURL("image/jpeg", Q).split(",")[1] || "";
    } catch (e) { return ""; }
  }
  root.gbClip = {
    /* `s`: the page state (see make's tick); `video`: the camera element; `low`: low power;
       `think(moment, why)`: asks for the turn a finished clip waits on. */
    tick: function (s, video, low, think) {
      var ask = clipper.tick(s, function () { return grab(video, low); });
      if (ask && think) { try { think(ask.think, ask.why); } catch (e) {} }
    },
    heard: function (txt) { return clipper.heard(txt, Date.now()); },
    /* His reply's "watch":true. `fromWatch`: the turn took a clip his own watch filmed, and
       cannot set off another. */
    self: function (fromWatch) { return clipper.self(Date.now(), !!fromWatch); },
    take: function () { return clipper.take(Date.now()); },
    label: label,
    busy: function () { return clipper.busy(); },
  };
})(typeof globalThis !== "undefined" ? globalThis : this);
