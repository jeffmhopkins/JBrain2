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

  function clamp(x, lo, hi) {
    return x < lo ? lo : x > hi ? hi : x;
  }

  // Canvas state is plain properties with setters, so they can be assigned as a group.
  function set(ctx, props) {
    for (var k in props) ctx[k] = props[k];
    return ctx;
  }

  function opt(o, k, d) {
    return o && o[k] !== undefined && o[k] !== null ? o[k] : d;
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
    var ctx = ctxOf(target), b = box(ctx, o), style = opt(o, "style", "bars");
    var cols = opt(o, "colors", ["#8ad8ff", "#b48cff"]), c1 = cols[0], c2 = cols[1] || cols[0];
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
  function scopeWave(t, k, x) {
    var v = bands(t, NB, 0.5), s = 0;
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
    var mode = opt(o, "mode", "wave"), dt = 1 / fps();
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
        var n = Math.max(200, Math.round(b.w / 3));
        for (var s = 0; s <= n; s++) {
          var x = s / n;
          pts.push(b.x + x * b.w, b.y + b.h / 2 - scopeWave(tg, 1.4 * gain, x) * b.h * 0.42);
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
    var segs = opt(o, "segments", 24), cols = opt(o, "colors", ["#3dffa8", "#ffd23d", "#ff4d5e"]);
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

  var grainTiles = {}, grainKeys = [];

  // Film grain: one seeded noise tile per frame, laid over the picture in overlay mode, so a
  // given frame always gets the same grain however the render is split.
  function grain(target, t, o) {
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
    var off = rng(frame * 31 + seed);
    ctx.save();
    ctx.globalAlpha = amount;
    ctx.globalCompositeOperation = "overlay";
    ctx.fillStyle = ctx.createPattern(tile, "repeat");
    ctx.translate(-off() * 192 * size, -off() * 192 * size);
    ctx.scale(size, size);
    ctx.fillRect(0, 0, ctx.canvas.width / size + 192, ctx.canvas.height / size + 192);
    ctx.restore();
    return ctx;
  }

  function scanlines(target, o) {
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

  function vignette(target, o) {
    var ctx = ctxOf(target), b = box(ctx, o), cx = b.x + b.w / 2, cy = b.y + b.h / 2;
    var r = Math.sqrt(b.w * b.w + b.h * b.h) / 2;
    var g = ctx.createRadialGradient(cx, cy, r * opt(o, "inner", 0.45), cx, cy, r);
    stops(g, 0, CLEAR, 1, opt(o, "color", "#000000"));
    ctx.save();
    ctx.globalAlpha = clamp(opt(o, "strength", 0.55), 0, 1);
    ctx.fillStyle = g;
    ctx.fillRect(b.x, b.y, b.w, b.h);
    ctx.restore();
    return ctx;
  }

  function graticule(target, o) {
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

  function kenBurns(target, tl, o) {
    var e = el(target), fr = opt(o, "from", {}), to = opt(o, "to", {}), start = opt(o, "start", 0);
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
      tl.eventCallback("onUpdate", function () {
        if (prev) prev.apply(tl, params);
        var t = tl.time();
        for (var i = 0; i < list.length; i++) list[i](t);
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

  root.JBFX = {
    version: 1,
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
  };
})(typeof window !== "undefined" ? window : this);
