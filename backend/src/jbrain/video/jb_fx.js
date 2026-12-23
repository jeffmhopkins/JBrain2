/*
 * jb-fx.js: drawing, look, motion and text helpers for video pages (HTML_VIDEO_PLAN.md, V4).
 *
 * A page renders by seeking a paused GSAP timeline frame by frame, in parallel workers and in
 * any order, so every drawer here is a pure function of t: afterglow and smoothing come from
 * sampling the track at t - k/fps, never from state kept between frames, and noise is seeded.
 * Audio comes from window.JBAudio (vendor/jb-audio.js); without a track the drawers move
 * gently from t alone. Plain ES2017 with no imports: it is loaded by a bare <script> tag.
 */
(function (root) {
  "use strict";

  var TAU = Math.PI * 2, NB = 16, CLEAR = "rgba(0,0,0,0)";

  // ---- deterministic randomness

  function hash(a, b, seed) {
    var h = Math.imul(a | 0, 0x27d4eb2d) ^ Math.imul(b | 0, 0x165667b1);
    h ^= Math.imul(seed | 0, 0x9e3779b1);
    h = Math.imul(h ^ (h >>> 15), 0x85ebca6b);
    h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
  }

  // mulberry32: small, fast and good enough for placement and grain.
  function rng(seed) {
    var s = (seed | 0) ^ 0x6d2b79f5;
    return function () {
      s = (s + 0x6d2b79f5) | 0;
      var r = Math.imul(s ^ (s >>> 15), 1 | s);
      r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r;
      return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
    };
  }

  function fade(x) {
    return x * x * x * (x * (x * 6 - 15) + 10);
  }

  // Value noise in [-1, 1], smooth (quintic) between integer lattice points.
  function noise1(x, seed) {
    var i = Math.floor(x), f = fade(x - i), a = hash(i, 0, seed || 0);
    var b = hash(i + 1, 0, seed || 0);
    return (a + (b - a) * f) * 2 - 1;
  }

  function noise2(x, y, seed) {
    var s = seed || 0, i = Math.floor(x), j = Math.floor(y), u = fade(x - i), v = fade(y - j);
    var a = hash(i, j, s) + (hash(i + 1, j, s) - hash(i, j, s)) * u;
    var b = hash(i, j + 1, s) + (hash(i + 1, j + 1, s) - hash(i, j + 1, s)) * u;
    return (a + (b - a) * v) * 2 - 1;
  }

  // ---- issues: what a page asked for that JBFX could not do, each said once
  // A misspelt option or an unknown name fell back without a word, so a video came out plain
  // and nothing told the model why. Each one lands in JBFX.issues and on the console as
  // "JBFX issue: ...", which the renderer's check passes back to check_video.
  var issues = [], said = {}, MAX_ISSUES = 30, calling = null;

  function warn(msg) {
    var m = String(msg);
    var own = calling && m.indexOf(calling) === 0 && /[:\s]/.test(m.charAt(calling.length));
    if (calling && !own) m = calling + ": " + m;
    m = m.slice(0, 220);
    if (said[m] || issues.length > MAX_ISSUES) return;
    said[m] = 1;
    if (issues.length === MAX_ISSUES) m = "more issues than these; fix these first";
    issues.push(m);
    if (root.console) root.console.warn("JBFX issue: " + m);
  }

  function dist(a, b) {
    var row = [], i, j;
    for (j = 0; j <= b.length; j++) row[j] = j;
    for (i = 1; i <= a.length; i++) {
      var prev = row[0];
      row[0] = i;
      for (j = 1; j <= b.length; j++) {
        var was = row[j];
        row[j] = Math.min(row[j] + 1, row[j - 1] + 1, prev + (a[i - 1] === b[j - 1] ? 0 : 1));
        prev = was;
      }
    }
    return row[b.length];
  }

  // ' (did you mean "dur"?)' for the closest of `names`, or "" when none is close.
  function near(v, names) {
    var s = String(v).toLowerCase(), best = null, bd = Infinity;
    for (var i = 0; i < names.length; i++) {
      var n = String(names[i]), l = n.toLowerCase(), d = dist(s, l);
      if (l.length >= 3 && (s.indexOf(l) === 0 || l.indexOf(s) === 0)) d = Math.min(d, 1.5);
      if (d < bd) {
        bd = d;
        best = n;
      }
    }
    return best !== null && bd <= Math.max(2, s.length / 3) ? " (did you mean \"" + best + "\"?)" : "";
  }

  // A name from a short list ("bars ring wave"), or the default, said.
  function oneOf(v, list, what, d) {
    var ok = list.split(" ");
    if (v === undefined || v === null || ok.indexOf(v) >= 0) return v === undefined ? d : v;
    warn("unknown " + what + " \"" + v + "\", used \"" + d + "\"" + near(v, ok));
    return d;
  }

  // A named choice (a look, a style, a kind): the table's entry, or the default's, said.
  function named(table, what, v, d) {
    if (v !== undefined && v !== null && !Object.prototype.hasOwnProperty.call(table, v)) {
      warn("unknown " + what + " \"" + v + "\", used \"" + d + "\"" + near(v, Object.keys(table)));
      return table[d];
    }
    return table[v === undefined || v === null ? d : v];
  }

  function clamp(x, lo, hi) {
    return x < lo ? lo : x > hi ? hi : x;
  }

  // Canvas state is plain properties with setters, so they can be assigned as a group.
  function set(ctx, props) {
    for (var k in props) ctx[k] = props[k];
    return ctx;
  }

  // An ignored `dur` ran a 7.5 s Ken Burns for a 140 s video (2026-12-17), so where a helper
  // reads `duration` it takes `dur` too. Not the other way round: a title's, a lower third's,
  // a kinetic line's and a montage's `dur` is their time on screen, where `duration` is how
  // long they take to come in. The helpers whose `dur` is their whole length read `duration`.
  var ALIAS = { duration: "dur" };

  function opt(o, k, d) {
    if (!o) return d;
    if (o[k] !== undefined && o[k] !== null) return o[k];
    var a = ALIAS[k];
    return a && o[a] !== undefined && o[a] !== null ? o[a] : d;
  }

  // A lone colour string was indexed per character ("#" as a gradient stop threw), so it is a
  // one-colour list, as `color` is where `colors` is the option. False (no sky) stays.
  function colorsOpt(o, k, d) {
    var c = opt(o, k, null);
    if (c === null && k === "colors") c = opt(o, "color", null);
    if (c === null) return d;
    if (c === false) return c;
    var list = typeof c[0] === "number" ? [c] : [].concat(c);
    // A canvas takes colour strings only: an [r, g, b] list (0-255) was dropped without a word.
    list = list.map(function (x) {
      if (Array.isArray(x)) return rgba(x);
      if (typeof x !== "string") warn(k + ": " + JSON.stringify(x) + " is not a colour");
      return x;
    });
    return list.length ? list : d;
  }

  // ---- audio, real or synthetic

  var SYN_BPM = 120;

  function track() {
    var A = root.JBAudio;
    return A && A.duration > 0 ? A : null;
  }

  function fps() {
    var A = track();
    return A && A.fps > 0 ? A.fps : 30;
  }

  function synPhase(t, period) {
    var x = t / period;
    return x - Math.floor(x);
  }

  // The track's bands are linear amplitudes over each band's own loud end, so most of a song
  // sits far below 1: read in decibels over RANGE_DB, the way a meter shows them, so a band
  // with anything in it stands up off the floor instead of squashing to nothing.
  var RANGE_DB = 36;
  function heard(v) {
    return clamp(1 + (20 * Math.log10(Math.max(v, 1e-6))) / RANGE_DB, 0, 1);
  }

  // Without a track: a slow drifting spectrum tilted toward the bass, kicked on a 120 BPM grid.
  function rawBands(t) {
    var A = track();
    if (A) return A.bandsAt(t).map(heard);
    var kick = Math.exp(-6 * synPhase(t, 60 / SYN_BPM)), out = new Array(NB);
    for (var j = 0; j < NB; j++) {
      var n = 0.5 + 0.5 * noise2(j * 0.45, t * 0.9, 11);
      out[j] = clamp((0.25 + 0.5 * n) * (1 - j / 24) + kick * (j < 4 ? 0.35 : 0.1), 0, 1);
    }
    return out;
  }

  function rms(t) {
    var A = track();
    if (A) return A.rmsAt(t);
    return 0.35 + 0.15 * noise1(t * 0.7, 5) + 0.25 * Math.exp(-6 * synPhase(t, 60 / SYN_BPM));
  }

  function onset(t) {
    var A = track();
    return A ? A.onsetAt(t) : Math.exp(-10 * synPhase(t, 60 / SYN_BPM));
  }

  function beatPhase(t) {
    var A = track();
    // A track with no beat grid at all still gets the gentle 120 BPM pulse onBeats uses.
    if (!A || (!(A.beats && A.beats.length) && !(A.bpm > 0))) return synPhase(t, 60 / SYN_BPM);
    return A.beatPhase(t);
  }

  // Stateless smoothing (lifted from the spectrum recipe): each band is the peak of the last
  // few frames under an exponential release, so it rises at once and falls smoothly.
  function held(sample, t, smoothing) {
    var d = clamp(smoothing, 0, 0.95);
    var taps = d > 0 ? Math.min(14, Math.ceil(Math.log(0.04) / Math.log(d))) : 1, dt = 1 / fps();
    var out = null;
    for (var k = 0; k < taps; k++) {
      var b = sample(t - k * dt), w = Math.pow(d, k);
      if (!k) out = typeof b === "number" ? b : b.slice();
      else if (typeof b === "number") out = Math.max(out, b * w);
      else for (var j = 0; j < b.length; j++) out[j] = Math.max(out[j], b[j] * w);
    }
    return out;
  }

  // n values in [0, 1] from the 16 bands: cosine resampling, a 3-tap blur across neighbours,
  // `gain`, then a mild curve so the floor stays low and peaks stand out.
  function bands(t, n, smoothing, gain, floor) {
    var gn = Math.max(0, gain === undefined ? 1 : gain), fl = clamp(floor === undefined ? 0.03 : floor, 0, 0.9);
    n = Math.max(2, n || NB);
    var b = held(rawBands, t, smoothing === undefined ? 0.8 : smoothing), m = b.length - 1;
    var r = new Array(n);
    for (var i = 0; i < n; i++) {
      var x = (i / (n - 1)) * m, a = Math.floor(x), c = Math.min(m, a + 1);
      var f = (1 - Math.cos((x - a) * Math.PI)) / 2;
      r[i] = b[a] * (1 - f) + b[c] * f;
    }
    var s = new Array(n);
    for (var k = 0; k < n; k++) {
      var v = 0.25 * r[Math.max(0, k - 1)] + 0.5 * r[k] + 0.25 * r[Math.min(n - 1, k + 1)];
      s[k] = fl + (1 - fl) * Math.pow(Math.min(1, v * gn), 1.5);
    }
    return s;
  }

  function level(t, smoothing) {
    return held(rms, t, smoothing === undefined ? 0.75 : smoothing);
  }

  // ---- canvas plumbing

  function el(x) {
    return typeof x === "string" ? root.document.querySelector(x) : x;
  }

  function frameSize() {
    var r = root.document && root.document.querySelector("[data-composition-id]");
    var w = r && +r.getAttribute("data-width"), h = r && +r.getAttribute("data-height");
    return [w || 1920, h || 1080];
  }

  // The root's declared length, so helpers called before the timeline is padded out still
  // see the whole video.
  function rootDuration() {
    var r = root.document && root.document.querySelector("[data-composition-id]");
    return (r && +r.getAttribute("data-duration")) || 0;
  }

  function canvas(target, o) {
    var e = el(target), cv = e;
    // A drawer handed a selector must not resize back a canvas sized with explicit options.
    if (!o && e.__jbfxCanvas) return e.__jbfxCanvas.getContext("2d");
    if (!e.getContext) {
      cv = e.__jbfxCanvas;
      if (!cv) {
        cv = root.document.createElement("canvas");
        cv.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%";
        e.appendChild(cv);
        e.__jbfxCanvas = cv;
      }
    }
    var fs = frameSize(), w = opt(o, "width", e.clientWidth || fs[0]);
    var h = opt(o, "height", e.clientHeight || fs[1]);
    if (cv.width !== w) cv.width = w;
    if (cv.height !== h) cv.height = h;
    return cv.getContext("2d");
  }

  // A drawer takes a 2D context, a canvas, or an element (or selector) to draw a canvas into.
  function ctxOf(x) {
    if (x && x.canvas && x.fillRect) return x;
    var e = el(x);
    if (e && e.getContext) return e.getContext("2d");
    return canvas(e);
  }

  function box(ctx, o) {
    var x = opt(o, "x", 0), y = opt(o, "y", 0), w = opt(o, "w", ctx.canvas.width - x);
    var h = opt(o, "h", ctx.canvas.height - y);
    return { x: x, y: y, w: w, h: h, u: Math.min(w, h) / 100 };
  }

  function clear(target, color) {
    var ctx = ctxOf(target);
    var w = ctx.canvas.width, h = ctx.canvas.height;
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    set(ctx, { globalAlpha: 1, globalCompositeOperation: "source-over" });
    ctx.fillStyle = color || "#000";
    if (color) ctx.fillRect(0, 0, w, h);
    else ctx.clearRect(0, 0, w, h);
    ctx.restore();
    var g = ctx.canvas.__jbfxGrain;
    if (g) g.getContext("2d").clearRect(0, 0, g.width, g.height);
    return ctx;
  }

  // A phosphor trace: a wide soft halo, the line itself in a glow, then a near-white core.
  function phosphor(ctx, path, color, width, glow, alpha) {
    var stroke = function (props) {
      set(ctx, props);
      path();
      ctx.stroke();
    };
    ctx.save();
    set(ctx, { lineCap: "round", lineJoin: "round", strokeStyle: color });
    if (glow > 0) {
      stroke({ globalAlpha: 0.16 * alpha, lineWidth: width * 5 });
      set(ctx, { shadowColor: color, shadowBlur: width * 5 * glow });
    }
    stroke({ globalAlpha: alpha, lineWidth: width });
    if (glow > 0) {
      stroke({ shadowBlur: 0, globalCompositeOperation: "lighter", globalAlpha: 0.55 * alpha,
        strokeStyle: "#ffffff", lineWidth: Math.max(1, width * 0.4) });
    }
    ctx.restore();
  }

  function stops(g) {
    for (var i = 1; i < arguments.length; i += 2) g.addColorStop(arguments[i], arguments[i + 1]);
    return g;
  }

  function polyline(ctx, pts) {
    return function () {
      ctx.beginPath();
      for (var i = 0; i < pts.length; i += 2) {
        if (i) ctx.lineTo(pts[i], pts[i + 1]);
        else ctx.moveTo(pts[i], pts[i + 1]);
      }
    };
  }

  // ---- audio drawers

  function spectrum(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), style = oneOf(opt(o, "style", "bars"), "bars ring wave", "style", "bars");
    var cols = colorsOpt(o, "colors", ["#8ad8ff", "#b48cff"]), c1 = cols[0], c2 = cols[1] || cols[0];
    var sm = opt(o, "smoothing", 0.8), glow = opt(o, "glow", 1), mirror = opt(o, "mirror", true);
    var gn = opt(o, "gain", 1), fl = opt(o, "floor", 0.03);
    var lv = level(t), p = Math.exp(-5 * beatPhase(t)), U = b.u;
    ctx.save();
    ctx.shadowColor = c1;
    ctx.shadowBlur = glow * U * (1.2 + 2.2 * lv);
    if (style === "ring") {
      var nr = opt(o, "bands", 120), half = Math.ceil(nr / 2), v = bands(t, mirror ? half : nr, sm, gn, fl);
      var s = Math.min(b.w, b.h), r0 = opt(o, "radius", s * 0.2) * (1 + 0.04 * p);
      var reach = Math.max(U * 4, Math.min(s / 2 - r0 - U * 2, s * 0.2));
      var cx = b.x + b.w / 2, cy = b.y + b.h / 2;
      var rot = t * 0.08, g = ctx.createRadialGradient(cx, cy, r0, cx, cy, r0 + reach);
      g.addColorStop(0, c1);
      g.addColorStop(1, c2);
      ctx.strokeStyle = g;
      ctx.lineCap = "round";
      ctx.lineWidth = ((TAU * r0) / nr) * 0.55;
      for (var i = 0; i < nr; i++) {
        var k = mirror ? (i < half ? i : nr - 1 - i) : i, a = rot + (i / nr) * TAU - Math.PI / 2;
        var l = U * 1.2 + v[k] * reach, ca = Math.cos(a), sa = Math.sin(a);
        ctx.beginPath();
        ctx.moveTo(cx + ca * (r0 + U), cy + sa * (r0 + U));
        ctx.lineTo(cx + ca * (r0 + U + l), cy + sa * (r0 + U + l));
        ctx.stroke();
      }
      ctx.shadowBlur = 0;
      var core = ctx.createRadialGradient(cx, cy, 0, cx, cy, r0 * 0.92);
      stops(core, 0, c2, 1, CLEAR);
      ctx.globalAlpha = 0.15 + 0.4 * lv;
      ctx.fillStyle = core;
      ctx.beginPath();
      ctx.arc(cx, cy, r0 * 0.92, 0, TAU);
      ctx.fill();
    } else if (style === "wave") {
      var nw = opt(o, "bands", 64), vw = bands(t, nw, sm, gn, fl), mid = b.y + b.h / 2;
      var amp = b.h * 0.46 * (0.85 + 0.25 * p), steps = Math.max(120, Math.round(b.w / 6));
      var layers = [
        [1, 0, 1, c1],
        [1.6, 2.1, 0.55, c2],
        [2.3, 4.2, 0.32, c2],
      ];
      ctx.shadowBlur = 0;
      for (var li = 0; li < layers.length; li++) {
        var L = layers[li];
        for (var side = 0; side < (mirror ? 2 : 1); side++) {
          var pts = [];
          for (var si = 0; si <= steps; si++) {
            var f = si / steps, kk = f * (nw - 1), ka = Math.floor(kk);
            var kb = Math.min(nw - 1, ka + 1), e = vw[ka] + (vw[kb] - vw[ka]) * (kk - ka);
            var y = Math.sin(f * Math.PI * 6 * L[0] + t * 2.2 * L[0] + L[1]) * e * amp;
            pts.push(b.x + f * b.w, mid + (side ? -y : y) * Math.sin(Math.PI * f));
          }
          var lw = U * (li === 0 ? 0.45 : 0.3);
          phosphor(ctx, polyline(ctx, pts), L[3], lw, glow, L[2] * (side ? 0.45 : 1));
        }
      }
    } else {
      var n = opt(o, "bands", 56), vb = bands(t, n, sm, gn, fl), bw = b.w / n;
      var base = mirror ? b.y + b.h * 0.76 : b.y + b.h, mh = mirror ? b.h * 0.74 : b.h;
      var gr = stops(ctx.createLinearGradient(0, base - mh, 0, base), 0, c1, 1, c2);
      ctx.fillStyle = gr;
      var rad = bw * 0.32;
      for (var bi = 0; bi < n; bi++) {
        var hh = Math.max(rad * 2, vb[bi] * mh);
        ctx.beginPath();
        rrect(ctx, b.x + bi * bw + bw * 0.18, base - hh, bw * 0.64, hh, rad);
        ctx.fill();
      }
      if (mirror) {
        ctx.shadowBlur = 0;
        var rg = ctx.createLinearGradient(0, base, 0, base + b.h * 0.24);
        stops(rg, 0, c2, 1, CLEAR);
        ctx.fillStyle = rg;
        ctx.globalAlpha = 0.28;
        for (var ri = 0; ri < n; ri++) {
          var rh = Math.max(rad * 2, vb[ri] * mh * 0.32);
          ctx.beginPath();
          rrect(ctx, b.x + ri * bw + bw * 0.18, base + b.u * 0.8, bw * 0.64, rh, rad);
          ctx.fill();
        }
      }
    }
    ctx.restore();
    return ctx;
  }

  function rrect(ctx, x, y, w, h, r) {
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, Math.min(r, w / 2, h / 2));
    else ctx.rect(x, y, w, h);
  }

  // No raw samples reach the page, so the trace is rebuilt from the bands: one sine per band,
  // low bands slow across the screen and high bands fast, drifting in phase with t like a
  // scope that is not quite triggered, then soft-clipped so loud passages saturate gracefully.
  // v is bands(t, NB, 0.5), read once a trace: per point it cost 32 ms a frame.
  function scopeWave(t, k, x, v) {
    var s = 0;
    for (var j = 0; j < NB; j++) {
      var cyc = 2 * Math.pow(1.24, j), ph = t * TAU * (0.04 + 0.05 * j) + j * 1.7;
      s += (v[j] / (1 + Math.abs(j - 4) * 0.3)) * Math.sin(TAU * cyc * x + ph);
    }
    // The bands now read as a meter does (near half on a typical frame), so the sum is scaled
    // back to keep loud passages a rounded trace rather than a clipped square.
    return Math.tanh(s * k * 0.3);
  }

  function oscilloscope(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), color = opt(o, "color", "#5dffa0");
    var glow = opt(o, "glow", 1), th = opt(o, "thickness", Math.max(1.5, b.u * 0.35));
    var gain = opt(o, "gain", 1), ghosts = Math.max(0, Math.min(12, opt(o, "persistence", 4) | 0));
    var mode = oneOf(opt(o, "mode", "wave"), "wave lissajous", "mode", "wave"), dt = 1 / fps();
    for (var g = ghosts; g >= 0; g--) {
      var tg = t - g * dt, pts = [];
      if (mode === "lissajous") {
        var v = bands(tg, 3, 0.6), sz = (Math.min(b.w, b.h) / 2) * 0.82 * gain;
        var ax = 0.45 + 0.55 * v[0], ay = 0.45 + 0.55 * v[1], p1 = tg * 0.6, p2 = tg * 0.37;
        for (var i = 0; i <= 600; i++) {
          var th2 = (i / 600) * TAU;
          var lx = Math.sin(3 * th2 + p1) + 0.3 * v[2] * Math.sin(11 * th2 + tg * 2.3);
          var ly = Math.sin(2 * th2 + p2) + 0.3 * v[2] * Math.sin(13 * th2 + tg * 1.9);
          pts.push(b.x + b.w / 2 + (lx / 1.3) * ax * sz, b.y + b.h / 2 + (ly / 1.3) * ay * sz);
        }
      } else {
        var n = Math.max(200, Math.round(b.w / 3)), vg = bands(tg, NB, 0.5);
        for (var s = 0; s <= n; s++) {
          var x = s / n;
          pts.push(b.x + x * b.w, b.y + b.h / 2 - scopeWave(tg, 1.4 * gain, x, vg) * b.h * 0.42);
        }
      }
      var a = g ? 0.5 * Math.pow(0.55, g) : 1;
      phosphor(ctx, polyline(ctx, pts), color, th, g ? 0 : glow, a);
    }
    return ctx;
  }

  function waveform(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), win = Math.max(0.1, opt(o, "window_s", 6));
    var color = opt(o, "color", "#7fe3ff"), fill = opt(o, "fill", color), glow = opt(o, "glow", 1);
    var mirror = opt(o, "mirror", true), gain = opt(o, "gain", 1), head = opt(o, "head", true);
    var f = fps();
    // Samples sit on the frame grid and slide by t's fraction, so the scroll is smooth.
    var last = Math.floor(t * f), n = Math.ceil(win * f) + 2, raw = [];
    for (var i = 0; i < n + 2; i++) {
      var ts = (last - i + 1) / f, lv = rms(ts);
      raw.push(clamp((0.65 * lv * lv + 0.4 * onset(ts)) * gain, 0, 1));
    }
    var mid = mirror ? b.y + b.h / 2 : b.y + b.h, amp = mirror ? b.h * 0.46 : b.h * 0.92, top = [];
    for (var k = 1; k <= n; k++) {
      var tk = (last - k + 1) / f, v = 0.25 * raw[k - 1] + 0.5 * raw[k] + 0.25 * raw[k + 1];
      var x = b.x + b.w * (1 - (t - tk) / win);
      top.push(Math.max(b.x, Math.min(b.x + b.w, x)), mid - (0.02 + 0.98 * v) * amp);
    }
    var path = polyline(ctx, top);
    ctx.save();
    var gr = ctx.createLinearGradient(0, mid - amp, 0, mirror ? mid + amp : mid);
    stops(gr, 0, fill, mirror ? 0.5 : 1, CLEAR);
    if (mirror) gr.addColorStop(1, fill);
    ctx.globalAlpha = 0.3;
    ctx.fillStyle = gr;
    path();
    for (var d = top.length - 2; d >= 0; d -= 2) {
      ctx.lineTo(top[d], mirror ? 2 * mid - top[d + 1] : mid);
    }
    ctx.closePath();
    ctx.fill();
    ctx.restore();
    var th = Math.max(1.5, b.u * 0.3);
    phosphor(ctx, path, color, th, glow, 1);
    if (mirror) {
      var low = top.slice();
      for (var m = 1; m < low.length; m += 2) low[m] = 2 * mid - low[m];
      phosphor(ctx, polyline(ctx, low), color, th, glow, 0.6);
    }
    if (head) {
      ctx.save();
      ctx.fillStyle = "#ffffff";
      ctx.shadowColor = color;
      ctx.shadowBlur = b.u * 3 * glow;
      ctx.beginPath();
      ctx.arc(top[0], top[1], th * 1.8, 0, TAU);
      ctx.fill();
      ctx.restore();
    }
    return ctx;
  }

  // A segmented VU bar: the level under a short release, and a peak marker that falls back
  // from the loudest of the last second and a half, all sampled back from t.
  function meter(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), vertical = opt(o, "vertical", b.h >= b.w);
    var segs = opt(o, "segments", 24), cols = colorsOpt(o, "colors", ["#3dffa8", "#ffd23d", "#ff4d5e"]);
    var glow = opt(o, "glow", 1), gain = opt(o, "gain", 1.15);
    var v = clamp(level(t, opt(o, "smoothing", 0.75)) * gain, 0, 1), f = fps(), peak = v;
    for (var k = 1; k < 1.5 * f; k++) {
      var age = k / f;
      peak = Math.max(peak, clamp(rms(t - age) * gain, 0, 1) - 0.9 * age * age);
    }
    var lit = Math.round(v * segs), pk = Math.min(segs - 1, Math.round(peak * segs) - 1);
    var len = vertical ? b.h : b.w, step = len / segs, gap = step * 0.22;
    ctx.save();
    for (var i = 0; i < segs; i++) {
      var r = i / segs;
      var c = r < 0.7 ? cols[0] : r < 0.88 ? cols[1] || cols[0] : cols[2] || cols[1] || cols[0];
      var on = i < lit || i === pk;
      ctx.globalAlpha = on ? 1 : 0.12;
      ctx.fillStyle = c;
      ctx.shadowColor = c;
      ctx.shadowBlur = on ? b.u * 2.5 * glow : 0;
      if (vertical) {
        ctx.fillRect(b.x, b.y + b.h - (i + 1) * step + gap / 2, b.w, step - gap);
      } else {
        ctx.fillRect(b.x + i * step + gap / 2, b.y, step - gap, b.h);
      }
    }
    ctx.restore();
    return ctx;
  }

  // ---- looks

  function glow(target, drawFn, o) {
    if (typeof drawFn === "number") return glow(target, o, arguments[3]);
    var ctx = ctxOf(target);
    var color = opt(o, "color", typeof ctx.strokeStyle === "string" ? ctx.strokeStyle : "#ffffff");
    var blur = opt(o, "blur", 18), passes = Math.max(1, opt(o, "passes", 2));
    for (var i = passes - 1; i >= 0; i--) {
      ctx.save();
      ctx.shadowColor = color;
      ctx.shadowBlur = blur * Math.pow(2, i);
      if (i) ctx.globalAlpha *= 0.6;
      drawFn(ctx);
      ctx.restore();
    }
    return ctx;
  }

  var grainTiles = {}, grainKeys = [], grainLayers = [];

  // Overlay inside a canvas over the picture blends with its transparent pixels, leaving the
  // tile's grey as a veil that lifted black ~10/255. So a page's canvas gets its grain on a
  // root layer CSS blends with the frame beneath (beside the canvas it would blend only inside
  // a host with a z-index), following the canvas's place, opacity and visibility.
  function grainLayer(cv) {
    var host = rootEl(), gs = root.getComputedStyle;
    if (!cv || !cv.parentNode || !cv.getBoundingClientRect || !host || !gs) return null;
    var g = cv.__jbfxGrain, op = 1, shown = gs(cv).visibility !== "hidden";
    if (!g) {
      g = cv.__jbfxGrain = root.document.createElement("canvas");
      g.style.cssText = "position:absolute;pointer-events:none;mix-blend-mode:overlay;z-index:8500";
      host.appendChild(g);
      grainLayers.push(g);
    }
    if (g.width !== cv.width) g.width = cv.width;
    if (g.height !== cv.height) g.height = cv.height;
    for (var e = cv; e && e !== host && e.nodeType === 1; e = e.parentNode) {
      var cs = gs(e), a = parseFloat(cs.opacity);
      op *= isNaN(a) ? 1 : a;
      if (cs.display === "none") shown = false;
    }
    // The root may be scaled to fit the window.
    var r = cv.getBoundingClientRect(), hr = host.getBoundingClientRect();
    var k = host.offsetWidth ? hr.width / host.offsetWidth : 1;
    set(g.style, { left: (r.left - hr.left) / k + "px", top: (r.top - hr.top) / k + "px",
      width: r.width / k + "px", height: r.height / k + "px", opacity: String(op),
      visibility: shown ? "visible" : "hidden" });
    var gc = g.getContext("2d");
    gc.clearRect(0, 0, g.width, g.height);
    return gc;
  }

  // ---- a look on one layer: a static overlay div inside each target element

  // A 0-1 strength, clamped, and said when it was out of range or not a number.
  function amount01(o, d, hi) {
    var v = opt(o, "strength", d), top = hi || 1;
    if (typeof v !== "number" || v !== v) {
      warn("strength " + JSON.stringify(v) + " is not a number, used " + d);
      return d;
    }
    if (v < 0 || v > top) warn("strength " + v + " is outside 0-" + top + ", used " + clamp(v, 0, top));
    return clamp(v, 0, top);
  }

  // The elements an element-scoped look goes on, or null for a drawer's (ctx, t, o) form: a 2D
  // context, a canvas, or a drawer's host (an element JBFX.canvas already drew into).
  function layers(target) {
    if (!target || target.fillRect) return null;
    var d = root.document, list = typeof target === "string" ? d.querySelectorAll
      ? d.querySelectorAll(target) : [el(target)] : target;
    list = list && typeof list.length === "number" && !list.tagName
      ? Array.prototype.slice.call(list) : [list];
    list = list.map(function (x) { return x && x.el ? x.el : x; }).filter(Boolean);
    if (!list.length) warn("no element matches " + target);
    if (list.some(function (e) { return e.getContext || e.__jbfxCanvas; })) return null;
    return list.map(function (e) {
      if (!/^(IMG|VIDEO)$/.test(e.tagName || "")) return e;
      // A picture holds no children: its own shot (the element around it) takes the layer.
      var p = e.parentNode;
      if (p && p.children && p.children.length === 1) return p;
      warn("an <" + e.tagName.toLowerCase() + "> holds no overlay: give the element around it");
      return null;
    }).filter(Boolean);
  }

  // One overlay per host and kind, built once and then only restyled: it is DOM above the
  // host's picture, so it follows the host's visibility, transforms and slides' cuts, and costs
  // no drawing per frame. The host isolates it, so it reaches nothing outside the host.
  function layerOf(e, kind) {
    var key = "__jbfx" + kind, ov = e[key];
    if (ov) return ov;
    var gs = root.getComputedStyle, cs = gs ? gs(e) : null;
    // A static box of positioned shots (a bare data-shots div) has no height of its own:
    // made to fill its containing block, it holds them where they were and the overlay too.
    if (cs && cs.position === "static") {
      if (e.offsetHeight) e.style.position = "relative";
      else set(e.style, { position: "absolute", left: "0", top: "0", width: "100%", height: "100%" });
    }
    e.style.isolation = "isolate";
    ov = e[key] = root.document.createElement("div");
    ov.__jbfxOverlay = true;
    ov.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;" +
      "pointer-events:none;z-index:99999";
    e.appendChild(ov);
    return ov;
  }

  function vignetteLayer(hosts, o) {
    var s = amount01(o, 0.55), inner = clamp(opt(o, "inner", 0.45), 0, 0.99);
    var c = opt(o, "color", "#000000");
    c = Array.isArray(c) ? rgba(c) : c;
    hosts.forEach(function (e) {
      set(layerOf(e, "Vignette").style, { opacity: String(s), background: "radial-gradient(" +
        "ellipse farthest-corner at 50% 50%, rgba(0,0,0,0) " + (inner * 100).toFixed(1) + "%, " +
        c + " 100%)" });
    });
    return hosts;
  }

  var GRAIN_N = 8, GRAIN_T = 128, grainSets = {};

  // Eight seeded noise tiles, made once per seed as images CSS repeats.
  function grainSet(seed) {
    if (grainSets[seed]) return grainSets[seed];
    var out = [];
    for (var n = 0; n < GRAIN_N; n++) {
      var cv = root.document.createElement("canvas");
      cv.width = cv.height = GRAIN_T;
      var c = cv.getContext("2d"), img = c.createImageData(GRAIN_T, GRAIN_T);
      var r = rng(hash(n, seed, 313) * 4294967296);
      for (var i = 0; i < img.data.length; i += 4) {
        img.data[i] = img.data[i + 1] = img.data[i + 2] = clamp(128 + (r() + r() + r() - 1.5) * 80, 0, 255);
        img.data[i + 3] = 255;
      }
      c.putImageData(img, 0, 0);
      out.push("url(" + cv.toDataURL() + ")");
    }
    return (grainSets[seed] = out);
  }

  // Each frame shows a tile and an offset hashed from its frame number, so a seek in any order
  // lands on the same grain; the overlay blends with the host's picture alone.
  function grainLayerOn(hosts, tl, o) {
    var s = amount01(o, 0.3), seed = opt(o, "seed", 1), px = GRAIN_T * opt(o, "size", 1);
    var tiles = grainSet(seed), rate = opt(o, "fps", 0);
    var ovs = hosts.map(function (e) {
      var ov = layerOf(e, "GrainEl");
      set(ov.style, { opacity: String(s), mixBlendMode: "overlay", backgroundSize: px + "px " + px + "px" });
      return ov;
    });
    var at = function (t) {
      var f = Math.round(t * (rate || fps())), k = Math.floor(hash(f, seed, 29) * GRAIN_N);
      var pos = Math.floor(hash(f, seed, 31) * px) + "px " + Math.floor(hash(f, seed, 37) * px) + "px";
      ovs.forEach(function (ov) {
        if (ov.style.backgroundImage !== tiles[k]) ov.style.backgroundImage = tiles[k];
        ov.style.backgroundPosition = pos;
      });
    };
    if (tl) drawLoop(tl, at);
    else {
      warn("no timeline to follow, so the grain holds still: set window.__timelines.main first" +
        " or call grain(el, tl, {...})");
      at(0);
    }
    return hosts;
  }

  // Film grain: one seeded noise tile per frame, the same however the render is split. Off the
  // page (a canvas the picture is drawn into) it overlays the canvas itself. Given an element
  // or selector and no t, it grains that layer alone (grainLayerOn).
  function grain(target, t, o) {
    if (typeof t !== "number") {
      var hosts = layers(target);
      if (hosts) {
        var tl = t && t.eventCallback ? t : null;
        var tls = root.__timelines;
        return grainLayerOn(hosts, tl || (tls && tls.main) || null, tl ? o : t);
      }
    }
    var ctx = ctxOf(target), amount = opt(o, "amount", 0.07), seed = opt(o, "seed", 1);
    var size = opt(o, "size", 1.5), frame = Math.round(t * opt(o, "fps", fps()));
    var key = seed + ":" + frame, tile = grainTiles[key];
    if (!tile) {
      var T = 192;
      tile = root.document.createElement("canvas");
      tile.width = T;
      tile.height = T;
      var tc = tile.getContext("2d"), img = tc.createImageData(T, T);
      var r = rng(hash(frame, seed, 77) * 4294967296);
      for (var i = 0; i < img.data.length; i += 4) {
        var g = 128 + (r() + r() + r() - 1.5) * 150;
        img.data[i] = img.data[i + 1] = img.data[i + 2] = clamp(g, 0, 255);
        img.data[i + 3] = 255;
      }
      tc.putImageData(img, 0, 0);
      grainTiles[key] = tile;
      grainKeys.push(key);
      if (grainKeys.length > 4) delete grainTiles[grainKeys.shift()];
    }
    var off = rng(frame * 31 + seed), layer = grainLayer(ctx.canvas), gc = layer || ctx;
    gc.save();
    gc.globalAlpha = amount;
    gc.globalCompositeOperation = layer ? "source-over" : "overlay";
    gc.fillStyle = gc.createPattern(tile, "repeat");
    gc.translate(-off() * 192 * size, -off() * 192 * size);
    gc.scale(size, size);
    gc.fillRect(0, 0, ctx.canvas.width / size + 192, ctx.canvas.height / size + 192);
    gc.restore();
    return ctx;
  }

  // These take no t, but a page calling them (ctx, t, {...}) lost its options to t.
  function scanlines(target, o) {
    if (typeof o === "number") o = arguments[2];
    var ctx = ctxOf(target), b = box(ctx, o), sp = Math.max(2, opt(o, "spacing", 3));
    ctx.save();
    ctx.globalAlpha = opt(o, "alpha", 0.18);
    ctx.fillStyle = opt(o, "color", "#000000");
    for (var y = b.y; y < b.y + b.h; y += sp) {
      ctx.fillRect(b.x, y, b.w, Math.max(1, sp / 3));
    }
    ctx.restore();
    return ctx;
  }

  // On a 2D context or canvas (or with a t) a drawer; on any other element or selector a
  // static overlay inside each match (vignetteLayer).
  function vignette(target, o) {
    var hosts = typeof o === "number" ? null : layers(target);
    if (hosts) return vignetteLayer(hosts, o);
    if (typeof o === "number") o = arguments[2];
    var ctx = ctxOf(target), b = box(ctx, o), cx = b.x + b.w / 2, cy = b.y + b.h / 2;
    var r = Math.sqrt(b.w * b.w + b.h * b.h) / 2;
    var g = ctx.createRadialGradient(cx, cy, r * opt(o, "inner", 0.45), cx, cy, r);
    stops(g, 0, CLEAR, 1, opt(o, "color", "#000000"));
    ctx.save();
    ctx.globalAlpha = amount01(o, 0.55);
    ctx.fillStyle = g;
    ctx.fillRect(b.x, b.y, b.w, b.h);
    ctx.restore();
    return ctx;
  }

  function graticule(target, o) {
    if (typeof o === "number") o = arguments[2];
    var ctx = ctxOf(target), b = box(ctx, o), dv = opt(o, "divisions", 10);
    var cols = Array.isArray(dv) ? dv[0] : dv;
    var rows = Array.isArray(dv) ? dv[1] : Math.max(2, Math.round((cols * b.h) / b.w / 2) * 2);
    var color = opt(o, "color", "rgba(120,255,190,0.22)"), cw = b.w / cols, rh = b.h / rows;
    var tick = b.u * 0.8;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (var i = 0; i <= cols; i++) {
      var x = Math.round(b.x + i * cw) + 0.5;
      ctx.moveTo(x, b.y);
      ctx.lineTo(x, b.y + b.h);
    }
    for (var j = 0; j <= rows; j++) {
      var y = Math.round(b.y + j * rh) + 0.5;
      ctx.moveTo(b.x, y);
      ctx.lineTo(b.x + b.w, y);
    }
    var mx = Math.round(b.x + b.w / 2) + 0.5, my = Math.round(b.y + b.h / 2) + 0.5;
    for (var a = 0; a <= cols * 5; a++) {
      var tx = b.x + (a * cw) / 5;
      ctx.moveTo(tx, my - tick / 2);
      ctx.lineTo(tx, my + tick / 2);
    }
    for (var c = 0; c <= rows * 5; c++) {
      var ty = b.y + (c * rh) / 5;
      ctx.moveTo(mx - tick / 2, ty);
      ctx.lineTo(mx + tick / 2, ty);
    }
    ctx.stroke();
    ctx.restore();
    return ctx;
  }

  // ---- motion

  function span(tl) {
    var d = tl && typeof tl.duration === "function" ? tl.duration() : 0, A = track();
    return Math.max(d, A ? A.duration : 0, rootDuration());
  }

  function grid(kind, every, from, to, tl) {
    var A = track(), times = [];
    kind = oneOf(kind, "bar beat", "on", "beat");
    if (A && kind === "bar" && A.downbeats && A.downbeats.length) {
      times = A.downbeats;
    } else if (A && A.beats && A.beats.length) {
      times = kind === "bar" ? A.beats.filter(function (_, i) { return i % 4 === 0; }) : A.beats;
    } else {
      var p = (kind === "bar" ? 240 : 60) / (A && A.bpm > 0 ? A.bpm : SYN_BPM);
      var end = isFinite(to) ? to : span(tl);
      for (var s = 0; s < end; s += p) times.push(+s.toFixed(4));
    }
    var out = [];
    for (var i = 0; i < times.length; i++) {
      if (i % every === 0 && times[i] >= from && times[i] < to) out.push(times[i]);
    }
    return out;
  }

  // Runs fn(time, index) now, once per beat, so whatever it adds sits on the timeline and is
  // seekable; a tween or timeline it returns is placed at that beat. Returns the times.
  function onGrid(kind, tl, fn, o) {
    var times = grid(
      kind, Math.max(1, opt(o, "every", 1) | 0), opt(o, "from", 0), opt(o, "to", Infinity), tl
    );
    for (var i = 0; i < times.length; i++) {
      var r = fn(times[i], i);
      // tl.to returns tl itself, which GSAP would append at the end instead of on the beat.
      if (r && r === tl) throw new Error("JBFX.onBeats/onBars: return gsap.to(...), not tl.to(...)");
      if (r && typeof r.totalDuration === "function" && tl && tl.add) tl.add(r, times[i]);
    }
    return times;
  }

  function onBeats(tl, fn, o) {
    return onGrid("beat", tl, fn, o);
  }

  function onBars(tl, fn, o) {
    return onGrid("bar", tl, fn, o);
  }

  function pulse(target, tl, o) {
    var e = el(target), kind = opt(o, "on", "beat"), amt = opt(o, "scale", 1.04);
    var times = grid(kind, Math.max(1, opt(o, "every", 1) | 0), opt(o, "from", 0),
      opt(o, "to", Infinity), tl);
    for (var i = 0; i < times.length; i++) {
      var gap = i + 1 < times.length ? times[i + 1] - times[i] : 0.5;
      tl.fromTo(e, { scale: amt }, {
        scale: 1, duration: Math.min(opt(o, "decay", 0.35), gap * 0.9), ease: "power2.out",
        immediateRender: false,
      }, times[i]);
    }
    return times;
  }

  // The timed element (a shot, a clip) a target sits in, or null: its window is the natural
  // span for a move on it.
  function window_(e) {
    for (var p = e; p && p.getAttribute; p = p.parentNode) {
      if (p.hasAttribute && p.hasAttribute("data-composition-id")) return null;
      var st = p.getAttribute("data-start"), du = p.getAttribute("data-duration");
      if (st !== null && du !== null && st !== "" && du !== "" && isFinite(+st) && isFinite(+du)) {
        return [+st, +du];
      }
    }
    return null;
  }

  function kenBurns(target, tl, o) {
    var e = el(target), fr = opt(o, "from", {}), to = opt(o, "to", {});
    // Inside a shot, a drift lasts the shot, not the rest of the video.
    var win = opt(o, "duration", null) === null ? window_(e) : null;
    var start = opt(o, "start", win ? win[0] : 0);
    if (win) o = Object.assign({}, o, { duration: Math.max(1, win[0] + win[1] - start) });
    // `zoom` is the shorthand pages reach for: the end scale (1.09), or how much it grows (0.09).
    var zoom = opt(o, "zoom", null);
    if (zoom !== null && opt(to, "scale", null) === null) {
      to = Object.assign({}, to, { scale: zoom >= 1 ? zoom : opt(fr, "scale", 1.04) + zoom });
    }
    var dur = opt(o, "duration", Math.max(1, span(tl) - start));
    return tl.fromTo(e,
      { scale: opt(fr, "scale", 1.04), xPercent: opt(fr, "x", 0), yPercent: opt(fr, "y", 0),
        transformOrigin: "50% 50%" },
      { scale: opt(to, "scale", 1.14), xPercent: opt(to, "x", -2), yPercent: opt(to, "y", -1),
        duration: dur, ease: opt(o, "ease", "sine.inOut") },
      start);
  }

  // Composes with the timeline's own onUpdate rather than replacing it, and draws once now so
  // the page's first frame is never blank.
  function drawLoop(tl, fn) {
    var list = tl.__jbfxLoops;
    if (!list) {
      list = tl.__jbfxLoops = [];
      var prev = tl.eventCallback("onUpdate"), params = (tl.vars && tl.vars.onUpdateParams) || [];
      // A drawer that throws must not blank the ones after it, but its error is rethrown once
      // all have drawn: only an uncaught throw is a page_error to check_video.
      // Grain sits on its own layer, which a drawer's clear never reaches: one that grains only
      // part of the timeline would leave a frame's grain on whichever frame is seeked next.
      tl.eventCallback("onUpdate", function () {
        grainLayers.forEach(function (g) {
          g.getContext("2d").clearRect(0, 0, g.width, g.height);
        });
        if (prev) prev.apply(tl, params);
        var t = tl.time(), err = null;
        for (var i = 0; i < list.length; i++) {
          try {
            list[i](t);
          } catch (x) {
            if (root.console) root.console.error("[JBFX] a drawLoop drawer threw at t=" + t, x);
            err = err || x;
          }
        }
        if (err) throw err;
      });
    }
    list.push(fn);
    fn(tl.time());
    return fn;
  }

  // ---- text

  // The largest whole font size (between min and max px) at which the text fits its box.
  function fitText(target, o) {
    var e = el(target), lo = opt(o, "min", 12), hi = opt(o, "max", 160);
    var fits = function (s) {
      e.style.fontSize = s + "px";
      return e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1;
    };
    if (fits(hi)) return hi;
    while (hi - lo > 1) {
      var mid = (lo + hi) >> 1;
      if (fits(mid)) lo = mid;
      else hi = mid;
    }
    e.style.fontSize = lo + "px";
    return lo;
  }

  // The untyped rest stays in place but hidden, so lines wrap where they will end up.
  function typewriter(target, tl, o) {
    var e = el(target), text = e.textContent, start = opt(o, "start", 0), cps = opt(o, "cps", 22);
    var doc = root.document, typed = doc.createElement("span"), rest = doc.createElement("span");
    rest.style.visibility = "hidden";
    e.textContent = "";
    e.appendChild(typed);
    var caret = null;
    if (opt(o, "cursor", true)) {
      caret = doc.createElement("span");
      caret.textContent = "\u258d";
      caret.style.color = opt(o, "cursorColor", "inherit");
      e.appendChild(caret);
    }
    e.appendChild(rest);
    drawLoop(tl, function (t) {
      var n = clamp(Math.floor((t - start) * cps), 0, text.length);
      typed.textContent = text.slice(0, n);
      rest.textContent = text.slice(n);
      if (caret) {
        var done = (t - start) * cps > text.length + cps * 1.5;
        caret.style.opacity = done || t < start ? "0" : (t * 2) % 1 < 0.6 ? "1" : "0";
      }
    });
    return text.length / cps;
  }

  // ---- utilities pages kept re-deriving

  function lerp(a, b, u) {
    return a + (b - a) * u;
  }

  function wrap(x) {
    return x - Math.floor(x);
  }

  var EASES = {
    linear: function (x) { return x; },
    in: function (x) { return x * x * x; },
    out: function (x) { return 1 - Math.pow(1 - x, 3); },
    inOut: function (x) { return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; },
    sine: function (x) { return (1 - Math.cos(Math.PI * x)) / 2; },
    smooth: function (x) { return x * x * (3 - 2 * x); },
    expoOut: function (x) { return x >= 1 ? 1 : 1 - Math.pow(2, -10 * x); },
    backOut: function (x) { var c = 1.70158, y = x - 1; return 1 + (c + 1) * y * y * y + c * y * y; },
  };

  // ease(x, name) clamps x to [0, 1]; each curve is also JBFX.ease.<name>.
  function ease(x, name) {
    return (name === undefined ? EASES.inOut : named(EASES, "ease", name, "inOut"))(clamp(x, 0, 1));
  }
  for (var en in EASES) ease[en] = EASES[en];

  // Fractal noise in about [-1, 1]: octaves of noise2, each offset so they never line up.
  function fbm(x, y, seed, octaves) {
    var s = 0, a = 0.5, f = 1, norm = 0, n = octaves || 4;
    for (var k = 0; k < n; k++) {
      s += a * noise2(x * f + k * 17.31, (y || 0) * f + k * 31.7, (seed || 0) + k);
      norm += a;
      a *= 0.5;
      f *= 2.03;
    }
    return s / norm;
  }

  function rgbOf(c) {
    if (Array.isArray(c)) return [c[0], c[1], c[2], c[3] === undefined ? 1 : c[3]];
    var s = String(c).trim(), m;
    if (s[0] === "#") {
      var h = s.slice(1);
      if (h.length < 6) h = h.replace(/./g, "$&$&");
      var v = parseInt(h.slice(0, 6), 16);
      var al = h.length >= 8 ? parseInt(h.slice(6, 8), 16) / 255 : 1;
      return [(v >> 16) & 255, (v >> 8) & 255, v & 255, al];
    }
    if ((m = s.match(/rgba?\(([^)]+)\)/))) {
      var p = m[1].split(/[\s,/]+/).filter(Boolean).map(parseFloat);
      return [p[0], p[1], p[2], p[3] === undefined ? 1 : p[3]];
    }
    // A name ("red") or hsl() mixed as white: only the three forms here are read.
    warn("colour " + JSON.stringify(c) + " is not #hex, rgb() or [r, g, b]; used white");
    return [255, 255, 255, 1];
  }

  function rgba(c, alpha) {
    var r = rgbOf(c), a = (alpha === undefined ? 1 : alpha) * r[3];
    return "rgba(" + Math.round(r[0]) + "," + Math.round(r[1]) + "," + Math.round(r[2]) + "," +
      +clamp(a, 0, 1).toFixed(4) + ")";
  }

  // Two colours (#hex, rgb() or [r, g, b]) mixed u of the way, as an rgba() string.
  function mix(a, b, u) {
    var p = rgbOf(a), q = rgbOf(b);
    return rgba([lerp(p[0], q[0], u), lerp(p[1], q[1], u), lerp(p[2], q[2], u), lerp(p[3], q[3], u)]);
  }

  // Along a palette of colours, u in [0, 1].
  function palette(cols, u) {
    var x = clamp(u, 0, 1) * (cols.length - 1), i = Math.min(cols.length - 2, Math.floor(x));
    return cols.length < 2 ? rgba(cols[0]) : mix(cols[i], cols[i + 1], x - i);
  }

  // ---- backgrounds and looks

  var KINDS = {
    embers: { n: 70, v: -0.09, size: [0.15, 0.5], cols: ["#ffb347", "#ff6a3d", "#ffd27a"], add: 1 },
    snow: { n: 160, v: 0.06, size: [0.15, 0.6], cols: ["#ffffff"] },
    stars: { n: 220, v: 0, size: [0.06, 0.26], cols: ["#ffffff", "#cfe3ff", "#ffe9c4"], add: 1 },
    bokeh: { n: 26, v: -0.012, size: [2.2, 7], cols: ["#ff9ec7", "#8ad8ff", "#ffd27a", "#b48cff"],
      add: 1 },
    dust: { n: 120, v: -0.008, size: [0.05, 0.2], cols: ["#fff4dc"] },
  };

  // Every particle's place is a function of its index, the seed and t: it wraps around the
  // box rather than being moved along frame by frame.
  function particles(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), kind = named(KINDS, "kind", opt(o, "kind", "dust"), "dust");
    var n = opt(o, "count", kind.n), seed = opt(o, "seed", 1), drift = opt(o, "drift", 1);
    var cols = colorsOpt(o, "colors", kind.cols), react = opt(o, "react", 0), U = b.u;
    var K = opt(o, "kind", "dust");
    var kick = 1 + react * (0.5 * Math.exp(-5 * beatPhase(t)) + level(t) - 0.4);
    ctx.save();
    if (kind.add) ctx.globalCompositeOperation = "lighter";
    for (var i = 0; i < n; i++) {
      var u0 = hash(i, 1, seed), v0 = hash(i, 2, seed), z = hash(i, 3, seed);
      var ph = hash(i, 4, seed) * TAU;
      var sway = noise1(t * 0.25 * drift + i * 1.37, seed), r = U * lerp(kind.size[0], kind.size[1], z);
      var wind = K === "snow" ? 0.01 : K === "stars" ? -0.003 : 0;
      var x = wrap(u0 + 0.02 * sway + wind * drift * t);
      var y = wrap(v0 + kind.v * (0.4 + 0.6 * z) * drift * t);
      var a = 0.35 + 0.55 * z;
      if (K === "dust") {
        x = wrap(u0 + 0.04 * noise1(t * 0.12 * drift + i * 3.1, seed + 1));
        y = wrap(v0 + 0.04 * noise1(t * 0.12 * drift + i * 7.3, seed + 2) + kind.v * drift * t);
        a *= 0.3 + 0.7 * Math.max(0, noise1(t * 0.4 + i, seed + 3));
      } else if (K === "stars") {
        a = 0.25 + 0.75 * (0.5 + 0.5 * Math.sin(t * (0.8 + 2.5 * hash(i, 5, seed)) + ph)) * z;
      } else if (K === "embers") {
        a *= (0.6 + 0.4 * noise1(t * 3 + i, seed)) * clamp(y * 1.4, 0, 1);
      } else if (K === "bokeh") {
        a = 0.07 + 0.16 * z;
      }
      var px = b.x - r * 2 + x * (b.w + r * 4), py = b.y - r * 2 + y * (b.h + r * 4);
      var c = cols[i % cols.length];
      r *= K === "bokeh" ? 1 : kick;
      a = clamp(a * (K === "bokeh" ? kick : 1), 0, 1);
      if (K === "embers" || K === "bokeh") {
        var gr = ctx.createRadialGradient(px, py, 0, px, py, K === "embers" ? r * 4 : r);
        if (K === "embers") stops(gr, 0, rgba("#ffffff", a), 0.18, rgba(c, a), 1, rgba(c, 0));
        else stops(gr, 0, rgba(c, a * 0.75), 0.8, rgba(c, a), 1, rgba(c, 0));
        ctx.fillStyle = gr;
        ctx.beginPath();
        ctx.arc(px, py, K === "embers" ? r * 4 : r, 0, TAU);
      } else {
        ctx.fillStyle = rgba(c, a);
        ctx.beginPath();
        ctx.arc(px, py, r, 0, TAU);
        if (K === "stars" && z > 0.93) {
          ctx.fill();
          ctx.fillStyle = rgba(c, a * 0.5);
          ctx.fillRect(px - r * 6, py - r * 0.25, r * 12, r * 0.5);
          ctx.fillRect(px - r * 0.25, py - r * 6, r * 0.5, r * 12);
          continue;
        }
      }
      ctx.fill();
    }
    ctx.restore();
    return ctx;
  }

  // An 80s perspective floor: rows scroll toward the viewer with t, columns meet at the
  // horizon, a striped sun sits on it, and the lines flare on the beat.
  function synthGrid(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), U = b.u, hor = b.y + b.h * opt(o, "horizon", 0.58);
    var color = opt(o, "color", "#ff3df0"), sky = colorsOpt(o, "sky", ["#0b0221", "#2a0845", "#ff5e9c"]);
    var sun = colorsOpt(o, "sun", ["#ffe66d", "#ff3d9a"]), floor = opt(o, "floor", "#0d0018");
    var p = opt(o, "pulse", true) ? Math.exp(-5 * beatPhase(t)) : 0, cx = b.x + b.w / 2;
    var speed = opt(o, "speed", 1.2), rows = opt(o, "rows", 16), cols = opt(o, "lines", 26);
    ctx.save();
    if (sky) {
      var sg = ctx.createLinearGradient(0, b.y, 0, hor);
      for (var si = 0; si < sky.length; si++) {
        sg.addColorStop(si / Math.max(1, sky.length - 1), sky[si]);
      }
      ctx.fillStyle = sg;
      ctx.fillRect(b.x, b.y, b.w, hor - b.y);
    }
    if (sun) {
      var R = b.h * opt(o, "sunSize", 0.24), cy = hor - R * 0.45;
      ctx.save();
      ctx.beginPath();
      ctx.rect(b.x, b.y, b.w, cy + R * 0.05 - b.y);
      // Gaps widen toward the bottom and drift down slowly, the classic cut sun.
      for (var k = 0; k < 7; k++) {
        var f = (k + wrap(t * 0.25)) / 7, gy = cy + R * 0.05 + f * R, gh = R * (0.02 + 0.09 * f);
        ctx.rect(b.x, gy + gh, b.w, R / 7 - gh);
      }
      ctx.clip();
      var sgr = ctx.createLinearGradient(0, cy - R, 0, cy + R);
      stops(sgr, 0, sun[0], 1, sun[1] || sun[0]);
      set(ctx, { fillStyle: sgr, shadowColor: sun[1] || sun[0], shadowBlur: U * 6 });
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, TAU);
      ctx.fill();
      ctx.restore();
    }
    var fg = ctx.createLinearGradient(0, hor, 0, b.y + b.h);
    stops(fg, 0, mix(floor, color, 0.18), 0.25, floor, 1, floor);
    ctx.fillStyle = fg;
    ctx.fillRect(b.x, hor, b.w, b.y + b.h - hor);
    var lg = ctx.createLinearGradient(0, hor, 0, hor + (b.y + b.h - hor) * 0.4);
    stops(lg, 0, rgba(color, 0), 1, rgba(color, 0.65 + 0.35 * p));
    set(ctx, { strokeStyle: lg, lineWidth: U * (0.16 + 0.14 * p), shadowColor: color,
      shadowBlur: U * (1 + 1.5 * p) * opt(o, "glow", 1) });
    ctx.beginPath();
    var depth = b.y + b.h - hor, fr = wrap(t * speed);
    for (var r = 0; r < rows; r++) {
      var y = hor + depth / (r + 1 - fr + 0.0001);
      if (y > b.y + b.h + 1) continue;
      ctx.moveTo(b.x, y);
      ctx.lineTo(b.x + b.w, y);
    }
    var sp = (b.w * 1.6) / cols;
    for (var c = -cols; c <= cols; c++) {
      ctx.moveTo(cx, hor);
      ctx.lineTo(cx + c * sp * 2, b.y + b.h + depth);
    }
    ctx.stroke();
    set(ctx, { strokeStyle: rgba(color, 0.9), lineWidth: U * 0.25, shadowBlur: U * 3 });
    ctx.beginPath();
    ctx.moveTo(b.x, hor);
    ctx.lineTo(b.x + b.w, hor);
    ctx.stroke();
    ctx.restore();
    return ctx;
  }

  // Light rays from a point (fractions of the box, above the top by default), each a soft
  // wedge whose angle and brightness wander with seeded noise.
  function beams(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), n = opt(o, "count", 6), seed = opt(o, "seed", 3);
    var color = opt(o, "color", "#fff2c4"), spread = opt(o, "spread", 1.1), sp = opt(o, "speed", 1);
    var ox = b.x + b.w * opt(o, "x", 0.5), oy = b.y + b.h * opt(o, "y", -0.08);
    var dir = opt(o, "angle", Math.PI / 2), L = Math.sqrt(b.w * b.w + b.h * b.h) * 1.2;
    var lv = opt(o, "react", 0) * level(t), A = opt(o, "alpha", 0.3);
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    for (var i = 0; i < n; i++) {
      var a = dir + (n > 1 ? (i / (n - 1) - 0.5) * spread : 0);
      a += 0.07 * noise1(t * 0.12 * sp + i * 3.1, seed);
      var w = 0.03 + 0.06 * hash(i, 9, seed);
      var al = A * (0.72 + 0.28 * noise1(t * 0.35 * sp + i * 1.7, seed + 1));
      al = clamp(al * (1 + lv), 0, 1);
      // Nested wedges, each narrower and adding a little light, give the ray a soft edge.
      for (var pass = 0; pass < 4; pass++) {
        var ww = w * (1 - pass * 0.24), aa = al * 0.3;
        var ex = ox + Math.cos(a) * L, ey = oy + Math.sin(a) * L;
        var g = ctx.createLinearGradient(ox, oy, ex, ey);
        stops(g, 0, rgba(color, aa), 0.45, rgba(color, aa * 0.3), 1, rgba(color, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.moveTo(ox, oy);
        ctx.lineTo(ox + Math.cos(a - ww) * L, oy + Math.sin(a - ww) * L);
        ctx.lineTo(ox + Math.cos(a + ww) * L, oy + Math.sin(a + ww) * L);
        ctx.closePath();
        ctx.fill();
      }
    }
    var halo = ctx.createRadialGradient(ox, oy, 0, ox, oy, b.u * 30);
    stops(halo, 0, rgba(color, A), 1, rgba(color, 0));
    ctx.fillStyle = halo;
    ctx.fillRect(ox - b.u * 30, oy - b.u * 30, b.u * 60, b.u * 60);
    ctx.restore();
    return ctx;
  }

  // A slow domain-warped fbm field through a palette, worked out on a small grid and scaled
  // up smoothly: cheap enough every frame, and a full-frame field would cost seconds.
  function noiseWash(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o);
    var cols = colorsOpt(o, "colors", ["#0b1d3a", "#3a1c71", "#d76d77", "#ffaf7b"]);
    var sc = opt(o, "scale", 2.2), sp = opt(o, "speed", 0.06), seed = opt(o, "seed", 7);
    var gw = opt(o, "res", 96), gh = Math.max(2, Math.round((gw * b.h) / b.w));
    var off = ctx.canvas.__jbfxWash;
    if (!off || off.width !== gw || off.height !== gh) {
      off = root.document.createElement("canvas");
      off.width = gw;
      off.height = gh;
      ctx.canvas.__jbfxWash = off;
    }
    var oc = off.getContext("2d"), img = oc.createImageData(gw, gh), rgbs = cols.map(rgbOf);
    for (var j = 0; j < gh; j++) {
      for (var i = 0; i < gw; i++) {
        var x = (i / gw) * sc * (b.w / b.h), y = (j / gh) * sc;
        var q = fbm(x + t * sp, y - t * sp * 0.6, seed, 3);
        var v = clamp(0.5 + 0.75 * fbm(x + 1.8 * q, y + 1.3 * q + t * sp * 0.4, seed + 5, 4), 0, 1);
        var fx = v * (rgbs.length - 1), k = Math.min(rgbs.length - 2, Math.floor(fx)), u = fx - k;
        var c0 = rgbs[Math.max(0, k)], c1 = rgbs[Math.min(rgbs.length - 1, k + 1)];
        var d = (j * gw + i) * 4;
        img.data[d] = lerp(c0[0], c1[0], u);
        img.data[d + 1] = lerp(c0[1], c1[1], u);
        img.data[d + 2] = lerp(c0[2], c1[2], u);
        img.data[d + 3] = 255;
      }
    }
    oc.putImageData(img, 0, 0);
    ctx.save();
    set(ctx, { imageSmoothingEnabled: true, imageSmoothingQuality: "high",
      globalAlpha: opt(o, "alpha", 1) });
    ctx.drawImage(off, b.x, b.y, b.w, b.h);
    ctx.restore();
    return ctx;
  }

  // The scale a w x h layer needs, turned by angle, to still cover a w x h frame: at least
  // zoom, never less than the rotated rectangle's own cover.
  function coverScale(w, h, angle, zoom) {
    var c = Math.abs(Math.cos(angle || 0)), s = Math.abs(Math.sin(angle || 0));
    return Math.max(zoom === undefined ? 1 : zoom, c + (h / w) * s, (w / h) * s + c);
  }

  function place(e, rot, sc) {
    if (root.gsap) root.gsap.set(e, { rotation: rot, scale: sc, transformOrigin: "50% 50%" });
    else e.style.transform = "rotate(" + rot + "deg) scale(" + sc + ")";
  }

  // Turns a full-frame layer, scaled every frame by coverScale so its edges never show.
  function spin(target, tl, o) {
    var e = el(target), turns = opt(o, "turns", 1), start = opt(o, "start", 0), fs = frameSize();
    var dur = opt(o, "duration", Math.max(1, span(tl) - start)), zoom = opt(o, "zoom", 1);
    var name = opt(o, "ease", "linear");
    return drawLoop(tl, function (t) {
      var a = turns * TAU * ease((t - start) / dur, name);
      var z = typeof zoom === "function" ? zoom(t) : zoom;
      place(e, +((a * 180) / Math.PI).toFixed(3), +coverScale(fs[0], fs[1], a, z).toFixed(4));
    });
  }

  // Set from t through filt, not tweened, so it adds to a grade or a beat hit on the element.
  function hueCycle(target, tl, o) {
    var e = el(target), start = opt(o, "start", 0);
    var dur = Math.max(0.001, opt(o, "duration", Math.max(1, span(tl) - start)));
    var deg = (360 * dur) / opt(o, "period", 10), sat = " saturate(" + opt(o, "saturate", 1) + ")";
    return drawLoop(tl, function (t) {
      var d = deg * clamp((t - start) / dur, 0, 1);
      filt(e, "hue", "hue-rotate(" + d.toFixed(2) + "deg)" + sat);
    });
  }

  // ---- scenes and cuts

  // n scene start times from `from` to `to`, each snapped to the nearest bar (or beat) of the
  // track when there is one, so cuts land on the music; an even spread without a track.
  function cutTimes(n, o) {
    var from = opt(o, "from", 0), to = opt(o, "to", span(null) || n * 4), step = (to - from) / n;
    var out = [], g = track() ? grid(opt(o, "on", "bar"), 1, from, to, null) : [];
    for (var i = 0; i < n; i++) {
      var ideal = +(from + i * step).toFixed(3), best = ideal, prev = i ? out[i - 1] : -Infinity;
      if (i) {
        var bd = step / 2;
        for (var k = 0; k < g.length; k++) {
          if (g[k] > prev + step * 0.25 && Math.abs(g[k] - ideal) <= bd) {
            bd = Math.abs(g[k] - ideal);
            best = g[k];
          }
        }
      }
      out.push(best);
    }
    return out;
  }

  function rootEl() {
    var d = root.document;
    return (d.querySelector && d.querySelector("[data-composition-id]")) || d.body;
  }

  // A full-frame layer of one colour above everything, for fades and flashes.
  function overlay(color, z) {
    var d = root.document, ov = d.createElement("div"), host = rootEl();
    ov.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;" +
      "opacity:0;z-index:" + z + ";background:" + color;
    if (host) host.appendChild(ov);
    return ov;
  }

  // Each item an element, a selector or {el, start, dur}; missing times come from cutTimes.
  // `items` may instead be one container (a selector or element) whose children are the shots,
  // as a data-shots list builds them; `cuts` then times them, by index.
  function shots(items, o, tl) {
    if (!Array.isArray(items)) {
      var box = el(items);
      // A selector that misses would otherwise render a silent black video.
      if (!box || !box.children || !box.children.length) {
        throw new Error("slides: no shots in " + items);
      }
      // A look's overlay on the shots' box is not a shot.
      items = Array.prototype.slice.call(box.children).filter(function (c) {
        return !c.__jbfxOverlay;
      });
    }
    var cuts = opt(o, "cuts", []);
    var list = items.map(function (it, i) {
      var given = it && typeof it === "object" && "el" in it, c = cuts[i] || {};
      if (typeof c === "number") c = { start: c };
      var s = given ? { el: el(it.el), start: it.start, dur: it.dur, cut: it.transition,
        params: it.params } : { el: el(it) };
      if (s.start === undefined) s.start = c.start;
      if (s.dur === undefined) s.dur = c.dur;
      if (s.cut === undefined) s.cut = c.transition;
      if (s.params === undefined) s.params = c.params;
      return s;
    });
    var end = opt(o, "to", span(tl)), times = null;
    for (var i = 0; i < list.length; i++) {
      if (list[i].start === undefined) {
        var co = { on: opt(o, "on", "bar"), from: opt(o, "from", 0), to: end };
        times = times || cutTimes(list.length, co);
        list[i].start = times[i];
      }
    }
    for (var j = 0; j < list.length; j++) {
      var next = j + 1 < list.length ? list[j + 1].start : end;
      if (list[j].dur === undefined) list[j].dur = next - list[j].start;
    }
    return list;
  }

  var FROM0 = { autoAlpha: 0 }, TO1 = { autoAlpha: 1 };

  // Whether shot e paints over shot b: the higher z-index, else the later in the document.
  // Without a real DOM (or for siblings stacked alike) the later shot is taken to be on top.
  function onTop(e, b) {
    var gs = root.getComputedStyle, z = function (x) {
      var v = gs ? parseInt(gs(x).zIndex, 10) : NaN;
      return isNaN(v) ? 0 : v;
    };
    if (gs && e.parentNode && e.parentNode === b.parentNode && z(e) !== z(b)) return z(e) > z(b);
    if (e.compareDocumentPosition) return !(e.compareDocumentPosition(b) & 4);
    return true;
  }

  function tw(tl, e, a, b, dur, at, ez, ir) {
    var to = {};
    for (var k in b) to[k] = b[k];
    to.duration = dur;
    to.ease = ez || "none";
    if (ir === false) to.immediateRender = false;
    tl.fromTo(e, a, to, at);
  }

  // An unknown name ("fade", "Crossfade", "slide") was a silent hard cut. Case is ignored,
  // fade-like names and unknown ones (warned) are a crossfade, as an unknown gl: cut is, and
  // "cut" is the hard cut.
  var CUTS = { crossfade: 1, morph: 1, push: 1, whip: 1, wipe: 1, zoom: 1, dip: 1, flash: 1,
    glitch: 1, dissolve: 1, iris: 1, cut: 1 };
  var CUT_ALIAS = { fade: "crossfade", xfade: "crossfade", "cross-fade": "crossfade",
    crossdissolve: "crossfade", "cross-dissolve": "crossfade", mix: "crossfade" };

  function cutKind(k) {
    var s = String(k).trim(), n = s.toLowerCase();
    if (/^gl:/.test(n)) return s;
    n = CUT_ALIAS[n] || n;
    if (CUTS[n]) return n;
    warn("slides: unknown transition \"" + k + "\", playing a crossfade" + near(n, Object.keys(CUTS)));
    return "crossfade";
  }

  // A slideshow: every shot drifts (push-in and pull-back by turns), and each cut is a
  // transition that starts on the cut. Ken Burns moves the shot's picture (its first img,
  // video or canvas) and the transition moves the shot, so the two never fight over a
  // property; a bare picture gets a blurred zoom instead.
  function slides(tl, items, o) {
    var list = shots(items, o, tl), kinds = [].concat(opt(o, "transition", "crossfade"));
    var W = frameSize()[0], drift = opt(o, "drift", 0.08), seed = opt(o, "seed", 1), flash = null;
    var dip = null;
    var live = false, gl = false;
    for (var i = 0; i < list.length; i++) {
      var s = list[i], e = s.el, prev = i ? list[i - 1] : null;
      // A shot's own `transition` brings it in; otherwise a list of transitions takes turns.
      var kind = (s.kind = cutKind(s.cut || kinds[(i + kinds.length - 1) % kinds.length]));
      var want = opt(o, "duration", kind === "flash" ? 0.5 : 0.8);
      var d = Math.min(want, s.dur * 0.45, prev ? prev.dur * 0.45 : 9);
      var pic = (e.querySelector && e.querySelector("img,video,canvas")) || e;
      s.transition = d;
      s.fx = {};
      s.pic = pic;
      if (opt(o, "kenBurns", true)) {
        var r = rng(seed * 977 + i), px = (r() - 0.5) * 3, py = (r() - 0.5) * 2;
        var lo = { scale: 1.04, x: 0, y: 0 };
        var hi = { scale: 1.04 + drift, x: +px.toFixed(2), y: +py.toFixed(2) };
        var nxt = list[i + 1] ? Math.min(opt(o, "duration", 0.8), list[i + 1].dur * 0.45) : 0;
        kenBurns(pic, tl, { from: i % 2 ? hi : lo, to: i % 2 ? lo : hi, start: s.start,
          duration: s.dur + nxt, ease: "none" });
      }
      if (!prev) {
        // The first shot is turned on as every later one is at its cut: a page that hides its
        // shots in CSS for slides to bring in opened on 7.5 s of black (2026-12-17). From its
        // start, or from frame 0 at once, since a tween at 0 still renders its from-state there.
        if (s.start > 0) tw(tl, e, FROM0, TO1, 0.001, s.start);
        else tw(tl, e, TO1, TO1, 0.001, 0);
        continue;
      }
      var c = s.start, a = prev.el, quick = 0.001;
      // A shader cut ("gl:CrossWarp", jb-gl.js) draws both shots on a canvas above them, so
      // underneath it is a hard cut at its end; one that cannot run is a crossfade.
      if (/^gl:/i.test(kind)) {
        s.gl = root.JBFX._gl ? root.JBFX._gl.prepare(kind, s.params, e.parentNode, [a, e],
          list.map(function (x) { return x.el; })) : null;
        if (s.gl) {
          gl = true;
          tw(tl, e, FROM0, TO1, quick, c);
          tw(tl, a, TO1, FROM0, quick, c + d - quick, "none", false);
          continue;
        }
        kind = s.kind = "crossfade";
      }
      if (CUTFX[kind]) {
        live = true;
        s.fx[kind] = s.fx[kind] || CUTFX[kind]();
        prev.fx[kind] = prev.fx[kind] || CUTFX[kind]();
      }
      if (kind === "crossfade" || kind === "morph") {
        // The shot on top fades in over the one under it, which stays opaque until the new
        // one nearly covers it: fading both at once let the backdrop through mid-cut, a dip
        // toward black (2026-12-19). It still fades over the last 30%, not in one frame, so a
        // shot that leaves bars or cutouts uncovered does not pop off there.
        if (onTop(e, a)) {
          tw(tl, e, FROM0, TO1, d, c, "power1.inOut");
          tw(tl, a, TO1, FROM0, d * 0.3, c + d * 0.7, "power1.in", false);
        } else {
          tw(tl, e, FROM0, TO1, quick, c);
          tw(tl, a, TO1, FROM0, d, c, "power1.inOut", false);
        }
        continue;
      }
      tw(tl, e, FROM0, TO1, quick, c);
      if (kind === "cut") {
        tw(tl, a, TO1, FROM0, quick, c, "none", false);
        continue;
      }
      if (kind === "push" || kind === "whip") {
        var pe = kind === "whip" ? "expo.inOut" : "power3.inOut";
        tw(tl, e, { x: W }, { x: 0 }, d, c, pe);
        tw(tl, a, { x: 0 }, { x: -W }, d, c, pe, false);
      } else if (kind === "wipe") {
        tw(tl, e, { clipPath: "inset(0% 0% 0% 100%)" }, { clipPath: "inset(0% 0% 0% 0%)" }, d, c,
          "power2.inOut");
      } else if (kind === "zoom") {
        // Ken Burns holds a bare picture's scale, so it blurs instead: from t, in cutFx.
        var same = pic === e, z1 = same ? {} : { scale: 1 };
        var zin = same ? {} : { scale: 0.85 }, zout = same ? {} : { scale: 1.35 };
        if (same) {
          live = true;
          s.fx.zoom = prev.fx.zoom = true;
        }
        tw(tl, e, Object.assign({ autoAlpha: 0 }, zin), Object.assign({ autoAlpha: 1 }, z1), d, c,
          "power2.out");
        tw(tl, a, Object.assign({ autoAlpha: 1 }, z1), Object.assign({ autoAlpha: 0 }, zout), d, c,
          "power2.in", false);
        continue;
      } else if (kind === "dip") {
        // Through a colour (black unless `dipColor`): the old shot is gone and the new one
        // waiting while the screen is fully covered.
        dip = dip || overlay(opt(o, "dipColor", "#000000"), 7900);
        var half = d / 2;
        tw(tl, dip, { opacity: 0 }, { opacity: 1 }, half, c - half, "power1.in", false);
        tw(tl, dip, { opacity: 1 }, { opacity: 0 }, half, c, "power1.out", false);
        tw(tl, a, TO1, FROM0, quick, c, "none", false);
        continue;
      } else if (kind === "flash") {
        flash = flash || overlay(opt(o, "color", "#ffffff"), 8000);
        var rise = Math.min(0.08, d / 3);
        tw(tl, flash, { opacity: 0 }, { opacity: 0.92 }, rise, c - rise, "none", false);
        tw(tl, flash, { opacity: 0.92 }, { opacity: 0 }, d, c, "power2.out", false);
        tw(tl, a, TO1, FROM0, quick, c, "none", false);
        continue;
      }
      tw(tl, a, TO1, FROM0, quick, c + d, "none", false);
    }
    if (live) {
      drawLoop(tl, function (t) {
        for (var j = 0; j < list.length; j++) cutFx(list, j, t, seed);
      });
    }
    if (gl) root.JBFX._gl.runCuts(tl, list);
    return list;
  }

  // The cuts worked out per frame. Each shot has its own filters, set from where t sits in
  // the cut that brings it in and the one that takes it out, each 0 to 1 across its cut.
  var CUTFX = {
    glitch: rift,
    whip: smear,
    dissolve: burn,
    morph: warp,
    iris: function () { return null; },
  };

  function cutFx(list, j, t, seed) {
    var s = list[j], nx = list[j + 1], W = frameSize()[0], f = "", mask = "", melt = "";
    var roles = [[j ? s.kind : "", j ? (t - s.start) / s.transition : 9, 1],
      [nx ? nx.kind : "", nx ? (t - nx.start) / nx.transition : 9, 0]];
    for (var q = 0; q < 2; q++) {
      var kind = roles[q][0], u = roles[q][1], inn = roles[q][2], fx = s.fx[kind];
      var on = u >= 0 && u < 1;
      if (kind === "iris" && inn && on) {
        var r = lerp(-12, 100, ease(u, "inOut"));
        mask = "radial-gradient(circle at 50% 50%, #000 " + r.toFixed(2) + "%, transparent " +
          (r + 12).toFixed(2) + "%)";
      } else if (kind === "dissolve" && inn && on) {
        f = fx(u);
      } else if (kind === "morph" && on) {
        // Both shots melt as they cross, worst mid-cut, so one seems to turn into the other. On
        // the picture, whose Ken Burns scale (1.04) covers the 2% the warp pulls in at the edges.
        var mk = Math.sin(Math.PI * u);
        if (mk > 0.01) melt = fx(mk * W * 0.04);
      } else if (kind === "whip" && on) {
        var bl = Math.pow(Math.sin(Math.PI * u), 4);
        if (bl > 0.01) f = fx(bl * W * 0.03);
      } else if (kind === "zoom" && fx) {
        // In sharpens out of 18 px, out blurs into it; off either cut the shot is hidden.
        var zb = 18 * (inn ? 1 - ease(u, "out") : ease(u, "in"));
        if (zb > 0.01) f = "blur(" + zb.toFixed(2) + "px)";
      } else if (kind === "glitch") {
        // Builds over the last half of the outgoing shot, hits on the cut, then settles.
        var k = inn ? (on ? Math.pow(1 - u, 2) : 0)
          : u >= -0.5 && u < 0 ? Math.pow(2 * u + 1, 2) : 0;
        var fr = Math.floor((t * fps()) / 2), sd = 1 + Math.floor(hash(fr, j, seed) * 9999);
        if (k > 0.01) f = fx(k * W * 0.05 * (0.5 + hash(fr, j, seed + 1)), k * W * 0.008, sd);
      }
    }
    if ("iris" in s.fx) s.el.style.maskImage = s.el.style.webkitMaskImage = mask;
    var fx = s.fx;
    if (fx.glitch || fx.whip || fx.dissolve || fx.zoom) filt(s.el, "cut", f);
    if (fx.morph) filt(s.pic, "melt", melt);
  }

  // Fades a full-frame layer in over the last `duration` s (and out of `in` s at the start).
  // The track's own fade cannot be set from here: the renderer reads `<audio>` attributes from
  // the page's HTML before any script runs, so write data-fade-out on the <audio> itself.
  function fadeOut(tl, o) {
    var dur = opt(o, "duration", 1.2), color = opt(o, "color", "#000000"), ov = overlay(color, 9000);
    var end = rootDuration() || span(tl), fin = opt(o, "in", 0);
    if (fin > 0) {
      ov.style.opacity = "1";
      tw(tl, ov, { opacity: 1 }, { opacity: 0 }, fin, 0, "power1.out");
    }
    tw(tl, ov, { opacity: 0 }, { opacity: 1 }, dur, Math.max(0, end - dur), "power1.in", false);
    return ov;
  }

  // From a colour (black by default) at the start: the opening every music video hand-built.
  function fadeIn(tl, o) {
    var ov = overlay(opt(o, "color", "#000000"), 9000), dur = opt(o, "duration", 1.5);
    ov.style.opacity = "1";
    tw(tl, ov, { opacity: 1 }, { opacity: 0 }, dur, opt(o, "start", 0), "power1.out");
    return ov;
  }

  // ---- text on the timeline

  function inOut(tl, e, start, dur, inn, out, tin, tout) {
    var ti = Math.min(tin, dur * 0.4), to = Math.min(tout, dur * 0.4);
    tw(tl, e, inn[0], inn[1], ti, start, inn[2]);
    if (out) tw(tl, e, out[0], out[1], to, start + dur - to, out[2], false);
  }

  var CAPTION = {
    box: "background:rgba(0,0,0,0.55);padding:0.3em 0.75em;border-radius:0.35em;" +
      "text-shadow:0 2px 8px rgba(0,0,0,0.5)",
    shadow: "text-shadow:0 2px 4px rgba(0,0,0,0.9),0 0 24px rgba(0,0,0,0.8)",
  };

  // Captions bottom-centred with a readable backing, each fading up in and out. Lines are
  // {text, start, dur} (built here) or elements (or {el, start, dur}) the page made itself.
  // Captions sit above a letterbox's bottom bar, whichever is placed first: at 8% up, a 2.39:1
  // bar covered the lower half of every line (2026-12-17).
  var autoCaps = [], barPx = 0;

  function capBottom() {
    var h = frameSize()[1];
    return Math.max(0.08 * h, barPx > 0 ? barPx + 0.025 * h : 0).toFixed(1) + "px";
  }

  function captions(tl, lines, o) {
    var d = root.document, fs = frameSize(), host = rootEl();
    var style = oneOf(opt(o, "style", "box"), "box shadow none", "style", "box");
    var mine = opt(o, "bottom", null) === null;
    var made = lines.map(function (ln) {
      if (!ln || ln.text === undefined) return ln;
      var wrap0 = d.createElement("div"), span0 = d.createElement("span");
      if (mine) autoCaps.push(wrap0);
      wrap0.style.cssText = "position:absolute;left:0;right:0;bottom:" +
        (mine ? capBottom() : opt(o, "bottom", "8%")) +
        ";display:flex;justify-content:center;pointer-events:none;z-index:" + opt(o, "z", 60);
      span0.style.cssText = "max-width:78%;text-align:center;line-height:1.25;font-weight:600;color:" +
        opt(o, "color", "#ffffff") + ";font-size:" + opt(o, "size", Math.round(fs[1] * 0.044)) + "px;" +
        (CAPTION[style] || "") + ";" + opt(o, "css", "");
      span0.textContent = ln.text;
      wrap0.appendChild(span0);
      if (host) host.appendChild(wrap0);
      return { el: wrap0, start: ln.start, dur: ln.dur };
    });
    var list = shots(made, o, tl), gap = opt(o, "gap", 0.2);
    for (var i = 0; i < list.length; i++) {
      var L = list[i], dur = L.dur - (lines[i] && lines[i].dur !== undefined ? 0 : gap);
      // A line gives way to the next rather than stacking under it.
      if (list[i + 1]) dur = Math.min(dur, list[i + 1].start - L.start);
      inOut(tl, L.el, L.start, dur, [{ autoAlpha: 0, y: 24 }, { autoAlpha: 1, y: 0 }, "power3.out"],
        [{ autoAlpha: 1, y: 0 }, { autoAlpha: 0, y: -12 }, "power2.in"], 0.4, 0.3);
      // `kinetic` animates each line's words or letters in as it comes on (lyrics passes it).
      // Only on lines built here: a page's own line may hold markup that splitting flattens.
      if (opt(o, "kinetic", null) && lines[i] && lines[i].text !== undefined) {
        kinetic(L.el.children[0], tl, { style: o.kinetic, start: L.start, on: opt(o, "on", null),
          until: L.start + dur });
      }
    }
    return list;
  }

  var TITLE = {
    rise: [{ autoAlpha: 0, y: 50, filter: "blur(12px)" }, { autoAlpha: 1, y: 0, filter: "blur(0px)" },
      "power3.out", 1],
    fade: [{ autoAlpha: 0 }, { autoAlpha: 1 }, "power1.out", 1],
    zoom: [{ autoAlpha: 0, scale: 1.18 }, { autoAlpha: 1, scale: 1 }, "expo.out", 1.3],
    track: [{ autoAlpha: 0, letterSpacing: "0.6em" }, { autoAlpha: 1, letterSpacing: "0.04em" },
      "power3.out", 1.4],
  };

  // A title (its children in a stagger when it has several), held until dur ends if given.
  function titleCard(tl, target, o) {
    var e = el(target), st = named(TITLE, "style", opt(o, "style", "rise"), "rise"), start = opt(o, "start", 0);
    var kids = e.children && e.children.length > 1 ? Array.prototype.slice.call(e.children) : e;
    var to = Object.assign({ duration: st[3], ease: st[2], stagger: 0.15 }, st[1]);
    tl.fromTo(kids, st[0], to, start);
    var dur = opt(o, "dur", 0);
    if (dur > 0) {
      tw(tl, e, { autoAlpha: 1, y: 0 }, { autoAlpha: 0, y: -30 }, 0.6, start + dur - 0.6, "power2.in",
        false);
    }
    return e;
  }

  // A closing card: comes in `dur` seconds before the end and holds to the last frame.
  function endCard(tl, target, o) {
    var end = rootDuration() || span(tl), dur = opt(o, "dur", 4);
    return titleCard(tl, target, { style: opt(o, "style", "fade"), start: Math.max(0, end - dur) });
  }

  // The song's sung lines as captions, each on when it is sung and off when the next begins
  // (or `hold` s after its last word): the lyric check's timing, not times typed in.
  // Sections are the song's own tags ("Chorus 2"), so "chorus" matches any chorus.
  function sectionIn(name, want) {
    var n = String(name || "").toLowerCase();
    for (var i = 0; i < want.length; i++) {
      if (n.indexOf(String(want[i]).toLowerCase()) === 0) return true;
    }
    return false;
  }

  function lyrics(tl, o) {
    var A = track(), sung = (A && A.lyrics) || [], lead = opt(o, "lead", 0.15);
    var hold = opt(o, "hold", 1.5), want = opt(o, "sections", null);
    var lines = [];
    for (var i = 0; i < sung.length; i++) {
      var L = sung[i];
      if (want && !sectionIn(L.section, want)) continue;
      var at = Math.max(0, L.start - lead);
      lines.push({ text: L.text, start: at, dur: L.end - at + hold });
    }
    return lines.length ? captions(tl, lines, o) : [];
  }

  // A name strap wiped on from the left, and off to the right when dur ends.
  function lowerThird(tl, target, o) {
    var e = el(target), start = opt(o, "start", 0), dur = opt(o, "dur", 5);
    inOut(tl, e, start, dur, [{ clipPath: "inset(0% 100% 0% 0%)", x: -30 },
      { clipPath: "inset(0% 0% 0% 0%)", x: 0 }, "power3.out"],
    [{ clipPath: "inset(0% 0% 0% 0%)" }, { clipPath: "inset(0% 0% 0% 100%)" }, "power2.in"], 0.7, 0.5);
    return e;
  }

  function digits(v, dec, sep) {
    var s = Math.abs(v).toFixed(dec), p = s.split(".");
    p[0] = p[0].replace(/\B(?=(\d{3})+(?!\d))/g, sep);
    return (v < 0 ? "-" : "") + p.join(".");
  }

  // A number counting from `from` to `to`, its text worked out from t every frame.
  function countUp(tl, target, o) {
    var e = el(target), a = opt(o, "from", 0), b = opt(o, "to", 100), start = opt(o, "start", 0);
    var dur = Math.max(0.001, opt(o, "duration", 2)), dec = opt(o, "decimals", 0);
    var sep = opt(o, "separator", ",");
    var pre = opt(o, "prefix", ""), suf = opt(o, "suffix", ""), name = opt(o, "ease", "out");
    return drawLoop(tl, function (t) {
      e.textContent = pre + digits(lerp(a, b, ease((t - start) / dur, name)), dec, sep) + suf;
    });
  }

  // Letters settle left to right out of noise hashed from the frame, the same in any worker.
  // Never GSAP's ScrambleTextPlugin: its unseeded random changed the letters on every seek.
  function scramble(tl, target, o) {
    var e = el(target), text = opt(o, "text", e.textContent), start = opt(o, "start", 0);
    var dur = opt(o, "duration", 1.5), seed = opt(o, "seed", 1);
    var chars = opt(o, "chars", "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#%&*");
    var f = fps();
    return drawLoop(tl, function (t) {
      var p = (t - start) / dur, fr = Math.round(t * f), out = "";
      for (var i = 0; i < text.length; i++) {
        var at = i / Math.max(1, text.length);
        if (p < at * 0.5 || text[i] === " ") out += p < at * 0.5 ? "" : " ";
        else if (p >= 0.3 + 0.7 * at) out += text[i];
        else out += chars[Math.floor(hash(i, fr, seed) * chars.length)];
      }
      e.textContent = out;
    });
  }

  // ---- composing per-frame writes

  // Several helpers may filter or move one element every frame. Each keeps its own part and
  // the parts are joined, so a grade, a rack focus and a beat hit add up rather than the last
  // writer winning. A filter the element already had inline stays first. Every jb-fx filter
  // goes through here; a page's own GSAP tween of `filter` on the same element is overwritten
  // on the next frame, so a page animates a filter with these helpers or on a wrapper.
  function filt(e, key, v) {
    var f = e.__jbfxF, s = [];
    var had = e.style.filter && e.style.filter !== "none" ? e.style.filter : "";
    if (!f) f = e.__jbfxF = { base: had };
    f[key] = v;
    for (var k in f) if (f[k]) s.push(f[k]);
    e.style.filter = s.join(" ") || "none";
  }

  // Moves go to CSS translate, rotate and scale, which compose with GSAP's own transform. GSAP
  // folds those properties into its cache the first time it parses an element, so it is made
  // to parse it here, while they are still empty.
  function nudge(e, key, x, y, r, s) {
    var m = e.__jbfxM, X = 0, Y = 0, R = 0, S = 1;
    if (!m) {
      m = e.__jbfxM = {};
      if (root.gsap) root.gsap.getProperty(e, "x");
    }
    m[key] = [x, y, r, s];
    for (var k in m) {
      X += m[k][0];
      Y += m[k][1];
      R += m[k][2];
      S *= m[k][3];
    }
    e.style.translate = X.toFixed(2) + "px " + Y.toFixed(2) + "px";
    e.style.rotate = R.toFixed(3) + "deg";
    e.style.scale = S.toFixed(4);
  }

  var NS = "http://www.w3.org/2000/svg", DEFS = null, nf = 0;

  function sv(tag, attrs, parent) {
    var n = root.document.createElementNS(NS, tag);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  // An SVG filter for what CSS filters cannot do (curves, displacement, channel offsets), in a
  // hidden <svg> on the page. Each primitive is [tag, attrs, ...children]; those with a
  // `result` come back by that name so a caller can set them per frame.
  function svgFilter(prims) {
    if (!DEFS) {
      var s = sv("svg", { width: 0, height: 0, style: "position:absolute;width:0;height:0" });
      rootEl().appendChild(s);
      DEFS = sv("defs", {}, s);
    }
    var id = "jbfx-f" + nf++, out = { url: "url(#" + id + ")" };
    var f = sv("filter", { id: id, x: "-5%", y: "-5%", width: "110%", height: "110%",
      "color-interpolation-filters": "sRGB" }, DEFS);
    for (var i = 0; i < prims.length; i++) {
      var p = prims[i], n = sv(p[0], p[1], f);
      for (var j = 2; j < p.length; j++) sv(p[j][0], p[j][1], n);
      if (p[1].result) out[p[1].result] = n;
    }
    return out;
  }

  var RED = "1 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1 0";
  var CYAN = "0 0 0 0 0 0 1 0 0 0 0 0 1 0 0 0 0 0 1 0";

  // Horizontal slices pushed sideways (banded noise, quantised so most bands stay put) and the
  // red channel split from green and blue: a digital glitch, or with no slices an RGB split.
  function rift() {
    var f = svgFilter([
      ["feTurbulence", { type: "fractalNoise", baseFrequency: "0 0.008", numOctaves: 1, seed: 1,
        result: "n" }],
      ["feComponentTransfer", { in: "n", result: "w" }, ["feFuncR", { type: "linear", slope: 3,
        intercept: -1 }]],
      ["feComponentTransfer", { in: "w", result: "q" },
        ["feFuncR", { type: "discrete", tableValues: "0 .2 .5 .5 .5 .8 1" }],
        ["feFuncG", { type: "table", tableValues: ".5 .5" }],
        ["feFuncA", { type: "table", tableValues: "1 1" }]],
      ["feDisplacementMap", { in: "SourceGraphic", in2: "q", scale: 0, xChannelSelector: "R",
        yChannelSelector: "G", result: "d" }],
      ["feColorMatrix", { in: "d", values: RED, result: "r" }],
      ["feOffset", { in: "r", result: "ro" }],
      ["feColorMatrix", { in: "d", values: CYAN, result: "c" }],
      ["feOffset", { in: "c", result: "co" }],
      ["feBlend", { in: "ro", in2: "co", mode: "screen" }],
    ]);
    return function (slice, split, seed) {
      f.n.setAttribute("seed", seed);
      f.d.setAttribute("scale", slice.toFixed(1));
      f.ro.setAttribute("dx", split.toFixed(2));
      f.co.setAttribute("dx", (-split).toFixed(2));
      return f.url;
    };
  }

  // The picture pushed about by slow cloudy noise: a liquid warp, `px` at its strongest.
  function warp() {
    var f = svgFilter([
      ["feTurbulence", { type: "fractalNoise", baseFrequency: 0.006, numOctaves: 2, seed: 3,
        result: "n" }],
      ["feDisplacementMap", { in: "SourceGraphic", in2: "n", scale: 0, xChannelSelector: "R",
        yChannelSelector: "G", result: "d" }],
    ]);
    return function (px) {
      f.d.setAttribute("scale", px.toFixed(1));
      return f.url;
    };
  }

  // A sideways-only blur: the motion blur of a whip pan.
  function smear() {
    var f = svgFilter([["feGaussianBlur", { in: "SourceGraphic", stdDeviation: 0, result: "b" }]]);
    return function (px) {
      f.b.setAttribute("stdDeviation", px.toFixed(1) + " 0");
      return f.url;
    };
  }

  // Cloudy noise as a threshold sweeping down from white to black, so the picture burns in
  // through soft-edged blotches.
  function burn() {
    var f = svgFilter([
      ["feTurbulence", { type: "fractalNoise", baseFrequency: 0.0025, numOctaves: 3, seed: 7,
        result: "n" }],
      ["feColorMatrix", { in: "n", values: RED, result: "m" }],
      ["feComposite", { in: "SourceGraphic", in2: "m", operator: "in" }],
    ]);
    return function (u) {
      var K = 6, th = lerp(0.85, 0.1, u);
      f.m.setAttribute("values", "0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 " + K + " 0 0 0 " +
        (0.5 - K * th).toFixed(3));
      return f.url;
    };
  }

  // ---- finish

  // [red, green, blue] tone curves at 0, 1/4, 1/2, 3/4 and 1, then saturation: a small LUT.
  var LOOKS = {
    warm: [[0.03, 0.29, 0.55, 0.79, 1], [0.02, 0.25, 0.5, 0.74, 0.97], [0, 0.2, 0.43, 0.66, 0.9], 1.08],
    "teal-orange": [[0, 0.19, 0.52, 0.83, 1], [0.04, 0.26, 0.5, 0.74, 0.96],
      [0.1, 0.33, 0.5, 0.64, 0.84], 1.15],
    noir: [[0, 0.17, 0.5, 0.84, 1], [0, 0.17, 0.5, 0.84, 1], [0, 0.17, 0.5, 0.84, 1], 0],
    vintage: [[0.1, 0.34, 0.57, 0.8, 0.95], [0.08, 0.3, 0.52, 0.74, 0.9], [0.1, 0.27, 0.45, 0.64, 0.8],
      0.78],
    vivid: [[0, 0.21, 0.5, 0.8, 1], [0, 0.21, 0.5, 0.8, 1], [0, 0.21, 0.5, 0.8, 1], 1.35],
    cool: [[0, 0.22, 0.46, 0.72, 0.95], [0.02, 0.25, 0.5, 0.76, 0.98], [0.05, 0.3, 0.56, 0.8, 1], 0.95],
  };

  // A colour grade on an element (the root grades everything): curves per channel and
  // saturation, `strength` of the way from untouched.
  function grade(target, o) {
    var e = el(target), L = named(LOOKS, "look", opt(o, "look", "warm"), "warm");
    var s = amount01(o, 1, 1.5);
    var fn = function (c, i) {
      var tv = L[i].map(function (v, k) { return +lerp(k / 4, v, s).toFixed(3); }).join(" ");
      return ["feFunc" + c, { type: "table", tableValues: tv }];
    };
    var f = svgFilter([
      ["feColorMatrix", { in: "SourceGraphic", type: "saturate", values: +lerp(1, L[3], s).toFixed(3),
        result: "s" }],
      ["feComponentTransfer", { in: "s" }, fn("R", 0), fn("G", 1), fn("B", 2)],
    ]);
    filt(e, "grade", f.url);
    return f.url;
  }

  // Bright parts bleed soft light. An element gets an SVG filter; a 2D context is drawn back
  // over itself, thresholded, blurred and screened (call it after the frame's drawing).
  function bloom(target, o) {
    var s = opt(o, "strength", 0.8), th = clamp(opt(o, "threshold", 0.55), 0, 0.95);
    var r = opt(o, "radius", 22);
    if (target && target.fillRect) {
      var c = (1 + th) / (1 - th), ctx = target;
      ctx.save();
      set(ctx, { globalCompositeOperation: "screen", globalAlpha: clamp(s, 0, 1),
        filter: "brightness(" + (1 / (1 + th)).toFixed(3) + ") contrast(" + c.toFixed(3) + ") blur(" +
          r + "px)" });
      ctx.drawImage(ctx.canvas, 0, 0);
      ctx.restore();
      return ctx;
    }
    var k = s / (1 - th);
    var lin = { type: "linear", slope: k.toFixed(3), intercept: (-k * th).toFixed(3) };
    var f = svgFilter([
      ["feComponentTransfer", { in: "SourceGraphic", result: "h" }, ["feFuncR", lin],
        ["feFuncG", lin], ["feFuncB", lin]],
      ["feGaussianBlur", { in: "h", stdDeviation: r, result: "g" }],
      ["feBlend", { in: "SourceGraphic", in2: "g", mode: "screen" }],
    ]);
    filt(el(target), "bloom", f.url);
    return f.url;
  }

  // Soft warm leaks of light drifting in from the sides, as film fogged at the gate.
  function lightLeak(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), n = opt(o, "count", 3), seed = opt(o, "seed", 2);
    var cols = colorsOpt(o, "colors", ["#ff8a3d", "#ffc16b", "#ff4f6d"]), A = opt(o, "strength", 0.5);
    var sp = opt(o, "speed", 1), lv = 1 + opt(o, "react", 0) * (level(t) - 0.4);
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    for (var i = 0; i < n; i++) {
      var side = hash(i, 1, seed) < 0.5, c = cols[i % cols.length];
      var cx = b.x + b.w * (side ? 0.06 : 0.94) + b.w * 0.16 * noise1(t * 0.05 * sp + i * 4.7, seed);
      var cy = b.y + b.h * (0.5 + 0.55 * noise1(t * 0.04 * sp + i * 9.3, seed + 1));
      var r = Math.max(b.w, b.h) * (0.3 + 0.2 * hash(i, 2, seed));
      var a = clamp(A * (0.55 + 0.6 * noise1(t * 0.11 * sp + i * 2.9, seed + 2)) * lv, 0, 1);
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(0.6 * noise1(t * 0.03 * sp + i, seed + 3) + hash(i, 3, seed) - 0.5);
      ctx.scale(0.55, 1.3);
      var g = ctx.createRadialGradient(0, 0, 0, 0, 0, r);
      stops(g, 0, rgba(mix(c, "#fff6e8", 0.6), a * 0.8), 0.2, rgba(c, a * 0.8), 0.55, rgba(c, a * 0.3),
        1, rgba(c, 0));
      ctx.fillStyle = g;
      ctx.fillRect(-r, -r, 2 * r, 2 * r);
      ctx.restore();
    }
    ctx.restore();
    return ctx;
  }

  // Projected film: grain, a slight exposure flicker, specks of dust that live one frame each
  // and the odd scratch, and (given `weave`, an element) the frame weaving in the gate.
  function filmLook(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), seed = opt(o, "seed", 1), f = Math.round(t * fps());
    var U = b.u, n = opt(o, "dust", 3), sc = opt(o, "scratches", 1);
    grain(ctx, t, { amount: opt(o, "grain", 0.08), seed: seed * 7 + 3, size: opt(o, "grainSize", 1.6) });
    var fl = opt(o, "flicker", 0.04) * (0.6 * noise1(t * 7, seed) + 0.4 * (hash(f, 3, seed) * 2 - 1));
    ctx.save();
    set(ctx, { globalAlpha: Math.abs(fl), fillStyle: fl > 0 ? "#fff4dc" : "#000000" });
    ctx.fillRect(b.x, b.y, b.w, b.h);
    for (var k = 0; k < n * 2; k++) {
      if (hash(f, k, seed + 1) > 0.5) continue;
      var x = b.x + hash(f, k + 50, seed) * b.w, y = b.y + hash(f, k + 90, seed) * b.h;
      var z = hash(f, k + 130, seed), dark = z < 0.7;
      set(ctx, { globalAlpha: 0.35 + 0.4 * z, fillStyle: dark ? "#140e08" : "#fffaf0",
        strokeStyle: dark ? "#140e08" : "#fffaf0", lineWidth: U * 0.08 });
      ctx.beginPath();
      if (k % 3) {
        ctx.arc(x, y, U * (0.06 + 0.22 * z), 0, TAU);
        ctx.fill();
      } else {
        ctx.moveTo(x, y);
        ctx.quadraticCurveTo(x + U * (z - 0.5) * 3, y + U, x + U * 0.6, y + U * (1 + 2 * z));
        ctx.stroke();
      }
    }
    for (var s = 0; s < sc; s++) {
      var on = noise1(t * 0.6 + s * 7, seed + 4);
      if (on < 0.15) continue;
      var sx = b.x + b.w * (0.5 + 0.45 * noise1(t * 0.3 + s * 3, seed + 5)) +
        (hash(f, s, 9) - 0.5) * U * 0.3;
      set(ctx, { globalAlpha: 0.1 + 0.25 * on, strokeStyle: "#fffaf0", lineWidth: U * 0.07 });
      ctx.beginPath();
      ctx.moveTo(sx, b.y);
      ctx.lineTo(sx + U * 0.2 * noise1(t + s, seed + 6), b.y + b.h);
      ctx.stroke();
    }
    ctx.restore();
    if (o && o.weave) {
      var w = opt(o, "weaveAmount", U * 0.12);
      nudge(el(o.weave), "weave", w * noise1(t * 4, seed + 6), 0.7 * w * noise1(t * 3.1, seed + 7), 0,
        1.004);
    }
    return ctx;
  }

  // Cinema bars for a wider frame (2.39:1 by default), sliding in at `at`, out at `until`.
  function letterbox(tl, o) {
    var fs = frameSize(), h = Math.max(0, (fs[1] - fs[0] / opt(o, "ratio", 2.39)) / 2);
    var at = opt(o, "at", 0), dur = Math.max(0.001, opt(o, "duration", 1.2)), until = opt(o, "until", 0);
    var bars = [0, 1].map(function (i) {
      var e = overlay(opt(o, "color", "#000000"), 8600);
      e.style.height = h.toFixed(1) + "px";
      e.style.top = i ? "auto" : "0";
      e.style.bottom = i ? "0" : "auto";
      e.style.opacity = "1";
      e.style.transformOrigin = i ? "50% 100%" : "50% 0%";
      return e;
    });
    barPx = Math.max(barPx, h);
    for (var c = 0; c < autoCaps.length; c++) autoCaps[c].style.bottom = capBottom();
    tw(tl, bars, { scaleY: 0 }, { scaleY: 1 }, dur, at, "power3.inOut");
    if (until > at) tw(tl, bars, { scaleY: 1 }, { scaleY: 0 }, dur, until, "power3.inOut", false);
    return bars;
  }

  // ---- hits and camera

  // Times for a hit helper: `at` (one time or a list), else the beat or bar grid.
  function hitList(o, tl, kind, upto) {
    var at = opt(o, "at", null);
    // hitAt walks back from the end, so the times must be in order.
    if (at !== null) return [].concat(at).sort(function (a, b) { return a - b; });
    var to = Math.min(opt(o, "to", Infinity), upto === undefined ? Infinity : upto);
    return grid(opt(o, "on", kind), Math.max(1, opt(o, "every", 1) | 0), opt(o, "from", 0), to, tl);
  }

  // The latest hit at or before t still ringing: [envelope 1 to 0, seconds since it, index].
  function hitAt(times, t, decay) {
    for (var i = times.length - 1; i >= 0; i--) {
      var x = t - times[i];
      if (x >= 0) return x < decay ? [Math.pow(1 - x / decay, 2), x, i] : null;
    }
    return null;
  }

  // A camera jolt on each hit (bars by default), seeded noise dying away over `decay`.
  function shake(target, tl, o) {
    var e = el(target), times = hitList(o, tl, "bar"), amt = opt(o, "amount", 14);
    var dec = opt(o, "decay", 0.45), rot = opt(o, "rotate", 0.5), seed = opt(o, "seed", 1);
    var hz = opt(o, "freq", 14);
    return drawLoop(tl, function (t) {
      var h = hitAt(times, t, dec), k = h ? h[0] : 0, x = h ? h[1] * hz : 0;
      var s = seed * 101 + (h ? h[2] : 0) * 7;
      nudge(e, "shake", amt * k * noise1(x, s), amt * k * noise1(x, s + 1),
        rot * k * noise1(x * 0.7, s + 2), 1);
    });
  }

  // An RGB split on each hit (with `slice`, a glitch too), fading over `decay`.
  function chromatic(target, tl, o) {
    var e = el(target), times = hitList(o, tl, "bar"), dec = opt(o, "decay", 0.3);
    var amt = opt(o, "amount", 12), sl = opt(o, "slice", 0), seed = opt(o, "seed", 1), fx = rift();
    return drawLoop(tl, function (t) {
      var h = hitAt(times, t, dec), k = h ? h[0] : 0, fr = Math.floor((t * fps()) / 2);
      filt(e, "chroma", k > 0.01 ? fx(sl * k, amt * k, 1 + Math.floor(hash(fr, seed, 5) * 9999)) : "");
    });
  }

  // A scale punch on each hit (beats by default) dying over `decay`, with a touch of
  // brightness; through nudge and filt, so it adds to a shake, a grade or a react.
  function zoomPunch(target, tl, o) {
    var e = el(target), times = hitList(o, tl, "beat"), amt = opt(o, "amount", 0.06);
    var dec = opt(o, "decay", 0.25), br = opt(o, "flash", 0.15);
    return drawLoop(tl, function (t) {
      var h = hitAt(times, t, dec), k = h ? h[0] : 0;
      nudge(e, "punch", 0, 0, 0, 1 + amt * k);
      filt(e, "punch", k > 0.01 && br ? "brightness(" + (1 + br * k).toFixed(3) + ")" : "");
    });
  }

  // A stutter on each hit (bars by default): for `len` s the element jumps between three
  // seeded positions and sizes in steps of 1/`rate` s, like a few frames caught repeating.
  function stutter(target, tl, o) {
    var e = el(target), times = hitList(o, tl, "bar"), len = opt(o, "len", 0.35);
    var rate = opt(o, "rate", 12), amt = opt(o, "amount", 0.03), seed = opt(o, "seed", 1);
    var W = frameSize()[0];
    return drawLoop(tl, function (t) {
      var h = hitAt(times, t, len);
      if (!h) {
        nudge(e, "stutter", 0, 0, 0, 1);
        filt(e, "stutter", "");
        return;
      }
      var f = Math.floor(h[1] * rate) % 3, s = seed * 131 + h[2] * 17;
      nudge(e, "stutter", (hash(f, s, 1) - 0.5) * 2 * amt * W, 0, 0, 1 + hash(f, s, 2) * amt * 2);
      filt(e, "stutter", f === 1 ? "contrast(1.25) saturate(1.3)" : "");
    });
  }

  var GRIDS = { split: [2, 1], "3col": [3, 1], "2x2": [2, 2], "3x3": [3, 3] };

  // Several pictures at once in a grid over the frame from `start` for `dur` (a chorus), each
  // cell popping in on its own beat (all at start with on: null) and pushing in slowly. Cells
  // copy the pictures (an img's src), so the shots underneath keep their own moves.
  function montage(tl, pics, o) {
    var d = root.document, g = named(GRIDS, "layout", opt(o, "layout", "2x2"), "2x2"), n = g[0] * g[1];
    var start = opt(o, "start", 0), dur = opt(o, "dur", 4), host = rootEl();
    var src = typeof pics === "string" ? Array.prototype.slice.call(d.querySelectorAll(pics))
      : [].concat(pics).map(function (x) { return el(x && x.el ? x.el : x); });
    var imgs = src.map(function (e) {
      return e && (e.tagName === "IMG" ? e : e.querySelector && e.querySelector("img"));
    }).filter(Boolean);
    if (!imgs.length) throw new Error("JBFX.montage: no img among the pictures given");
    var box = d.createElement("div"), on = o && o.on === null ? null : opt(o, "on", "beat");
    box.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;display:grid;" +
      "grid-template-columns:repeat(" + g[0] + ",1fr);grid-template-rows:repeat(" + g[1] +
      ",1fr);gap:" + opt(o, "gap", 6) + "px;background:" + opt(o, "color", "#000000") +
      ";visibility:hidden;z-index:" + opt(o, "z", 50);
    // No cell pops in as the grid goes; cells past the last beat come on with it.
    var beats = on ? grid(on, 1, start - 1e-6, start + dur - 0.4, tl) : [], cells = [];
    for (var i = 0; i < n; i++) {
      var cell = d.createElement("div"), im = d.createElement("img");
      cell.style.cssText = "position:relative;overflow:hidden;visibility:hidden";
      im.src = imgs[i % imgs.length].src;
      im.style.cssText = "width:100%;height:100%;object-fit:cover;display:block";
      cell.appendChild(im);
      box.appendChild(cell);
      cells.push(cell);
      var at = beats.length ? beats[Math.min(i, beats.length - 1)] : start;
      tw(tl, cell, { autoAlpha: 0, scale: 1.15 }, { autoAlpha: 1, scale: 1 }, 0.35, at, "power3.out");
      tw(tl, im, { scale: 1.04 }, { scale: 1.14 }, dur, start, "none");
    }
    if (host) host.appendChild(box);
    tw(tl, box, FROM0, TO1, 0.001, start);
    tw(tl, box, TO1, FROM0, 0.001, start + dur, "none", false);
    return cells;
  }

  // The grid was rebuilt to t every frame: each option set's is built once past the end (hitAt
  // takes the latest hit at or before t, so later ones change nothing).
  var flashGrids = {};

  function flashHits(o, t) {
    if (opt(o, "at", null) !== null) return hitList(o, null, "bar", t + 1e-6);
    var key = [opt(o, "on", "bar"), opt(o, "every", 1), opt(o, "from", 0), opt(o, "to", Infinity),
      !!track()].join("|"), g = flashGrids[key];
    if (!g || g.upto <= t) {
      var upto = Math.max(rootDuration(), t) + 60;
      g = flashGrids[key] = { upto: upto, times: hitList(o, null, "bar", upto) };
    }
    return g.times;
  }

  // A soft flash over the frame on each hit (bars by default), for a drawLoop.
  function beatFlash(target, t, o) {
    var ctx = ctxOf(target), b = box(ctx, o), h = hitAt(flashHits(o, t), t, opt(o, "decay", 0.35));
    if (!h) return ctx;
    var a = opt(o, "strength", 0.35) * h[0], c = opt(o, "color", "#ffffff"), cx = b.x + b.w / 2;
    var cy = b.y + b.h / 2, g = ctx.createRadialGradient(cx, cy, 0, cx, cy, Math.hypot(b.w, b.h) / 2);
    stops(g, 0, rgba(c, a), 1, rgba(c, a * 0.3));
    ctx.save();
    set(ctx, { globalCompositeOperation: "screen", fillStyle: g });
    ctx.fillRect(b.x, b.y, b.w, b.h);
    ctx.restore();
    return ctx;
  }

  // Layers (back to front, or {el, depth}) drifting by depth, nearer ones further and pushing
  // in a little more, each scaled just enough that its edges never show.
  function parallax(layers, tl, o) {
    var fs = frameSize(), start = opt(o, "start", 0), z = opt(o, "zoom", 0.04);
    // How much the nearest layer grows; a page that writes it as a scale (1.05) means 0.05, not
    // the doubling it read as.
    if (z >= 1) z -= 1;
    var dur = opt(o, "duration", Math.max(1, span(tl) - start));
    var dx = (fs[0] * opt(o, "x", 4)) / 100, dy = (fs[1] * opt(o, "y", 1.5)) / 100;
    return layers.map(function (L, i) {
      var given = L && typeof L === "object" && "el" in L, e = el(given ? L.el : L);
      var d = given && L.depth !== undefined ? L.depth : (i + 1) / layers.length;
      var sc = opt(given ? L : null, "cover", opt(o, "cover", true))
        ? +Math.max(1 + (dx * d) / fs[0], 1 + (dy * d) / fs[1]).toFixed(4) : 1;
      tw(tl, e, { x: (-dx * d) / 2, y: (-dy * d) / 2, scale: sc },
        { x: (dx * d) / 2, y: (dy * d) / 2, scale: +(sc * (1 + z * d)).toFixed(4) }, dur, start,
        opt(o, "ease", "sine.inOut"));
      return e;
    });
  }

  // A rack focus: blur from `from` to `to` px, with the slight zoom a real lens breathes.
  function focusPull(target, tl, o) {
    var e = el(target), a = opt(o, "from", 14), b = opt(o, "to", 0), start = opt(o, "start", 0);
    var dur = Math.max(0.001, opt(o, "duration", 1.2)), name = opt(o, "ease", "inOut");
    var br = opt(o, "breathe", 0.03), top = Math.max(a, b, 0.001);
    return drawLoop(tl, function (t) {
      var px = lerp(a, b, ease((t - start) / dur, name));
      filt(e, "focus", px > 0.05 ? "blur(" + px.toFixed(2) + "px)" : "");
      nudge(e, "focus", 0, 0, 0, 1 + (br * px) / top);
    });
  }

  // ---- audio-reactive

  var BANDS = { bass: [0, 4], mid: [4, 10], high: [10, 16] };

  // How loud a range of the spectrum ("bass", "mid", "high") or the whole ("level") is at t.
  function band(t, name, smoothing) {
    var sm = smoothing === undefined ? 0.6 : smoothing;
    if (name === "level") return clamp(level(t, sm), 0, 1);
    var r = named(BANDS, "band", name, "bass"), v = bands(t, NB, sm, 1, 0), s = 0;
    for (var i = r[0]; i < r[1]; i++) s += v[i];
    return s / (r[1] - r[0]);
  }

  var REACT = { scale: 0.08, brightness: 0.35, glow: 28, opacity: 0.6, blur: 6 };

  // Binds a property of an element to a band of the track, frame by frame.
  function react(target, tl, o) {
    var e = el(target), name = opt(o, "band", "bass");
    var prop = oneOf(opt(o, "prop", "scale"), "scale brightness glow opacity blur contrast saturate",
      "prop", "scale");
    if (name !== "level") named(BANDS, "band", name, "bass");
    var sm = opt(o, "smoothing", 0.6), amt = opt(o, "amount", REACT[prop] || 0.1);
    var col = opt(o, "color", "rgba(255,255,255,0.85)"), key = "react-" + prop;
    // Keyed by prop, so a glow and a brightness on one element both hold.
    return drawLoop(tl, function (t) {
      var v = band(t, name, sm) * amt;
      if (prop === "scale") nudge(e, key, 0, 0, 0, 1 + v);
      // A filter, not style.opacity: it multiplies with the opacity a fade or a cut tweens.
      else if (prop === "opacity") filt(e, key, "opacity(" + (1 - amt + v).toFixed(3) + ")");
      else if (prop === "glow") filt(e, key, "drop-shadow(0 0 " + v.toFixed(1) + "px " + col + ")");
      else if (prop === "blur") filt(e, key, "blur(" + v.toFixed(2) + "px)");
      else filt(e, key, prop + "(" + (1 + v).toFixed(3) + ")");
    });
  }

  // ---- kinetic text

  // Letters (or words) as their own boxes: SplitText when the page loaded it, else spans. One
  // inline box holds them, so a flex parent does not drop the spaces between words.
  function split(e, by) {
    var d = root.document, line = d.createElement("span"), text = e.textContent, out = [];
    e.textContent = "";
    e.appendChild(line);
    if (root.SplitText) {
      line.textContent = text;
      // Words alone when words are wanted: char divs inside a word can drop out of a
      // background-clip:text fill (karaoke's sweep).
      var st = new root.SplitText(line, { type: by === "words" ? "words" : "words,chars" });
      return by === "words" ? st.words : st.chars;
    }
    var words = text.split(/\s+/).filter(Boolean);
    words.forEach(function (w, i) {
      var ws = d.createElement("span");
      ws.style.display = "inline-block";
      ws.style.whiteSpace = "nowrap";
      if (by === "words") {
        ws.textContent = w;
        out.push(ws);
      } else {
        Array.from(w).forEach(function (ch) {
          var cs = d.createElement("span");
          cs.style.display = "inline-block";
          cs.textContent = ch;
          ws.appendChild(cs);
          out.push(cs);
        });
      }
      line.appendChild(ws);
      if (i < words.length - 1) line.appendChild(d.createTextNode(" "));
    });
    return out;
  }

  var KINETIC = {
    pop: [{ autoAlpha: 0, scale: 0.3, y: 24 }, { autoAlpha: 1, scale: 1, y: 0 }, "back.out(2.5)", 0.5,
      0.035, "chars"],
    slide: [{ autoAlpha: 0, y: 48 }, { autoAlpha: 1, y: 0 }, "power3.out", 0.7, 0.08, "words"],
    wave: [{ autoAlpha: 0, yPercent: 80, rotation: 12 }, { autoAlpha: 1, yPercent: 0, rotation: 0 },
      "back.out(3)", 0.6, 0.03, "chars"],
    // Its blur (the seventh entry, in px) is set from t through filt; GSAP tweens the rest.
    blur: [{ autoAlpha: 0, scale: 1.15 }, { autoAlpha: 1, scale: 1 }, "power2.out", 0.8, 0.04, "chars",
      12],
    typeOn: [{ autoAlpha: 0 }, { autoAlpha: 1 }, "none", 0.01, 0.045, "chars"],
    // Lyric presets: each word slammed down, letters rolled in on a drum, dropped with a
    // bounce, turned in like cards, or snapped back from a stretch.
    stomp: [{ autoAlpha: 0, scale: 2.6 }, { autoAlpha: 1, scale: 1 }, "back.out(1.4)", 0.45, 0.12,
      "words"],
    slot: [{ autoAlpha: 0, rotationX: -100, yPercent: -30 }, { autoAlpha: 1, rotationX: 0,
      yPercent: 0 }, "back.out(1.6)", 0.6, 0.05, "chars"],
    drop: [{ autoAlpha: 0, yPercent: -160 }, { autoAlpha: 1, yPercent: 0 }, "bounce.out", 0.8, 0.04,
      "chars"],
    flip: [{ autoAlpha: 0, rotationY: 90 }, { autoAlpha: 1, rotationY: 0 }, "power3.out", 0.7, 0.06,
      "words"],
    stretch: [{ autoAlpha: 0, scaleX: 2.4, scaleY: 0.4 }, { autoAlpha: 1, scaleX: 1, scaleY: 1 },
      "elastic.out(1, 0.5)", 0.9, 0.05, "chars"],
  };

  // Text that animates in letter by letter (or word by word), out again after `dur` if given.
  function kinetic(target, tl, o) {
    var e = el(target), st = named(KINETIC, "style", opt(o, "style", "pop"), "pop"), start = opt(o, "start", 0);
    var hold = opt(o, "dur", 0), on = opt(o, "on", null);
    // On the beat it is a word a beat, whatever the style: letters a beat would take a line
    // longer than it is on screen.
    var parts = split(e, on ? "words" : opt(o, "by", st[5])), gap = opt(o, "stagger", st[4]);
    var until = opt(o, "until", hold > 0 ? start + hold : Infinity);
    var beats = on ? grid(on, 1, start - 1e-6, until - 0.3, tl) : [];
    // The turning styles need depth on each part, or a rotation about x or y only squashes.
    var deep = "rotationX" in st[0] || "rotationY" in st[0] ? { transformPerspective: 700 } : {};
    var from = Object.assign({ transformOrigin: "50% 70%" }, deep, st[0]);
    var to = Object.assign({ transformOrigin: "50% 70%" }, deep, st[1]);
    var at = parts.map(function (_, i) {
      return beats.length >= parts.length ? beats[i] : start + i * gap;
    });
    if (beats.length >= parts.length) {
      // One word a beat (or bar), from the first one at or after start: a word on each kick.
      for (var p = 0; p < parts.length; p++) tw(tl, parts[p], from, to, st[3], at[p], st[2]);
    } else {
      tl.fromTo(parts, from, Object.assign({ duration: st[3], ease: st[2], stagger: gap }, to),
        start);
    }
    if (st[6]) {
      drawLoop(tl, function (t) {
        for (var i = 0; i < parts.length; i++) {
          var b = st[6] * (1 - ease((t - at[i]) / st[3], "out"));
          filt(parts[i], "kinetic", b > 0.01 ? "blur(" + b.toFixed(2) + "px)" : "");
        }
      });
    }
    if (hold > 0) tw(tl, e, { autoAlpha: 1 }, { autoAlpha: 0 }, 0.5, start + hold - 0.5, "power2.in", false);
    return parts;
  }

  // A lyric line lit word by word as it is sung: `times` holds each word's start (or {start}).
  function karaoke(target, tl, o) {
    var e = el(target), words = split(e, "words"), times = opt(o, "times", []);
    var hl = opt(o, "color", "#ffd84a"), base = opt(o, "base", "#ffffff"), dim = opt(o, "dim", 0.6);
    if (oneOf(opt(o, "style", "light"), "light sweep", "style", "light") === "sweep") return sweep(tl, words, times, hl, base, o);
    for (var i = 0; i < words.length; i++) {
      var w = words[i], at = times[i];
      w.style.opacity = String(dim);
      w.style.color = base;
      if (at === undefined) continue;
      at = typeof at === "number" ? at : at.start;
      tw(tl, w, { opacity: dim, color: base }, { opacity: 1, color: hl }, 0.12, at, "power1.out", false);
      tw(tl, w, { scale: 1.12 }, { scale: 1 }, 0.35, at, "power2.out", false);
    }
    return words;
  }

  // Karaoke as a fill: each word's colour wipes left to right while it is sung, from its start
  // to the next word's (or `last` s for the final one), set from t.
  function sweep(tl, words, times, hl, base, o) {
    var at = times.map(function (x) { return typeof x === "number" ? x : x && x.start; });
    words.forEach(function (w) {
      w.style.webkitBackgroundClip = w.style.backgroundClip = "text";
      w.style.webkitTextFillColor = "transparent";
      // A caption's shadow would paint over the clipped fill.
      w.style.textShadow = "none";
    });
    drawLoop(tl, function (t) {
      for (var i = 0; i < words.length; i++) {
        var a = at[i], b = at[i + 1] != null ? at[i + 1] : a + opt(o, "last", 0.6);
        var u = a == null ? 0 : clamp((t - a) / Math.max(0.05, b - a), 0, 1), pc = u * 100;
        words[i].style.backgroundImage = "linear-gradient(90deg, " + hl + " " + pc.toFixed(1) +
          "%, " + base + " " + pc.toFixed(1) + "%)";
      }
    });
    return words;
  }

  // Each helper's option keys, so one misspelt or misplaced ("durration", `params` on slides)
  // is named instead of ignored. `duration` also takes `dur`, `colors` also `color`.
  var BOX = "x y w h ", HITS = "on at every from to ", CUES = "cuts on from to ";
  var KEYS = {
    canvas: "width height",
    spectrum: BOX + "style colors smoothing glow mirror gain floor bands radius",
    oscilloscope: BOX + "color glow thickness gain persistence mode",
    waveform: BOX + "window_s color fill glow mirror gain head",
    meter: BOX + "vertical segments colors smoothing glow gain",
    glow: "color blur passes",
    grain: "amount strength seed size fps",
    scanlines: BOX + "spacing alpha color",
    vignette: BOX + "inner color strength",
    graticule: BOX + "divisions color",
    kenBurns: "from to duration start zoom ease",
    onBeats: "every from to",
    onBars: "every from to",
    pulse: "on scale every from to decay",
    fitText: "min max",
    typewriter: "start cps cursor cursorColor",
    particles: BOX + "kind count seed drift colors react",
    synthGrid: BOX + "horizon color sky sun floor glow lines pulse rows speed sunSize",
    beams: BOX + "count seed alpha angle color react speed spread",
    noiseWash: BOX + "alpha colors res scale seed speed",
    spin: "duration start ease turns zoom",
    hueCycle: "duration period saturate start",
    cutTimes: "from to on",
    slides: CUES + "transition duration drift seed kenBurns dipColor color",
    fadeOut: "duration color in",
    fadeIn: "duration color start",
    captions: CUES + "style bottom z color size css gap kinetic",
    lyrics: CUES + "style bottom z color size css gap kinetic lead hold sections",
    titleCard: "style start dur",
    endCard: "style dur",
    lowerThird: "start dur",
    countUp: "from to start duration decimals separator prefix suffix ease",
    scramble: "text start duration seed chars",
    grade: "look strength",
    bloom: "strength threshold radius",
    lightLeak: BOX + "count seed colors strength speed react",
    filmLook: BOX + "seed dust scratches grain grainSize flicker weave weaveAmount",
    letterbox: "ratio at duration until color",
    shake: HITS + "amount decay rotate seed freq",
    chromatic: HITS + "amount decay slice seed",
    zoomPunch: HITS + "amount decay flash",
    stutter: HITS + "amount len rate seed",
    montage: "layout start dur on gap color z",
    beatFlash: BOX + HITS + "decay strength color",
    parallax: "start zoom duration x y cover ease",
    focusPull: "from to start duration ease breathe",
    react: "prop band smoothing amount color",
    kinetic: "style start dur on by stagger until",
    karaoke: "times color base dim style last",
    glCut: "name start duration params",
    shaderLook: HITS + "look seed amount band decay smoothing",
    depthParallax: "move amount focus start dur",
  };

  // `fn` with its options (its last declared argument; one later when a t or a callback sits
  // there, as the still drawers' (ctx, t, o) and glow's (ctx, t, draw, o) forms have it) checked against KEYS[name]. Issues raised while
  // it runs are named for it.
  function checked(name, fn) {
    var ok = {}, list = KEYS[name].split(" ").filter(Boolean), at = fn.length - 1;
    list.forEach(function (k) {
      ok[k] = 1;
      if (k === "duration") ok.dur = 1;
      if (k === "colors") ok.color = 1;
    });
    var names = Object.keys(ok);
    return function () {
      var o = arguments[at], prev = calling;
      if (typeof o === "function" || typeof o === "number") o = arguments[at + 1];
      // grain's layer form, (el, {...}), has no t before its options.
      else if (o === undefined && name === "grain" && arguments[1] && !arguments[1].eventCallback) {
        o = arguments[1];
      }
      calling = name;
      try {
        if (o && typeof o === "object" && !Array.isArray(o)) {
          for (var k in o) {
            if (!ok[k]) warn("unknown option \"" + k + "\"" + near(k, names) + ", ignored");
          }
        }
        return fn.apply(this, arguments);
      } finally {
        calling = prev;
      }
    };
  }

  var api = (root.JBFX = {
    version: 3,
    issues: issues,
    rng: rng,
    noise1: noise1,
    noise2: noise2,
    canvas: canvas,
    clear: clear,
    bands: bands,
    level: level,
    spectrum: spectrum,
    oscilloscope: oscilloscope,
    waveform: waveform,
    meter: meter,
    glow: glow,
    grain: grain,
    scanlines: scanlines,
    vignette: vignette,
    graticule: graticule,
    kenBurns: kenBurns,
    onBeats: onBeats,
    onBars: onBars,
    pulse: pulse,
    fitText: fitText,
    typewriter: typewriter,
    drawLoop: drawLoop,
    lerp: lerp,
    clamp: function (x, lo, hi) {
      return clamp(x, lo === undefined ? 0 : lo, hi === undefined ? 1 : hi);
    },
    ease: ease,
    mix: mix,
    palette: palette,
    hash: hash,
    fbm: fbm,
    particles: particles,
    synthGrid: synthGrid,
    beams: beams,
    noiseWash: noiseWash,
    coverScale: coverScale,
    spin: spin,
    hueCycle: hueCycle,
    cutTimes: cutTimes,
    slides: slides,
    fadeOut: fadeOut,
    fadeIn: fadeIn,
    endCard: endCard,
    captions: captions,
    lyrics: lyrics,
    titleCard: titleCard,
    lowerThird: lowerThird,
    countUp: countUp,
    scramble: scramble,
    grade: grade,
    bloom: bloom,
    lightLeak: lightLeak,
    filmLook: filmLook,
    letterbox: letterbox,
    shake: shake,
    chromatic: chromatic,
    beatFlash: beatFlash,
    parallax: parallax,
    focusPull: focusPull,
    band: band,
    react: react,
    kinetic: kinetic,
    karaoke: karaoke,
    zoomPunch: zoomPunch,
    stutter: stutter,
    montage: montage,
    // For jb-gl.js, appended to this file: not part of the page-facing API.
    _u: { el: el, opt: opt, frameSize: frameSize, hitList: hitList, hitAt: hitAt, warn: warn,
      near: near, checked: checked },
  });
  for (var kn in KEYS) if (api[kn]) api[kn] = checked(kn, api[kn]);
})(typeof window !== "undefined" ? window : this);
