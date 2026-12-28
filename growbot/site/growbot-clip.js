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
     and POST_MS after it. While a conversation is going (a person's words in TALK_MS), a
     motion clip asks for no turn of its own: it waits up to TALK_TTL_MS for the next one,
     most often the reply to that person, and rides it, marked as filmed while they talked,
     with the ring's newest frame after it so the reply still sees the present
     (owner, 2026-12-28: "if we're having a conversation, motion shouldn't interrupt it like
     that. But obviously if we are not talking and he's sitting there by himself and he
     detects motion, that should trigger a turn"). In twelve minutes with the owner and two
     kids that day, motion filmed every 20 s, and 22 of his 23 remarks of his own came from a
     clip, talking over the room. The talk is the page's _humanT (a person's turn that reached
     him), never a raw transcript: a phantom "thank you" or his own echo, which the page drops,
     must not keep an empty room quiet. If the talk ends while the clip waits, it asks as
     before, with a fresh TTL_MS to find a turn; if the TALK_TTL_MS runs out first, it is
     dropped, since motion that waited out a whole conversation is old news.
   - ASKED: a person's words "watch this" (and the like) film the next AHEAD_MS.
   - HIS OWN: "watch":true in his reply films the next AHEAD_MS, at most once every
     SELF_GAP_MS (ASK_GAP_MS on a turn answering his person, who asked him to look), and never
     from a turn his own watch set off. A watch that does not film says why in his turn record
     (watchNote), as one that does says so: on the 2026-12-26 drive he was refused inside the
     gap and told his person "let me do it now" with nothing filming, then that he had never
     watched at all.
   Motion does not film while he rides, nor for RIDE_HOLD_MS after: in a car the road always
   moves, and the ride flag flickers on a mounted phone, so on that drive motion filmed every
   20 s for half an hour.
   A finished clip waits up to TTL_MS for a turn to take it, and asks for one (think) every
   RETRY_MS until one does: a turn in flight or one that just ran refuses, and the next try
   lands.

   A reply held back because someone seemed to start talking (the page's floor yield) is kept
   for HELD_MAX_MS (hold). If no words come of it, which in a cab is road noise, it is said once
   the ear, the transcriber and his own voice have all been quiet for HELD_QUIET_MS. Real words
   start a person's turn, and any new turn lets it go (turnStart); an empty or noise transcript
   starts none, so it does not. A pause, a hidden page or another tab owning the soul drops it. On that drive
   10 clip replies were lost to the floor this way, his first watch's answer among them.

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
  var RIDE_HOLD_MS = 120000, HELD_MAX_MS = 20000, HELD_QUIET_MS = 2000;
  var TALK_MS = 60000, TALK_TTL_MS = 30000;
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
    if (typeof s.rideT === "number" && s.now - s.rideT < RIDE_HOLD_MS) return false;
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
    var end = c.k + 1 === c.n ? ", ended " + (ago <= 1 ? "now" : ago + "s ago") +
      (c.talk ? ", filmed while you were talking with your person: answer them first, and bring it up only if it matters" : "") : "";
    return "[camera clip (" + eyeWord + ") \u2014 frame " + (c.k + 1) + " of " + c.n + ", " + at + " s into " + len +
      " s" + end + "]";
  }

  /* The words his turn record carries about a watch he asked for: what his eye did, so the next
     turn knows whether he filmed. */
  function watchWords(r) {
    if (!r) return "";
    if (r.why === "filmed") return "(you chose to watch: your eye filmed the next few seconds)";
    if (r.why === "gap") return "(you chose to watch, but your eye could not film yet: it can film again in " + r.wait + " s)";
    if (r.why === "busy") return "(you chose to watch, but your eye was already filming)";
    if (r.why === "chain") return "(you chose to watch again, but a clip you chose cannot film another; you can choose to watch next time)";
    return "";
  }

  /* A held reply waiting for the ear to go quiet. */
  function makeHeld() {
    var item = null, busyT = -Infinity;
    return {
      hold: function (now, it) { item = it ? { it: it, t: now } : null; busyT = now; },
      cancel: function () { var had = !!item; item = null; return had; },
      /* `s`: busy (someone may be talking, a transcript is on its way, or he is speaking),
         inFlight, stop (asleep, paused, hidden, or the soul is another tab's). The item, or null. */
      tick: function (now, s) {
        if (!item) return null;
        if (now - item.t > HELD_MAX_MS || (s && s.stop)) { item = null; return null; }
        if (s && s.busy) { busyT = now; return null; }
        if ((s && s.inFlight) || now - busyT < HELD_QUIET_MS) return null;
        var it = item.it; item = null; return it;
      },
      waiting: function () { return !!item; },
    };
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
    var rideT = -Infinity, watchRes = null;
    var prevLuma = null, faceT = -Infinity, log = opt.log || function () {};
    function ttl(c) { return c.talk ? TALK_TTL_MS : TTL_MS; }
    function start(now, why, t0, t1) {
      clip = { why: why, t0: t0, t1: t1, ready: false, readyT: 0, tryT: 0, taken: false, talk: false };
      lastClipT = now;
      log("clip_start", { why: why });
    }
    var me = {
      /* One camera tick. `s` carries the page's state: now, camOn, hidden, luma, fd (the 48x36
         frame difference), asleep, dreaming, paused, travel, selfMove (his own gesture or
         walk), riding, act (the phone's motion level), face (a detector sees one), speechT
         (when someone last started talking) and humanT (a person's last turn). `grab()` returns a fresh base64 frame or "". */
      tick: function (s, grab) {
        var now = s.now, shift = prevLuma === null || !(s.luma >= 0) ? 0 : s.luma - prevLuma;
        prevLuma = s.luma >= 0 ? s.luma : null;
        if (s.face) faceT = now;
        if (s.riding) rideT = now;
        if (!s.camOn || s.hidden) { ring = []; return null; }
        var j = grab ? grab() : "";
        if (j && !(ring.length && ring[ring.length - 1].j === j)) ring.push({ t: now, j: j });
        while (ring.length && now - ring[0].t > RING_MS) ring.shift();
        if (!clip && moved(s.fd, shift) && mayFilm({
          camOn: s.camOn, hidden: s.hidden, asleep: s.asleep, dreaming: s.dreaming, paused: s.paused,
          travel: s.travel, selfMove: s.selfMove, riding: s.riding, act: s.act, now: now,
          personT: Math.max(faceT, s.speechT > 0 ? s.speechT : -Infinity), lastClipT: lastClipT,
          rideT: rideT,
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
          var talking = clip.why === "motion" && s.humanT > 0 && now - s.humanT < TALK_MS;
          if (talking && !clip.talk) { clip.talk = true; log("clip_rides", {}); }
          else if (!talking && clip.talk) { clip.talk = false; clip.readyT = now; }
          if (now - clip.readyT > ttl(clip)) { log("clip_dropped", { why: clip.why, talk: clip.talk ? 1 : 0 }); clip = null; return null; }
          if (!talking && now - clip.tryT >= RETRY_MS) { clip.tryT = now; return { think: moment(clip.why), why: clip.why }; }
        }
        return null;
      },
      /* A person's words: "watch this" films what comes next. */
      heard: function (txt, now) {
        if (typeof txt !== "string" || !ASK_RE.test(txt) || now - lastAskT < ASK_GAP_MS) return false;
        if (clip && clip.why === "motion" && clip.talk) clip = null;   // what they ask him to watch outranks motion waiting on the talk
        if (clip) return false;
        lastAskT = now; start(now, "asked", now, now + AHEAD_MS); return true;
      },
      /* His reply's "watch":true. `fromSelf`: the turn was one his own watch set off.
         `forPerson`: the turn answers his person, so the shorter gap a person's ask has. */
      self: function (now, fromSelf, forPerson) {
        var gap = forPerson ? ASK_GAP_MS : SELF_GAP_MS;
        if (fromSelf) { watchRes = { why: "chain" }; return false; }
        if (clip) { watchRes = { why: "busy" }; return false; }
        if (now - lastSelfT < gap) { watchRes = { why: "gap", wait: Math.ceil((gap - (now - lastSelfT)) / 1000) }; return false; }
        lastSelfT = now; watchRes = { why: "filmed" }; start(now, "self", now, now + AHEAD_MS); return true;
      },
      /* The words for the last watch he asked for, once; a new turn clears it (turnStart). */
      watchNote: function () { var w = watchWords(watchRes); watchRes = null; return w; },
      turnStart: function () { watchRes = null; },
      /* From think(): the finished clip's frames, which this turn takes, or null. */
      take: function (now) {
        if (!clip || !clip.ready || clip.taken || now - clip.readyT > ttl(clip)) return null;
        clip.taken = true;
        var c = clip; clip = null;
        if (c.talk) {
          c.frames.forEach(function (f) { f.c.talk = 1; });
          var nf = ring[ring.length - 1];
          if (nf && nf.t > c.frames[c.frames.length - 1].t + 1000) c.frames.push({ t: nf.t, j: nf.j });
        }
        log("clip_sent", { why: c.why, n: c.frames.length, ms: c.frames[c.frames.length - 1].t - c.frames[0].t });
        return { frames: c.frames, why: c.why };
      },
      busy: function () { return !!clip; },
      ringSize: function () { return ring.length; },
    };
    return me;
  }

  var api = { make: make, makeHeld: makeHeld, watchWords: watchWords, pick: pick, moved: moved, mayFilm: mayFilm,
    label: label, moment: moment, ASK_RE: ASK_RE, RIDE_HOLD_MS: RIDE_HOLD_MS, HELD_MAX_MS: HELD_MAX_MS,
    HELD_QUIET_MS: HELD_QUIET_MS, ASK_GAP_MS: ASK_GAP_MS,
    RING_MS: RING_MS, PRE_MS: PRE_MS, POST_MS: POST_MS, AHEAD_MS: AHEAD_MS, CLIP_MAX: CLIP_MAX, CLIP_MIN: CLIP_MIN,
    TALK_MS: TALK_MS, TALK_TTL_MS: TALK_TTL_MS, GAP_MS: GAP_MS, ALONE_GAP_MS: ALONE_GAP_MS, PERSON_MS: PERSON_MS, SELF_GAP_MS: SELF_GAP_MS, TTL_MS: TTL_MS };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

  /* The page half. The camera tick calls gbClip.tick with the page's globals; think() calls
     take and label; heardText calls heard; a reply's "watch" calls self. */
  var canvas = null, clipper = make({ log: function (k, d) { try { root.logEv(k, d); } catch (e) {} } });
  var held = makeHeld();
  /* The held reply's ear check: the ear open or recording, a person's turn just asked, a clip
     still on its way to words (_songAskBusy: judge, pitch score, transcript, namer), and his own
     voice or a queued line. Not the 5 s vadHoldUntil keeps
     after every clip: _sttBusy covers the transcript itself, and that flat 5 s outlived the
     hold in the cab, where road noise closes a clip every few seconds. Says it through the page's speak and puts it in the turn record the
     yield left quiet. The repeat check already kept it when the reply landed. */
  function heldBusy() {
    var n = Date.now(), human = root._humanT > 0 && n - root._humanT >= 0 && n - root._humanT < 5000;
    var talk = !!root.vadOn || !!root._pcmLive || !!root.recording || human;
    var mouth = typeof root._speechBusy === "function" ? root._speechBusy() : false;
    var onWay = typeof root._songAskBusy === "function" ? !!root._songAskBusy() : false;
    return talk || onWay || !!root._sttBusy || root._sttOvl > 0 || mouth;
  }
  function heldStop() {
    var owned = typeof root.soulOwned === "function" ? root.soulOwned() : true;
    return root.energyState === "asleep" || !!root.dreaming || !!root.paused || !!root.document.hidden || !owned;
  }
  function heldTick() {
    var it;
    try { it = held.tick(Date.now(), { busy: heldBusy(), inFlight: !!root.inFlight, stop: heldStop() }); } catch (e) { return; }
    if (!it) return;
    try {
      if (it.tr && it.tr.a === "(stayed quiet)") it.tr.a = it.say;
      var el = root.document.getElementById("say");
      if (el) el.textContent = it.say;
      root.speak(it.say, it.emo, it.lang);
      root.lastSpokeT = Date.now();
      if (typeof root.saveSoul === "function") root.saveSoul(root._live);
      root.logEv("held_said", { ms: Date.now() - it.t });
    } catch (e) {}
  }
  try { root.setInterval(heldTick, 250); } catch (e) {}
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
       cannot set off another. `forPerson`: the turn answers his person. */
    self: function (fromWatch, forPerson) { return clipper.self(Date.now(), !!fromWatch, !!forPerson); },
    watchNote: function () { return clipper.watchNote(); },
    /* A reply the floor yield held: {say, emo, lang, tr}. */
    hold: function (it) { it.t = Date.now(); held.hold(it.t, it); try { root.logEv("held", {}); } catch (e) {} },
    /* A new turn: the last one's watch words are spent and a held reply is superseded. */
    turnStart: function () { clipper.turnStart(); if (held.cancel()) { try { root.logEv("held_drop", { why: "turn" }); } catch (e) {} } },
    take: function () { return clipper.take(Date.now()); },
    label: label,
    busy: function () { return clipper.busy(); },
  };
})(typeof globalThis !== "undefined" ? globalThis : this);
