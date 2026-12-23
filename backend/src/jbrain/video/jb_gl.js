/*
 * jb-gl.js: WebGL shader cuts and looks for video pages (HTML_VIDEO_PLAN.md, V4). The api ships
 * it appended to jb-fx.js, so a page loads both with one tag and reaches it through JBFX.
 *
 * HyperFrames' Chrome runs WebGL on SwiftShader, on the CPU: at 1080p a transition here costs
 * 30 to 500 ms a frame (`ms` below, measured on 4 cores), and only while a cut is on screen.
 * A shot's picture (its img, video or canvas) is drawn straight from the element as a texture,
 * placed where its Ken Burns move has it this frame, so nothing captures the DOM. Each frame is
 * still a pure function of t: textures hold pixels, never state, and every uniform is set on
 * every draw. Without WebGL, or for a name not listed, a cut falls back to a crossfade.
 *
 * The shaders are gl-transitions 3.7.0 (https://github.com/gl-transitions/gl-transitions),
 * MIT, copyright (c) 2017-present gl-transitions contributors, each by the author named in
 * `by`; comment lines were dropped and the code is otherwise unchanged:
 *
 *   Permission is hereby granted, free of charge, to any person obtaining a copy of this
 *   software and associated documentation files (the "Software"), to deal in the Software
 *   without restriction, including without limitation the rights to use, copy, modify, merge,
 *   publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons
 *   to whom the Software is furnished to do so, subject to the following conditions: The above
 *   copyright notice and this permission notice shall be included in all copies or substantial
 *   portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
 *   EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
 *   FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT
 *   HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF
 *   CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE
 *   USE OR OTHER DEALINGS IN THE SOFTWARE.
 */
(function (root) {
  "use strict";

  var FX = root.JBFX;
  if (!FX) return;
  var U = FX._u;

  var VS = "attribute vec2 a_p;varying vec2 v_uv;" +
    "void main(){v_uv=a_p*0.5+0.5;gl_Position=vec4(a_p,0.0,1.0);}";

  // A shader reads a shot through getFromColor/getToColor in frame coordinates (0..1, y up).
  // Box is where the picture's pixels land this frame and clip what of it shows, in canvas
  // pixels, so object-fit, Ken Burns and a picture smaller than the frame all come out right.
  // A shader that reads past the frame's edge gets the edge, as gl-transitions' own clamped
  // textures give it; inside the frame, outside the picture (a letterbox, an inset shot), is
  // transparent, so the page behind shows through as it does around the shots themselves.
  var CUT_HEAD = [
    "precision highp float;",
    "varying vec2 v_uv;",
    "uniform sampler2D u_from, u_to;",
    "uniform vec4 u_fromBox, u_toBox, u_fromClip, u_toClip;",
    "uniform vec2 u_size;",
    "uniform float progress, ratio;",
    "vec4 u_pick(sampler2D s, vec4 box, vec4 clip, vec2 uv) {",
    "  vec2 p = vec2(clamp(uv.x, 0.0, 1.0), 1.0 - clamp(uv.y, 0.0, 1.0)) * u_size;",
    "  vec2 q = (p - box.xy) / box.zw;",
    "  if (p.x < clip.x || p.y < clip.y || p.x > clip.z || p.y > clip.w ||",
    "      q.x < 0.0 || q.y < 0.0 || q.x > 1.0 || q.y > 1.0) return vec4(0.0);",
    "  return texture2D(s, q);",
    "}",
    "vec4 getFromColor(vec2 uv) { return u_pick(u_from, u_fromBox, u_fromClip, uv); }",
    "vec4 getToColor(vec2 uv) { return u_pick(u_to, u_toBox, u_toClip, uv); }",
    "",
  ].join("\n");
  var CUT_MAIN = "\nvoid main() { gl_FragColor = transition(v_uv); }";
  // The canvas is straight alpha. The older shaders mix a picture with u_pick's empty
  // vec4(0) and so return premultiplied colour, which would darken a letterbox twice: those
  // divide it back out. The ones below already return straight colour.
  var CUT_MAIN_PREMUL = "\nvoid main() { vec4 c = transition(v_uv);" +
    " gl_FragColor = c.a > 0.0 ? vec4(c.rgb / c.a, c.a) : vec4(0.0); }";
  var STRAIGHT = { LiquidFill: 1, VhsTracking: 1, ImpactFrames: 1, WaterDrop: 1, HeatHaze: 1,
    SpeedLines: 1, LightningFlash: 1, KickSnare: 1 };

  // The old shot goes off just before the canvas does, so no frame shows both shots bare.
  var QUICK = 0.001;

  function lookup(table, name) {
    var key = String(name || "").replace(/^gl:/i, "").toLowerCase();
    for (var k in table) if (k.toLowerCase() === key) return k;
    return null;
  }

  // One WebGL context for the page, off screen, drawing for every surface in turn. A context
  // per surface ran out at Chrome's 16: a 20-shot video with looks lost its oldest contexts,
  // and with them its cuts, without a word. Programs, uniform locations and textures live
  // here, so a picture two surfaces draw uploads once. Null without WebGL.
  var G;

  function shared() {
    if (G !== undefined) return G;
    var cv = root.document.createElement("canvas"), gl = null;
    try {
      gl = cv.getContext("webgl", { preserveDrawingBuffer: true, premultipliedAlpha: false,
        antialias: false });
    } catch (e) {
      gl = null;
    }
    if (!gl || !root.WebGLRenderingContext || !(gl instanceof root.WebGLRenderingContext)) {
      return (G = null);
    }
    var buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    G = { cv: cv, gl: gl, buf: buf, progs: {}, locs: new WeakMap(), tex: new Map(), lost: false };
    // From then on cuts are drawn as crossfades and looks leave their picture as it is.
    if (cv.addEventListener) {
      cv.addEventListener("webglcontextlost", function () {
        if (!G.lost) U.warn("WebGL context lost: gl cuts play as crossfades, looks as none");
        G.lost = true;
      });
    }
    return G;
  }

  function lost() {
    if (!G.lost && G.gl.isContextLost && G.gl.isContextLost()) {
      U.warn("WebGL context lost: gl cuts play as crossfades, looks as none");
      G.lost = true;
    }
    return G.lost;
  }

  // A 2D canvas over the shots in `host`, one per host, hidden until a cut draws on it: the
  // shared context's frame is copied onto it. Null where the browser has no WebGL (node, a
  // GPU-less Chrome without SwiftShader). It goes straight after the last shot at the shots'
  // own z-index, so it covers them and nothing the page put above them.
  function surface(host, above) {
    if (host.__jbglSurface !== undefined) return host.__jbglSurface;
    var cv = root.document.createElement("canvas"), c2 = shared() && cv.getContext("2d");
    if (!c2) return (host.__jbglSurface = null);
    cv.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;" +
      "pointer-events:none;display:none";
    var sf = (host.__jbglSurface = { cv: cv, c2: c2, host: host, shown: false, cuts: [],
      tls: [], shots: [], look: null });
    stack(sf, above);
    return sf;
  }

  // Each cut added to a surface may bring later shots, so the canvas moves to sit after the
  // last of all of them, at the highest z-index among them (at build time, not per frame).
  function stack(sf, shots) {
    (shots || []).forEach(function (e) {
      if (sf.shots.indexOf(e) < 0) sf.shots.push(e);
    });
    var host = sf.host, cv = sf.cv, z = null, last = null;
    var kids = Array.prototype.slice.call(host.children || []);
    sf.shots.forEach(function (e) {
      var zi = parseInt(root.getComputedStyle(e).zIndex, 10);
      if (zi === zi && (z === null || zi > z)) z = zi;
      if (kids.indexOf(e) > kids.indexOf(last)) last = e;
    });
    cv.style.zIndex = z === null ? "auto" : String(z);
    if (last && host.insertBefore) host.insertBefore(cv, last.nextSibling || null);
    else if (cv.parentNode !== host) host.appendChild(cv);
  }

  function compile(key, src) {
    if (key in G.progs) return G.progs[key];
    var gl = G.gl, p = gl.createProgram(), ok = true;
    [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, src]].forEach(function (s) {
      var sh = gl.createShader(s[0]);
      gl.shaderSource(sh, s[1]);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        ok = false;
        var log = gl.getShaderInfoLog(sh);
        U.warn("shader " + key + " does not compile, so it is skipped: " + String(log).slice(0, 120));
      }
      gl.attachShader(p, sh);
    });
    gl.bindAttribLocation(p, 0, "a_p");
    gl.linkProgram(p);
    if (!ok || !gl.getProgramParameter(p, gl.LINK_STATUS)) p = null;
    if (p) G.locs.set(p, {});
    return (G.progs[key] = p);
  }

  // Looked up once per program and name: every uniform is still set on every draw.
  function loc(prog, name) {
    var m = G.locs.get(prog);
    if (!(name in m)) m[name] = G.gl.getUniformLocation(prog, name);
    return m[name];
  }

  function live(pic) {
    return pic.tagName === "VIDEO" || pic.tagName === "CANVAS";
  }

  // Natural pixel size of a picture, or null while it has none to give.
  function natural(pic) {
    if (pic.tagName === "IMG") {
      return pic.complete && pic.naturalWidth ? [pic.naturalWidth, pic.naturalHeight] : null;
    }
    if (pic.tagName === "VIDEO") {
      return pic.readyState >= 2 ? [pic.videoWidth, pic.videoHeight] : null;
    }
    return pic.width && pic.height ? [pic.width, pic.height] : null;
  }

  // A still uploads once; a video or a canvas changes, so it uploads on every draw, which is
  // what keeps the cut a function of t. A still is first scaled down to what the frame can
  // show of it (with room for a push-in), and only the last few used are kept: full-size
  // photos held for the page's life cost 48 MB each at 12 MP.
  var KEEP = 6, ROOM = 1.25;

  function upload(gl, pic) {
    var n = natural(pic), fs = U.frameSize(), k = Math.min(1, ROOM * Math.max(fs[0] / n[0],
      fs[1] / n[1]));
    if (live(pic) || k >= 0.999) return gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA,
      gl.UNSIGNED_BYTE, pic);
    var sc = G.scratch || (G.scratch = root.document.createElement("canvas"));
    sc.width = Math.max(1, Math.round(n[0] * k));
    sc.height = Math.max(1, Math.round(n[1] * k));
    var c = sc.getContext("2d");
    c.imageSmoothingQuality = "high";
    c.clearRect(0, 0, sc.width, sc.height);
    c.drawImage(pic, 0, 0, sc.width, sc.height);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, sc);
  }

  function texture(pic, unit) {
    var gl = G.gl, held = G.tex.get(pic);
    gl.activeTexture(gl.TEXTURE0 + unit);
    if (held) {
      // Most recently used last, so eviction takes the one longest unused.
      G.tex.delete(pic);
      G.tex.set(pic, held);
      if (!live(pic)) {
        gl.bindTexture(gl.TEXTURE_2D, held);
        return true;
      }
    }
    if (!natural(pic)) return false;
    var tex = held || gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    try {
      upload(gl, pic);
      // A picture past MAX_TEXTURE_SIZE sets an error rather than throwing.
      if (gl.getError() !== gl.NO_ERROR) throw new Error("upload");
    } catch (e) {
      // A cross-origin picture taints: it never uploads, so nothing is kept for it.
      gl.deleteTexture(tex);
      G.tex.delete(pic);
      return false;
    }
    G.tex.set(pic, tex);
    // Never the one just bound: it is the newest, and this is the oldest.
    while (G.tex.size > KEEP) {
      var old = G.tex.keys().next().value;
      gl.deleteTexture(G.tex.get(old));
      G.tex.delete(old);
    }
    return true;
  }

  function percent(v, room) {
    if (/%$/.test(v)) return parseFloat(v) / 100;
    var px = parseFloat(v);
    return room ? (isFinite(px) ? px / room : 0.5) : 0.5;
  }

  // Where a picture's pixels sit on the canvas this frame ([x, y, w, h]) and the part of the
  // canvas it shows in ([x0, y0, x1, y1]), its own box cut to its shot's. Read from layout, so
  // any GSAP or CSS transform counts; a rotation counts as its bounding box.
  function place(sf, pic, shot) {
    var cv = sf.cv, cr = cv.getBoundingClientRect(), r = pic.getBoundingClientRect();
    var kx = cv.width / (cr.width || 1), ky = cv.height / (cr.height || 1);
    var lw = pic.offsetWidth || r.width || 1, lh = pic.offsetHeight || r.height || 1;
    var sx = r.width / lw, sy = r.height / lh, n = natural(pic) || [lw, lh];
    var cs = root.getComputedStyle(pic), fit = cs.objectFit || "fill", w = lw, h = lh;
    if (pic.tagName !== "CANVAS" || fit !== "fill") {
      if (fit === "cover" || fit === "contain" || fit === "scale-down") {
        var s = fit === "cover" ? Math.max(lw / n[0], lh / n[1]) : Math.min(lw / n[0], lh / n[1]);
        if (fit === "scale-down") s = Math.min(s, 1);
        w = n[0] * s;
        h = n[1] * s;
      } else if (fit === "none") {
        w = n[0];
        h = n[1];
      }
    }
    var pos = (cs.objectPosition || "50% 50%").split(/\s+/);
    var ox = (lw - w) * percent(pos[0] || "50%", lw - w);
    var oy = (lh - h) * percent(pos[1] || "50%", lh - h);
    var x = (r.left - cr.left) * kx, y = (r.top - cr.top) * ky;
    var clip = [x, y, x + r.width * kx, y + r.height * ky];
    if (shot && shot !== pic) {
      var b = shot.getBoundingClientRect();
      clip = [Math.max(clip[0], (b.left - cr.left) * kx), Math.max(clip[1], (b.top - cr.top) * ky),
        Math.min(clip[2], (b.right - cr.left) * kx), Math.min(clip[3], (b.bottom - cr.top) * ky)];
    }
    return { box: [x + ox * sx * kx, y + oy * sy * ky, w * sx * kx, h * sy * ky], clip: clip };
  }

  // A colour param may be "#f80", "#ff8800" or "rgb(255, 136, 0)" as well as [1, 0.53, 0].
  function numbers(v) {
    if (typeof v !== "string") return [].concat(v).map(Number);
    var h = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(v.trim()), c = [];
    if (h) {
      var x = h[1].length === 3 ? h[1].replace(/(.)/g, "$1$1") : h[1];
      for (var i = 0; i < 6; i += 2) c.push(parseInt(x.slice(i, i + 2), 16) / 255);
      return c.concat([1]);
    }
    var m = v.match(/[\d.]+/g) || [];
    if (/^rgba?\(/i.test(v.trim())) {
      var rgb = m.map(function (n, i) { return i < 3 ? +n / 255 : +n; });
      return rgb.concat(m.length < 4 ? [1] : []);
    }
    return [Number(v)];
  }

  // A cut's params by its uniforms' names and types: one it has no uniform for, or a colour it
  // cannot read ("orange"), was dropped and the cut drew with its default.
  function checkParams(key, params) {
    var types = GLT[key].types, kept = {};
    for (var k in params || {}) {
      var bad = types[k] && numbers(params[k]).some(function (x) { return x !== x; });
      if (types[k] && !bad) kept[k] = params[k];
      else if (bad) {
        U.warn("gl:" + key + ": param " + k + " " + JSON.stringify(params[k]) +
          " is not a number, #hex, rgb() or [r, g, b] in 0-1; used the default");
      } else {
        U.warn("gl:" + key + ": unknown param \"" + k + "\"" + U.near(k, Object.keys(types)) +
          ", ignored");
      }
    }
    return kept;
  }

  function uniforms(gl, prog, types, params) {
    for (var k in types) {
      var at = loc(prog, k), v = params[k], ty = types[k];
      if (!at || v === undefined) continue;
      var a = numbers(v);
      if (ty === "float") gl.uniform1f(at, a[0]);
      else if (ty === "int" || ty === "bool") gl.uniform1i(at, a[0] | 0);
      else if (ty === "ivec2") gl.uniform2i(at, a[0] | 0, a[1] | 0);
      else if (ty === "vec2") gl.uniform2f(at, a[0], a[1]);
      else if (ty === "vec3") gl.uniform3f(at, a[0], a[1], a[2]);
      else if (ty === "vec4") gl.uniform4f(at, a[0], a[1], a[2], a[3]);
    }
  }

  // Sizes the surface to its host and the shared canvas to the surface, then starts a draw.
  function begin(sf, prog) {
    var cv = sf.cv, w = sf.host.clientWidth || U.frameSize()[0];
    var h = sf.host.clientHeight || U.frameSize()[1], gl = G.gl;
    if (cv.width !== w) cv.width = w;
    if (cv.height !== h) cv.height = h;
    if (G.cv.width !== w) G.cv.width = w;
    if (G.cv.height !== h) G.cv.height = h;
    gl.viewport(0, 0, w, h);
    gl.useProgram(prog);
  }

  // Draws the quad and copies the frame onto the surface.
  function finish(sf) {
    var gl = G.gl, c2 = sf.c2;
    gl.bindBuffer(gl.ARRAY_BUFFER, G.buf);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    c2.clearRect(0, 0, sf.cv.width, sf.cv.height);
    c2.drawImage(G.cv, 0, 0);
    return true;
  }

  function hide(sf) {
    if (sf.shown) sf.cv.style.display = "none";
    sf.shown = false;
  }

  function show(sf) {
    if (!sf.shown) sf.cv.style.display = "block";
    sf.shown = true;
  }

  function pictureOf(e) {
    return (e.querySelector && e.querySelector("img,video,canvas")) || e;
  }

  // One frame of cut `spec` between two shots at progress u; false (and the canvas hidden, so
  // the shots show through as a hard cut) when a picture is not ready to draw.
  function drawCut(spec, a, b, u) {
    var sf = spec.sf, gl = G.gl, prog = spec.prog, pa = pictureOf(a), pb = pictureOf(b);
    if (!natural(pa) || !natural(pb)) {
      hide(sf);
      return false;
    }
    // Shown before it is measured: a hidden canvas has no box to place the pictures in.
    show(sf);
    if (lost()) return crossfade(sf, a, pa, b, pb, u);
    begin(sf, prog);
    if (!texture(pa, 0) || !texture(pb, 1)) {
      hide(sf);
      return false;
    }
    var fa = place(sf, pa, a), fb = place(sf, pb, b), L = function (n) {
      return loc(prog, n);
    };
    gl.uniform1i(L("u_from"), 0);
    gl.uniform1i(L("u_to"), 1);
    gl.uniform4fv(L("u_fromBox"), fa.box);
    gl.uniform4fv(L("u_toBox"), fb.box);
    gl.uniform4fv(L("u_fromClip"), fa.clip);
    gl.uniform4fv(L("u_toClip"), fb.clip);
    gl.uniform2f(L("u_size"), sf.cv.width, sf.cv.height);
    gl.uniform1f(L("progress"), FX.clamp(u, 0, 1));
    gl.uniform1f(L("ratio"), sf.cv.width / sf.cv.height);
    uniforms(gl, prog, spec.types, spec.params);
    return finish(sf);
  }

  // A cut whose context was lost, drawn in 2D on its surface: the incoming picture fading in
  // over the outgoing one, each where its shot has it this frame. A hard cut otherwise.
  function crossfade(sf, a, pa, b, pb, u) {
    var c2 = sf.c2, w = sf.host.clientWidth || U.frameSize()[0];
    var h = sf.host.clientHeight || U.frameSize()[1];
    if (sf.cv.width !== w) sf.cv.width = w;
    if (sf.cv.height !== h) sf.cv.height = h;
    c2.clearRect(0, 0, w, h);
    [[pa, a, 1], [pb, b, FX.clamp(u, 0, 1)]].forEach(function (x) {
      var f = place(sf, x[0], x[1]);
      c2.save();
      c2.globalAlpha = x[2];
      c2.beginPath();
      c2.rect(f.clip[0], f.clip[1], f.clip[2] - f.clip[0], f.clip[3] - f.clip[1]);
      c2.clip();
      c2.drawImage(x[0], f.box[0], f.box[1], f.box[2], f.box[3]);
      c2.restore();
    });
    return true;
  }

  // A cut ready to draw over the shots in `host`, or null (so the caller falls back) when the
  // name is unknown, the browser has no WebGL, or the shader will not compile.
  function drawable(e) {
    return /^(IMG|VIDEO|CANVAS)$/.test(pictureOf(e).tagName || "");
  }

  // `pair` is the two shots the cut joins, `shots` every shot on the host (for stacking).
  function prepare(name, params, host, pair, shots) {
    var key = lookup(GLT, name);
    if (!key) U.warn("unknown gl cut \"" + name + "\", playing a crossfade" + U.near(
      String(name).replace(/^gl:/i, ""), Object.keys(GLT)));
    else params = checkParams(key, params);
    // A shot with no picture would leave the canvas empty: a crossfade suits it better.
    if (!key || !host) return null;
    if (!pair.every(drawable)) {
      U.warn("gl:" + key + " needs an img, video or canvas in both shots; played a crossfade");
      return null;
    }
    var sf = surface(host, shots);
    if (!sf || lost()) return null;
    stack(sf, shots);
    var t = GLT[key], main = STRAIGHT[key] ? CUT_MAIN : CUT_MAIN_PREMUL;
    var prog = compile(key, CUT_HEAD + t.glsl + main);
    if (!prog) return null;
    return { name: key, sf: sf, prog: prog, types: t.types,
      params: Object.assign({}, t.params, params || {}) };
  }

  // Every cut on a surface, from slides or glCut, goes on its list, and one loop per surface
  // and timeline draws the latest-starting cut that holds t (its incoming shot is the one on
  // top) and hides the canvas otherwise: a loop per cut would hide what an earlier one had
  // just drawn. One timeline per host: a second one's loop would hide the first's frame.
  function addCut(tl, cut) {
    var sf = cut.spec.sf;
    cut.tl = tl;
    sf.cuts.push(cut);
    if (sf.tls.indexOf(tl) >= 0) return;
    sf.tls.push(tl);
    FX.drawLoop(tl, function (t) {
      var on = null;
      for (var i = 0; i < sf.cuts.length; i++) {
        var c = sf.cuts[i], u = (t - c.start) / c.d;
        if (c.tl === tl && u >= 0 && u < 1 && (!on || c.start >= on.start)) on = c;
      }
      if (!(on && drawCut(on.spec, on.a, on.b, (t - on.start) / on.d))) hide(sf);
    });
  }

  function runCuts(tl, list) {
    for (var j = 1; j < list.length; j++) {
      var s = list[j];
      if (!s.gl) continue;
      addCut(tl, { spec: s.gl, a: list[j - 1].el, b: s.el, start: s.start, d: s.transition });
    }
  }

  // A GL cut between any two elements' pictures, for a page that does its own scenes: `to`
  // shows from `start`, `from` hides as the cut ends, and the shader covers the overlap.
  // Returns false, with a crossfade in its place, when the cut cannot run.
  function glCut(tl, from, to, o) {
    var a = U.el(from), b = U.el(to), start = U.opt(o, "start", 0), d = U.opt(o, "duration", 1);
    var spec = prepare(U.opt(o, "name", "CrossWarp"), U.opt(o, "params", null), b.parentNode,
      [a, b], [a, b]);
    if (!spec) {
      tl.fromTo(b, { autoAlpha: 0 }, { autoAlpha: 1, duration: d, ease: "power1.out" }, start);
      tl.fromTo(a, { autoAlpha: 1 }, { autoAlpha: 0, duration: d, ease: "power2.in",
        immediateRender: false }, start);
      return false;
    }
    tl.fromTo(b, { autoAlpha: 0 }, { autoAlpha: 1, duration: QUICK }, start);
    tl.fromTo(a, { autoAlpha: 1 }, { autoAlpha: 0, duration: QUICK, immediateRender: false },
      start + d - QUICK);
    addCut(tl, { spec: spec, a: a, b: b, start: start, d: d });
    return true;
  }

  // ---- looks: a shot's picture redrawn through a shader, driven by the beat or a band

  // Our own shaders (not gl-transitions). Each reads the picture through pic(uv) and has
  // u_k, its strength this frame (0 leaves the picture as it is), u_since (seconds since the
  // hit that set it), u_t and u_seed.
  var LOOK_HEAD = [
    "precision highp float;",
    "varying vec2 v_uv;",
    "uniform sampler2D u_img;",
    "uniform vec4 u_box, u_clip;",
    "uniform vec2 u_size;",
    "uniform float u_k, u_since, u_t, u_seed, ratio;",
    "vec4 pic(vec2 uv) {",
    "  vec2 p = vec2(clamp(uv.x, 0.0, 1.0), 1.0 - clamp(uv.y, 0.0, 1.0)) * u_size;",
    "  vec2 q = (p - u_box.xy) / u_box.zw;",
    "  if (p.x < u_clip.x || p.y < u_clip.y || p.x > u_clip.z || p.y > u_clip.w ||",
    "      q.x < 0.0 || q.y < 0.0 || q.x > 1.0 || q.y > 1.0) return vec4(0.0);",
    "  return texture2D(u_img, q);",
    "}",
    "float u_hash(vec2 p) {",
    "  return fract(sin(dot(p, vec2(12.9898, 78.233)) + u_seed) * 43758.5453);",
    "}",
    "vec2 u_asp(vec2 v) { return vec2(v.x * ratio, v.y); }",
    "",
  ].join("\n");

  // name: [the look's GLSL, does the beat drive it ("hit") or is it a style held at `amount`]
  var LOOKS = {
    // A ring of refraction racing out from the centre on each hit.
    shockwave: ["hit", [
      "vec4 look(vec2 uv) {",
      "  vec2 d = u_asp(uv - 0.5); float r = u_since * 1.6, dist = length(d);",
      "  float x = (dist - r) / 0.09;",
      "  if (abs(x) >= 1.0 || dist < 1e-4) return pic(uv);",
      "  float w = (1.0 - x * x) * u_k;",
      "  vec4 c = pic(uv - normalize(d) / vec2(ratio, 1.0) * w * 0.04 * sign(x));",
      "  return vec4(c.rgb * (1.0 + 0.25 * w), c.a);",
      "}"]],
    // A radial motion blur toward the centre: the punch-in of a kick.
    zoomBlur: ["hit", [
      "vec4 look(vec2 uv) {",
      "  vec4 s = vec4(0.0);",
      "  for (int i = 0; i < 16; i++) s += pic(mix(uv, vec2(0.5), float(i) / 15.0 * 0.12 * u_k));",
      "  return s / 16.0;",
      "}"]],
    // Red and blue pulled apart sideways.
    rgbSplit: ["hit", [
      "vec4 look(vec2 uv) {",
      "  vec2 o = vec2(0.014 * u_k, 0.0); vec4 c = pic(uv);",
      "  return vec4(pic(uv + o).r, c.g, pic(uv - o).b, c.a);",
      "}"]],
    // Rows torn sideways by seeded amounts that change 15 times a second, with a colour split.
    glitch: ["hit", [
      "vec4 look(vec2 uv) {",
      "  float row = floor(uv.y * 28.0), f = floor(u_t * 15.0);",
      "  float tear = step(1.0 - 0.55 * u_k, u_hash(vec2(row, f)));",
      "  vec2 q = uv + vec2((u_hash(vec2(row + 7.0, f)) - 0.5) * 0.18 * u_k * tear, 0.0);",
      "  vec2 o = vec2(0.01 * u_k, 0.0); vec4 c = pic(q);",
      "  return vec4(pic(q + o).r, c.g, pic(q - o).b, c.a);",
      "}"]],
    // The middle of the frame wrung round.
    twist: ["hit", [
      "vec4 look(vec2 uv) {",
      "  vec2 d = u_asp(uv - 0.5); float r = length(d), f = max(0.0, 1.0 - r / 0.6);",
      "  float a = 2.6 * u_k * f * f, s = sin(a), c = cos(a);",
      "  d = mat2(c, -s, s, c) * d;",
      "  return pic(d / vec2(ratio, 1.0) + 0.5);",
      "}"]],
    // A fish-eye swell from the centre.
    bulge: ["hit", [
      "vec4 look(vec2 uv) {",
      "  vec2 d = u_asp(uv - 0.5); float r = length(d), R = 0.55;",
      "  if (r >= R) return pic(uv);",
      "  d *= mix(1.0, pow(r / R, 0.6), u_k);",
      "  return pic(d / vec2(ratio, 1.0) + 0.5);",
      "}"]],
    // Blocks that grow with the hit.
    pixelate: ["hit", [
      "vec4 look(vec2 uv) {",
      "  vec2 cell = vec2(2.0 + 46.0 * u_k) / u_size;",
      "  return pic((floor(uv / cell) + 0.5) * cell);",
      "}"]],
    // Ink dots sized by darkness, on paper, mixed in by strength.
    halftone: ["style", [
      "vec4 look(vec2 uv) {",
      "  float s = 9.0, a = 0.785; mat2 m = mat2(cos(a), -sin(a), sin(a), cos(a));",
      "  vec2 p = m * (uv * u_size / s), cell = floor(p) + 0.5;",
      "  vec4 c = pic((transpose_(m) * cell) * s / u_size);",
      "  float l = dot(c.rgb, vec3(0.299, 0.587, 0.114));",
      "  float dot_ = 1.0 - smoothstep(-0.06, 0.06, length(p - cell) - 0.62 * sqrt(1.0 - l));",
      "  vec4 o = pic(uv);",
      "  return vec4(mix(o.rgb, mix(vec3(0.96, 0.94, 0.88), c.rgb * 0.55, dot_), u_k), o.a);",
      "}"]],
    // A curved tube: barrel bend, scanlines, a little colour fringe and a dark rim.
    crt: ["style", [
      "vec4 look(vec2 uv) {",
      "  vec2 d = uv - 0.5; d *= 1.0 + 0.12 * u_k * dot(d, d) * 4.0; vec2 q = d + 0.5;",
      "  if (q.x < 0.0 || q.y < 0.0 || q.x > 1.0 || q.y > 1.0) return vec4(0.0, 0.0, 0.0, 1.0);",
      "  vec2 o = vec2(0.0015 * u_k, 0.0); vec4 c = pic(q);",
      "  vec3 col = vec3(pic(q + o).r, c.g, pic(q - o).b);",
      "  col *= 1.0 - 0.28 * u_k * (0.5 + 0.5 * sin(q.y * u_size.y * 3.14159));",
      "  col *= 1.0 - 0.6 * u_k * pow(length(d) * 1.2, 3.0);",
      "  return vec4(col, 1.0);",
      "}"]],
    // The left half mirrored onto the right (mirrorV: the top onto the bottom), and quad both.
    mirror: ["style", [
      "vec4 look(vec2 uv) {",
      "  vec2 q = vec2(uv.x < 0.5 ? uv.x : 1.0 - uv.x, uv.y);",
      "  return mix(pic(uv), pic(q), u_k);",
      "}"]],
    mirrorV: ["style", [
      "vec4 look(vec2 uv) {",
      "  vec2 q = vec2(uv.x, uv.y > 0.5 ? uv.y : 1.0 - uv.y);",
      "  return mix(pic(uv), pic(q), u_k);",
      "}"]],
    quad: ["style", [
      "vec4 look(vec2 uv) {",
      "  vec2 q = vec2(uv.x < 0.5 ? uv.x : 1.0 - uv.x, uv.y > 0.5 ? uv.y : 1.0 - uv.y);",
      "  return mix(pic(uv), pic(q), u_k);",
      "}"]],
    // Six mirrored wedges turning slowly, mixed in by strength.
    kaleido: ["style", [
      "vec4 look(vec2 uv) {",
      "  vec2 d = u_asp(uv - 0.5); float a = atan(d.y, d.x) + u_t * 0.2, w = 6.2831853 / 6.0;",
      "  a = abs(mod(a, w) - w * 0.5); vec2 q = length(d) * vec2(cos(a), sin(a));",
      "  vec4 k = pic(q / vec2(ratio, 1.0) + 0.5), o = pic(uv);",
      "  return mix(o, k, u_k);",
      "}"]],
  };
  // GLSL ES 1.00 has no transpose(): halftone's rotation is orthonormal, so it is this.
  var LOOK_LIB = "mat2 transpose_(mat2 m) { return mat2(m[0][0], m[1][0], m[0][1], m[1][1]); }\n";
  // Straight alpha, as for the cuts: a look that averages samples past the picture's edge
  // (pic's empty vec4(0)) returns premultiplied colour, so it is divided back out.
  var LOOK_MAIN = "\nvoid main() { vec4 c = look(v_uv);" +
    " gl_FragColor = c.a > 0.0 ? vec4(c.rgb / c.a, c.a) : vec4(0.0); }";

  // How strong a look is at t: a hit look rides the latest beat or bar (or `at` times), a style
  // holds at `amount`, and with `band` either one follows that band of the track instead, its
  // "since" cycling every 0.8 s so a shockwave's ring still travels.
  function strength(o, tl, hit) {
    var amt = U.opt(o, "amount", 1), name = U.opt(o, "band", null), dec = U.opt(o, "decay", 0.5);
    var times = hit && !name ? U.hitList(o, tl, "beat") : null;
    return function (t) {
      if (name) return [amt * FX.band(t, name, U.opt(o, "smoothing", 0.6)), t % 0.8];
      if (!hit) return [amt, t];
      var h = U.hitAt(times, t, dec);
      return h ? [amt * h[0], h[1]] : [0, 9];
    };
  }

  // Redraws each target's picture through look `name` on a canvas over it, frame by frame.
  // Targets are shots holding a picture: an element, a list (slides' own list too) or a
  // selector (every match). A bare picture has no shot of its own to put the canvas in (it
  // would land with the cuts' canvas over every shot), so it is skipped. With nothing to draw
  // (no WebGL, an unknown look) the picture shows as it is and this returns false.
  function shaderLook(target, tl, o) {
    var name = U.opt(o, "look", "shockwave"), def = LOOKS[name];
    var list = typeof target === "string" ? root.document.querySelectorAll(target) : target;
    var els = (list && typeof list.length === "number" && !list.tagName
      ? Array.prototype.slice.call(list) : [list]).map(function (x) {
      return x && x.el ? x.el : U.el(x);
    }).filter(Boolean);
    if (!def) {
      U.warn("unknown look \"" + name + "\", none drawn" + U.near(name, Object.keys(LOOKS)));
      return false;
    }
    var src = LOOK_HEAD + LOOK_LIB + def[1].join("\n") + LOOK_MAIN, ok = false;
    els.forEach(function (e, i) {
      var p = pictureOf(e);
      if (!drawable(e) || p === e || !p.parentNode) return;
      var sf = surface(p.parentNode, [p]);
      if (!sf || !claim(sf, "shaderLook " + name)) return;
      var prog = compile("look:" + name, src);
      if (!prog) return;
      ok = true;
      var k = strength(o, tl, def[0] === "hit"), seed = U.opt(o, "seed", 1) + i * 17;
      // A shot slides has hidden costs nothing: autoAlpha is already applied when this runs.
      FX.drawLoop(tl, function (t) {
        var v = k(t), off = e.style.visibility === "hidden" || e.style.opacity === "0";
        if (off || !(v[0] > 0.002 && drawLook(sf, prog, p, v, t, seed))) hide(sf);
      });
    });
    return ok;
  }

  // A shot's canvas holds one look: a second (shaderLook twice, or with depthParallax) drew
  // over the first and hid it by turns. The first one asked for keeps it.
  function claim(sf, what) {
    if (!sf.look) {
      sf.look = what;
      return true;
    }
    U.warn(what + " skipped: the shot already has " + sf.look + ", and a shot takes one look");
    return false;
  }

  function drawLook(sf, prog, p, v, t, seed) {
    var gl = G.gl;
    if (!natural(p) || lost()) return false;
    show(sf);
    begin(sf, prog);
    if (!texture(p, 0)) return false;
    var f = place(sf, p, null), L = function (n) {
      return loc(prog, n);
    };
    gl.uniform1i(L("u_img"), 0);
    gl.uniform4fv(L("u_box"), f.box);
    gl.uniform4fv(L("u_clip"), f.clip);
    gl.uniform2f(L("u_size"), sf.cv.width, sf.cv.height);
    gl.uniform1f(L("u_k"), v[0]);
    gl.uniform1f(L("u_since"), v[1]);
    gl.uniform1f(L("u_t"), t);
    gl.uniform1f(L("u_seed"), seed);
    gl.uniform1f(L("ratio"), sf.cv.width / sf.cv.height);
    return finish(sf);
  }

  // ---- depth parallax: a still picture as 2.5D, its depth map giving each pixel a layer

  // Parallax occlusion: the camera's offset moves each layer by (depth - focus), and a march
  // from the nearest layer to the farthest finds the first one the ray meets, so the near
  // things cover what is behind them instead of smearing across it. The depth map shares the
  // picture's box (the build made it from the same pixels), so one box serves both.
  var DEPTH_SRC = [
    "precision highp float;",
    "varying vec2 v_uv;",
    "uniform sampler2D u_img, u_dep;",
    "uniform vec4 u_box, u_clip;",
    "uniform vec2 u_size, u_off;",
    "uniform float u_zoom, u_focus, u_radial;",
    // A positive spread pulls the near layers' samples inward, so near things grow faster than
    // far ones, as they do when a camera moves in.
    "vec2 shift(vec2 q, float h) { return q + (h - u_focus) * (u_off - (q - 0.5) * u_radial); }",
    "void main() {",
    "  vec2 p = vec2(v_uv.x, 1.0 - v_uv.y) * u_size;",
    "  vec2 q = (p - u_box.xy) / u_box.zw;",
    "  if (p.x < u_clip.x || p.y < u_clip.y || p.x > u_clip.z || p.y > u_clip.w ||",
    "      q.x < 0.0 || q.y < 0.0 || q.x > 1.0 || q.y > 1.0) { gl_FragColor = vec4(0.0); return; }",
    "  q = (q - 0.5) / u_zoom + 0.5;",
    "  vec2 c = shift(q, 1.0), last = c;",
    "  float lastGap = texture2D(u_dep, c).r - 1.0;",
    "  for (int i = 1; i <= 32; i++) {",
    "    float h = 1.0 - float(i) / 32.0;",
    "    c = shift(q, h);",
    "    float gap = texture2D(u_dep, c).r - h;",
    "    if (gap >= 0.0) {",
    // Between the last layer the ray passed and this one, where the surface crossed.
    "      float w = gap / max(gap - lastGap, 1e-4);",
    "      c = mix(c, last, clamp(w, 0.0, 1.0));",
    "      break;",
    "    }",
    "    last = c; lastGap = gap;",
    "  }",
    "  gl_FragColor = vec4(texture2D(u_img, clamp(c, 0.0, 1.0)).rgb, 1.0);",
    "}",
  ].join("\n");

  // Each move is the camera at eased progress u: [offset x, offset y, radial spread, zoom],
  // the offsets in parts of the picture per unit of depth away from the focus.
  var MOVES = {
    dolly: function (u, a) { return [0, 0, 3 * a * u, 1 + 1.5 * a * u]; },
    pan: function (u, a) { return [a * (2 * u - 1), 0, 0, 1]; },
    rise: function (u, a) { return [0, a * (1 - 2 * u), 0, 1]; },
    orbit: function (u, a) {
      return [a * Math.cos(2 * Math.PI * u), 0.6 * a * Math.sin(2 * Math.PI * u), 0, 1];
    },
  };

  // The map the build made for a picture marked data-depth: the hidden img it added with the
  // same path, which the renderer has loaded with the page.
  function depthMap(p) {
    var path = p.getAttribute && p.getAttribute("data-depth");
    if (!path || !root.document) return null;
    var maps = root.document.querySelectorAll("img[data-depth-map]");
    for (var i = 0; i < maps.length; i++) {
      if (maps[i].getAttribute("data-depth-map") === path) return maps[i];
    }
    return null;
  }

  // Moves the camera through each target shot's picture in 2.5D. Targets are shots, like
  // shaderLook's, whose picture is marked data-depth (a data-shots list marked data-depth
  // marks all of its pictures); a slides list item moves over its own time on screen.
  // Without a depth map (the build could not make one) or WebGL, the shot plays flat and this
  // returns false. One canvas look per shot: a second look on the same shot is skipped.
  function depthParallax(target, tl, o) {
    var name = U.opt(o, "move", "dolly"), move = MOVES[name];
    var amt = U.opt(o, "amount", 0.04), focus = U.opt(o, "focus", 0.5), ok = false;
    var list = typeof target === "string" ? root.document.querySelectorAll(target) : target;
    var items = list && typeof list.length === "number" && !list.tagName
      ? Array.prototype.slice.call(list) : [list];
    if (!move) {
      U.warn("unknown move \"" + name + "\", none made" + U.near(name, Object.keys(MOVES)));
      return false;
    }
    // Overscale so the largest shift of any layer never reaches past the picture's edge: the
    // whole path's largest, so the zoom does not breathe as the camera moves.
    var reach = 0;
    for (var k = 0; k <= 32; k++) {
      var m = move(k / 32, amt);
      reach = Math.max(reach, Math.hypot(m[0], m[1]) + 0.71 * Math.abs(m[2]));
    }
    var s = reach * Math.max(focus, 1 - focus), guard = 1 / Math.max(1 - 2 * s, 0.2);
    items.forEach(function (it, i) {
      var e = it && it.el ? it.el : U.el(it), p = e && pictureOf(e);
      if (!e || p === e || p.tagName !== "IMG" || !p.parentNode) return;
      var map = depthMap(p);
      var sf = map && surface(p.parentNode, [p]);
      if (!sf || !claim(sf, "depthParallax")) return;
      var prog = compile("depth", DEPTH_SRC);
      if (!prog) return;
      ok = true;
      var given = it && it.el && typeof it.start === "number";
      var start = given ? it.start : U.opt(o, "start", 0);
      // Like slides' Ken Burns: a shot is on screen until the next one's cut has finished.
      var next = items[i + 1], over = next && typeof next.transition === "number"
        ? next.transition : 0;
      var dur = given ? it.dur + over : U.opt(o, "dur", null);
      FX.drawLoop(tl, function (t) {
        var span = dur || Math.max(tl.duration() - start, 0.001);
        var u = Math.min(Math.max((t - start) / span, 0), 1);
        u = 0.5 - 0.5 * Math.cos(Math.PI * u);
        var off = e.style.visibility === "hidden" || e.style.opacity === "0";
        if (off || !drawDepth(sf, prog, p, map, move(u, amt), guard, focus)) hide(sf);
      });
    });
    return ok;
  }

  function drawDepth(sf, prog, p, map, m, guard, focus) {
    var gl = G.gl;
    if (!natural(p) || !natural(map) || lost()) return false;
    show(sf);
    begin(sf, prog);
    if (!texture(p, 0) || !texture(map, 1)) return false;
    var f = place(sf, p, null), L = function (n) {
      return loc(prog, n);
    };
    gl.uniform1i(L("u_img"), 0);
    gl.uniform1i(L("u_dep"), 1);
    gl.uniform4fv(L("u_box"), f.box);
    gl.uniform4fv(L("u_clip"), f.clip);
    gl.uniform2f(L("u_size"), sf.cv.width, sf.cv.height);
    gl.uniform2f(L("u_off"), m[0], m[1]);
    gl.uniform1f(L("u_radial"), m[2]);
    gl.uniform1f(L("u_zoom"), guard * m[3]);
    gl.uniform1f(L("u_focus"), focus);
    return finish(sf);
  }

  // ---- the catalog (generated from gl-transitions.json; see the header)

  var GLT = {
    CrossWarp: { by: "Eke P\u00e9ter", ms: 40, types: {}, params: {},
      glsl: "vec4 transition(vec2 p) {\n  float x = progress;\n  x=smoothstep(.0,1.0,(x*2.0+p.x-1.0));\n  return mix(getFromColor((p-.5)*(1.-x)+.5), getToColor((p-.5)*x+.5), x);\n}" },
    Morph: { by: "paniq", ms: 54, types: {"strength":"float"}, params: {"strength":0.1},
      glsl: "uniform float strength;\nvec4 transition(vec2 p) {\n  vec4 ca = getFromColor(p);\n  vec4 cb = getToColor(p);\n  vec2 oa = (((ca.rg+ca.b)*0.5)*2.0-1.0);\n  vec2 ob = (((cb.rg+cb.b)*0.5)*2.0-1.0);\n  vec2 oc = mix(oa,ob,0.5)*strength;\n  float w0 = progress;\n  float w1 = 1.0-w0;\n  return mix(getFromColor(p+oc*w0), getToColor(p-oc*w1), progress);\n}" },
    LiquidFill: { by: "gre", ms: 58, types: {"direction":"vec2","amplitude":"float","waves":"float","highlight":"vec4","refraction":"float","bubbles":"float"}, params: {"direction":[0,1],"amplitude":0.06,"waves":1.5,"highlight":[1,1,1,0.8],"refraction":0.03,"bubbles":0.5},
      glsl: "uniform vec2 direction;\nuniform float amplitude;\nuniform float waves;\nuniform vec4 highlight;\nuniform float refraction;\nuniform float bubbles;\nconst float PI = 3.141592653589793;\nconst float AA = 0.0015;\nconst float LINE = 0.006;\nconst float CELL = 0.08;\nfloat hash (vec2 p) {\n  vec3 p3 = fract(vec3(p.xyx) * 0.1031);\n  p3 += dot(p3, p3.yzx + 33.33);\n  return fract((p3.x + p3.y) * p3.z);\n}\nfloat surface (float x, float t) {\n  float k = PI * max(waves, 0.01);\n  return 0.6 * sin(k * x + 0.5 * PI) * cos(2.0 * PI * 1.3 * t)\n       + 0.4 * sin(1.7 * k * x - 9.0 * t + 1.3);\n}\nvec4 transition (vec2 uv) {\n  vec4 a = getFromColor(uv);\n  vec2 dir = length(direction) > 0.0 ? normalize(direction) : vec2(0.0, 1.0);\n  vec2 across = vec2(-dir.y, dir.x);\n  vec2 p = (uv - 0.5) * vec2(ratio, 1.0);\n  float e = 0.5 * (abs(dir.x) * ratio + abs(dir.y));\n  float w = 0.5 * (abs(dir.y) * ratio + abs(dir.x));\n  float d = dot(p, dir);\n  float x = dot(p, across);\n  float t = progress;\n  float stir = sin(PI * t);\n  float amp = max(amplitude, 0.0) * (0.35 + 0.65 * stir);\n  float margin = max(amplitude, 0.0) + 2.0 * LINE + AA;\n  float mean = mix(-e - margin, e + margin, mix(t, t * t * (3.0 - 2.0 * t), 0.5));\n  float level = mean + amp * surface(x / w, t);\n  float depth = level - d;\n  float m = smoothstep(-AA, AA, depth);\n  float bend = refraction * stir * exp(-max(depth, 0.0) / 0.06);\n  vec2 offset = bend * (dir * sin(18.0 * x - 7.0 * t) + across * cos(13.0 * x + 5.0 * t));\n  vec4 b = getToColor(clamp(uv + offset / vec2(ratio, 1.0), 0.0, 1.0));\n  float glow = 0.0;\n  float rise = mean + 0.5 * t;\n  vec2 bq = vec2(x, d - rise) / CELL;\n  vec2 cell = floor(bq);\n  float hs = hash(cell + 7.1);\n  float r = (0.12 + 0.18 * hash(cell + 3.7)) * stir;\n  float px = AA / CELL;\n  if (hs < bubbles * 0.6 && r > px) {\n    vec2 c = cell + 0.5 + (0.42 - r - px) * (vec2(hash(cell + 1.3), hash(cell + 9.4)) * 2.0 - 1.0);\n    c.x += 0.08 * sin(6.0 * t + 6.28 * hs);\n    float dist = length(bq - c);\n    float rim = smoothstep(0.7 * r - px, 0.7 * r + px, dist) * (1.0 - smoothstep(r - px, r + px, dist));\n    float glint = 1.0 - smoothstep(0.25 * r - px, 0.25 * r + px, length(bq - c - 0.45 * r * vec2(-0.7, 0.7)));\n    glow = max(rim * 0.6, glint) * smoothstep(0.0, 0.05, depth) * stir;\n  }\n  float line = 1.0 - smoothstep(LINE - AA, LINE + AA, abs(depth - LINE));\n  line += 0.35 * stir * exp(-max(depth, 0.0) / 0.03) * m;\n  float light = highlight.a * clamp(max(line, glow), 0.0, 1.0) * (0.4 + 0.6 * stir);\n  b.rgb = mix(b.rgb, highlight.rgb, light);\n  vec4 c = mix(vec4(a.rgb * a.a, a.a), vec4(b.rgb * b.a, b.a), m);\n  return c.a > 0.0 ? vec4(c.rgb / c.a, c.a) : vec4(0.0);\n}" },
    InkBleed: { by: "gre", ms: 211, types: {"drops":"float","tendrils":"float","rim":"float","seed":"float"}, params: {"drops":4,"tendrils":0.7,"rim":0.5,"seed":3},
      glsl: "uniform float drops;\nuniform float tendrils;\nuniform float rim;\nuniform float seed;\nfloat hash (vec2 p) {\n  vec3 p3 = fract(vec3(p.xyx) * 0.1031);\n  p3 += dot(p3, p3.yzx + 33.33);\n  return fract((p3.x + p3.y) * p3.z);\n}\nfloat vnoise (vec2 p) {\n  vec2 i = floor(p);\n  vec2 f = fract(p);\n  f = f * f * (3.0 - 2.0 * f);\n  return mix(\n    mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),\n    mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x),\n    f.y\n  );\n}\nfloat fbm (vec2 p) {\n  float v = 0.0;\n  float a = 0.5;\n  for (int i = 0; i < 4; i++) {\n    v += a * vnoise(p);\n    p = mat2(1.6, 1.2, -1.2, 1.6) * p + 7.3;\n    a *= 0.5;\n  }\n  return v / 0.9375;\n}\nvec2 fold (vec2 p) {\n  return 1.0 - abs(1.0 - mod(p, 2.0));\n}\nvec4 transition (vec2 uv) {\n  float p = progress;\n  vec2 q = vec2(uv.x * ratio, uv.y);\n  vec2 o = vec2(seed * 3.1, seed * 1.7);\n  vec2 sq = q * 2.2 + o;\n  vec2 w1 = vec2(fbm(sq + vec2(0.0, 0.6 * p)), fbm(sq + vec2(5.2, 1.3) - vec2(0.5 * p, 0.0)));\n  vec2 w2 = vec2(fbm(sq + 3.0 * w1 + vec2(1.7, 9.2)), fbm(sq + 3.0 * w1 + vec2(8.3, 2.8)));\n  float swirl = fbm(sq * 0.8 + 2.5 * w2) - 0.5;\n  vec2 flow = w2 - 0.5;\n  float amp = 0.05 + 0.35 * tendrils;\n  float n = clamp(floor(drops + 0.5), 1.0, 8.0);\n  float rimW = 0.1;\n  float feather = 0.05;\n  float margin = 1.2 * amp + rimW + 0.08;\n  float f = -1e3;\n  float fs = -1e3;\n  for (int i = 0; i < 8; i++) {\n    float fi = float(i);\n    if (fi < n) {\n      vec2 hs = vec2(fi * 7.13 + seed, fi * 3.71 - seed);\n      vec2 c = vec2(mix(0.15, 0.85, hash(hs)) * ratio, mix(0.15, 0.85, hash(hs + 19.7)));\n      float start = 0.2 * fi / n;\n      float s = clamp((p - start) / (1.0 - start), 0.0, 1.0);\n      vec2 m = max(c, vec2(ratio, 1.0) - c);\n      float far = length(m) + margin;\n      float s3 = s * s * s;\n      float r = (far + 0.02) * s * (0.35 + 0.65 * s3 * s3) - 0.02;\n      float reach = amp * min(1.0, max(r, 0.0) * 5.0);\n      float g = r - length(q - c + 1.3 * reach * flow) + reach * 0.9 * swirl;\n      f = max(f, g);\n      fs = max(fs, g - 0.15 * (1.0 - min(1.0, s * 12.0)));\n    }\n  }\n  float aa = 0.003;\n  float inside = smoothstep(-aa, aa, f);\n  float wisp = 1.0 - smoothstep(0.0, 0.08, abs(fbm(sq * 2.0 + 5.0 * w2) - 0.5));\n  float soft = smoothstep(-feather, 0.0, fs) * (0.35 + 0.4 * wisp);\n  float haze = 0.35 * wisp * (1.0 - smoothstep(0.0, 0.1, -fs));\n  float cover = max(inside, max(soft, haze));\n  float edge = 1.0 - smoothstep(0.0, rimW, f);\n  vec4 to = getToColor(fold(uv - 0.015 * edge * flow / vec2(ratio, 1.0)));\n  to.rgb = mix(to.rgb, to.rgb * to.rgb * 0.7, rim * edge);\n  return mix(getFromColor(uv), to, cover);\n}" },
    BurnThrough: { by: "liubailin2020@gmail.com", ms: 54, types: {"burnColor":"vec3"}, params: {"burnColor":[1,0.5,0]},
      glsl: "uniform vec3 burnColor;\nfloat random (in vec2 st) {\n    return fract(sin(dot(st.xy,\n                         vec2(12.9898,78.233)))*\n        43758.5453123);\n}\nfloat noise (in vec2 st) {\n    vec2 i = floor(st);\n    vec2 f = fract(st);\n    float a = random(i);\n    float b = random(i + vec2(1.0, 0.0));\n    float c = random(i + vec2(0.0, 1.0));\n    float d = random(i + vec2(1.0, 1.0));\n    vec2 u = f * f * (3.0 - 2.0 * f);\n    return mix(a, b, u.x) +\n            (c - a)* u.y * (1.0 - u.x) +\n            (d - b) * u.x * u.y;\n}\n#define OCTAVES 4\nfloat fbm (in vec2 st) {\n    float value = 0.0;\n    float amplitude = .5;\n    for (int i = 0; i < OCTAVES; i++) {\n        value += amplitude * noise(st);\n        st *= 2.;\n        amplitude *= .5;\n    }\n    return value;\n}\nvec4 transition (vec2 uv) {\n    vec4 from = getFromColor(uv);\n    vec4 to = getToColor(uv);\n    float n = fbm(uv * 4.);\n    float e = progress * 1.05 - 0.05;\n    float l = smoothstep(e, e + 0.05, n);\n    float edge = (1.0 - l) * l * 5.0;\n    return mix(to, from, l) + vec4(burnColor, 0.0) * edge;\n}" },
    PerlinDissolve: { by: "Rich Harris", ms: 43, types: {"scale":"float","smoothness":"float","seed":"float"}, params: {"scale":4,"smoothness":0.01,"seed":12.9898},
      glsl: "uniform float scale;\nuniform float smoothness;\nuniform float seed;\nfloat random(vec2 co)\n{\n    float a = seed;\n    float b = 78.233;\n    float c = 43758.5453;\n    float dt= dot(co.xy ,vec2(a,b));\n    float sn= mod(dt,3.14);\n    return fract(sin(sn) * c);\n}\nfloat noise (in vec2 st) {\n    vec2 i = floor(st);\n    vec2 f = fract(st);\n    float a = random(i);\n    float b = random(i + vec2(1.0, 0.0));\n    float c = random(i + vec2(0.0, 1.0));\n    float d = random(i + vec2(1.0, 1.0));\n    vec2 u = f*f*(3.0-2.0*f);\n    return mix(a, b, u.x) +\n            (c - a)* u.y * (1.0 - u.x) +\n            (d - b) * u.x * u.y;\n}\nvec4 transition (vec2 uv) {\n  vec4 from = getFromColor(uv);\n  vec4 to = getToColor(uv);\n  float n = noise(uv * scale);\n  float p = mix(-smoothness, 1.0 + smoothness, progress);\n  float lower = p - smoothness;\n  float higher = p + smoothness;\n  float q = smoothstep(lower, higher, n);\n  return mix(\n    from,\n    to,\n    1.0 - q\n  );\n}" },
    LuminanceMelt: { by: "0gust1", ms: 57, types: {"direction":"bool","l_threshold":"float","above":"bool"}, params: {"direction":1,"l_threshold":0.8,"above":0},
      glsl: "uniform bool direction;\nuniform float l_threshold;\nuniform bool above;\nfloat rand(vec2 co){\n  return fract(sin(dot(co.xy ,vec2(12.9898,78.233))) * 43758.5453);\n}\nvec3 mod289(vec3 x) {\n  return x - floor(x * (1.0 / 289.0)) * 289.0;\n}\nvec2 mod289(vec2 x) {\n  return x - floor(x * (1.0 / 289.0)) * 289.0;\n}\nvec3 permute(vec3 x) {\n  return mod289(((x*34.0)+1.0)*x);\n}\nfloat snoise(vec2 v)\n  {\n  const vec4 C = vec4(0.211324865405187,\n                      0.366025403784439,\n                     -0.577350269189626,\n                      0.024390243902439);\n  vec2 i  = floor(v + dot(v, C.yy) );\n  vec2 x0 = v -   i + dot(i, C.xx);\n  vec2 i1;\n  i1 = (x0.x > x0.y) ? vec2(1.0, 0.0) : vec2(0.0, 1.0);\n  vec4 x12 = x0.xyxy + C.xxzz;\n  x12.xy -= i1;\n  i = mod289(i);\n  vec3 p = permute( permute( i.y + vec3(0.0, i1.y, 1.0 ))\n\t\t+ i.x + vec3(0.0, i1.x, 1.0 ));\n  vec3 m = max(0.5 - vec3(dot(x0,x0), dot(x12.xy,x12.xy), dot(x12.zw,x12.zw)), 0.0);\n  m = m*m ;\n  m = m*m ;\n  vec3 x = 2.0 * fract(p * C.www) - 1.0;\n  vec3 h = abs(x) - 0.5;\n  vec3 ox = floor(x + 0.5);\n  vec3 a0 = x - ox;\n  m *= 1.79284291400159 - 0.85373472095314 * ( a0*a0 + h*h );\n  vec3 g;\n  g.x  = a0.x  * x0.x  + h.x  * x0.y;\n  g.yz = a0.yz * x12.xz + h.yz * x12.yw;\n  return 130.0 * dot(m, g);\n}\nfloat luminance(vec4 color){\n  return color.r*0.299+color.g*0.587+color.b*0.114;\n}\nvec4 transition(vec2 uv) {\n  vec2 center = vec2(1.0, direction);\n  vec2 p = uv.xy / vec2(1.0).xy;\n  {\n    float x = progress;\n    float dist = distance(center, p)- progress*exp(snoise(vec2(p.x, 0.0)));\n    float r = x - rand(vec2(p.x, 0.1));\n    float m;\n    if(above){\n     m = dist <= r && luminance(getFromColor(p))>l_threshold ? 1.0 : (progress*progress*progress);\n    }\n    else{\n     m = dist <= r && luminance(getFromColor(p))<l_threshold ? 1.0 : (progress*progress*progress);\n    }\n    return mix(getFromColor(p), getToColor(p), m);\n  }\n}" },
    GlitchDisplace: { by: "Matt DesLauriers", ms: 86, types: {}, params: {},
      glsl: "float random(vec2 co)\n{\n    float a = 12.9898;\n    float b = 78.233;\n    float c = 43758.5453;\n    float dt= dot(co.xy ,vec2(a,b));\n    float sn= mod(dt,3.14);\n    return fract(sin(sn) * c);\n}\nfloat voronoi( in vec2 x ) {\n    vec2 p = floor( x );\n    vec2 f = fract( x );\n    float res = 8.0;\n    for( float j=-1.; j<=1.; j++ )\n    for( float i=-1.; i<=1.; i++ ) {\n        vec2  b = vec2( i, j );\n        vec2  r = b - f + random( p + b );\n        float d = dot( r, r );\n        res = min( res, d );\n    }\n    return sqrt( res );\n}\nvec2 displace(vec4 tex, vec2 texCoord, float dotDepth, float textureDepth, float strength) {\n    float b = voronoi(.003 * texCoord + 2.0);\n    float g = voronoi(0.2 * texCoord);\n    float r = voronoi(texCoord - 1.0);\n    vec4 dt = tex * 1.0;\n    vec4 dis = dt * dotDepth + 1.0 - tex * textureDepth;\n    dis.x = dis.x - 1.0 + textureDepth*dotDepth;\n    dis.y = dis.y - 1.0 + textureDepth*dotDepth;\n    dis.x *= strength;\n    dis.y *= strength;\n    vec2 res_uv = texCoord ;\n    res_uv.x = res_uv.x + dis.x - 0.0;\n    res_uv.y = res_uv.y + dis.y;\n    return res_uv;\n}\nfloat ease1(float t) {\n  return t == 0.0 || t == 1.0\n    ? t\n    : t < 0.5\n      ? +0.5 * pow(2.0, (20.0 * t) - 10.0)\n      : -0.5 * pow(2.0, 10.0 - (t * 20.0)) + 1.0;\n}\nfloat ease2(float t) {\n  return t == 1.0 ? t : 1.0 - pow(2.0, -10.0 * t);\n}\nvec4 transition(vec2 uv) {\n  vec2 p = uv.xy / vec2(1.0).xy;\n  vec4 color1 = getFromColor(p);\n  vec4 color2 = getToColor(p);\n  vec2 disp = displace(color1, p, 0.33, 0.7, 1.0-ease1(progress));\n  vec2 disp2 = displace(color2, p, 0.33, 0.5, ease2(progress));\n  vec4 dColor1 = getToColor(disp);\n  vec4 dColor2 = getFromColor(disp2);\n  float val = ease1(progress);\n  vec3 gray = vec3(dot(min(dColor2, dColor1).rgb, vec3(0.299, 0.587, 0.114)));\n  dColor2 = vec4(gray * 2.0, dColor2.a);\n  color1 = mix(color1, dColor2, smoothstep(0.0, 0.5, progress));\n  color2 = mix(color2, dColor1, smoothstep(1.0, 0.5, progress));\n  return mix(color1, color2, val);\n}" },
    GlitchMemories: { by: "Gunnar Roth", ms: 68, types: {}, params: {},
      glsl: "vec4 transition(vec2 p) {\n  vec2 block = floor(p.xy / vec2(16));\n  vec2 uv_noise = block / vec2(64);\n  uv_noise += floor(vec2(progress) * vec2(1200.0, 3500.0)) / vec2(64);\n  vec2 dist = (fract(uv_noise) - 0.5) * 0.3 * (1.0 - progress) * smoothstep(0.0, 0.05, progress);\n  vec2 red = p + dist * 0.2;\n  vec2 green = p + dist * .3;\n  vec2 blue = p + dist * .5;\n  vec4 center = mix(getFromColor(green), getToColor(green), progress);\n  return vec4(mix(getFromColor(red), getToColor(red), progress).r, center.g, mix(getFromColor(blue), getToColor(blue), progress).b, center.a);\n}" },
    StripDatamoshGlitch: { by: "bread", ms: 230, types: {"strength":"float","horizontalBars":"float","verticalSlits":"float","tear":"float","chroma":"float","residue":"float","noiseAmount":"float","scanAmount":"float","flashAmount":"float"}, params: {"strength":1,"horizontalBars":42,"verticalSlits":18,"tear":0.18,"chroma":0.032,"residue":0.62,"noiseAmount":0.16,"scanAmount":0.13,"flashAmount":0.2},
      glsl: "uniform float strength;\nuniform float horizontalBars;\nuniform float verticalSlits;\nuniform float tear;\nuniform float chroma;\nuniform float residue;\nuniform float noiseAmount;\nuniform float scanAmount;\nuniform float flashAmount;\nconst float PI = 3.141592653589793;\nfloat hash(float n) {\n  return fract(sin(n) * 43758.5453123);\n}\nfloat hash(vec2 p) {\n  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);\n}\nfloat sat(float v) {\n  return clamp(v, 0.0, 1.0);\n}\nfloat burst() {\n  return pow(max(0.0, sin(progress * PI)), 0.42) * strength;\n}\nvec2 safeUv(vec2 uv) {\n  return clamp(uv, vec2(0.0), vec2(1.0));\n}\nfloat stripeY(vec2 uv, float density, float seed, float minWidth, float maxWidth) {\n  float y = uv.y * density + seed * 0.137;\n  float id = floor(y);\n  float f = fract(y);\n  float c = hash(vec2(id, seed));\n  float w = mix(minWidth, maxWidth, hash(vec2(id + 9.17, seed + 2.31)));\n  return 1.0 - smoothstep(w, w + 0.018, abs(f - c));\n}\nfloat stripeX(vec2 uv, float density, float seed, float minWidth, float maxWidth) {\n  float x = uv.x * density + seed * 0.091;\n  float id = floor(x);\n  float f = fract(x);\n  float c = hash(vec2(id, seed + 41.0));\n  float w = mix(minWidth, maxWidth, hash(vec2(id + 4.7, seed + 8.9)));\n  return 1.0 - smoothstep(w, w + 0.012, abs(f - c));\n}\nfloat brokenGate(vec2 uv, float row, float rnd, float frame) {\n  float segs = mix(1.0, 9.0, hash(vec2(row, frame + 44.0)));\n  float seg = floor(uv.x * segs);\n  return step(0.16, hash(vec2(seg, row + frame * 3.0 + rnd)));\n}\nfloat horizontalMask(vec2 uv, float frame) {\n  float r1 = floor((uv.y + hash(frame) * 0.031) * horizontalBars * 0.38);\n  float r2 = floor((uv.y + hash(frame + 2.0) * 0.013) * horizontalBars);\n  float r3 = floor((uv.y + hash(frame + 7.0) * 0.006) * horizontalBars * 3.4);\n  float thick = stripeY(uv, horizontalBars * 0.38, frame + 1.0, 0.035, 0.22);\n  float mid   = stripeY(uv, horizontalBars,        frame + 4.0, 0.014, 0.11);\n  float hair  = stripeY(uv, horizontalBars * 3.4,  frame + 9.0, 0.004, 0.035);\n  thick *= step(0.42, hash(vec2(r1, frame + 10.0)));\n  mid   *= step(0.48, hash(vec2(r2, frame + 20.0)));\n  hair  *= step(0.62, hash(vec2(r3, frame + 30.0)));\n  thick *= brokenGate(uv, r1, hash(vec2(r1, frame)), frame);\n  mid   *= brokenGate(uv, r2, hash(vec2(r2, frame)), frame + 3.0);\n  return sat(max(thick, max(mid, hair)));\n}\nfloat verticalMask(vec2 uv, float frame) {\n  float col = floor((uv.x + hash(frame + 12.0) * 0.017) * verticalSlits);\n  float slit = stripeX(uv, verticalSlits, frame + 13.0, 0.01, 0.075);\n  slit *= step(0.66, hash(vec2(col, frame + 19.0)));\n  return sat(slit);\n}\nvec4 chromaFrom(vec2 uv, vec2 s) {\n  uv = safeUv(uv);\n  vec4 center = getFromColor(uv);\n  return vec4(\n    getFromColor(safeUv(uv + s)).r,\n    center.g,\n    getFromColor(safeUv(uv - s)).b,\n    center.a\n  );\n}\nvec4 chromaTo(vec2 uv, vec2 s) {\n  uv = safeUv(uv);\n  vec4 center = getToColor(uv);\n  return vec4(\n    getToColor(safeUv(uv - s)).r,\n    center.g,\n    getToColor(safeUv(uv + s)).b,\n    center.a\n  );\n}\nvec2 distortUv(vec2 uv, float dir, float b, float h, float v, float frame) {\n  float row = floor(uv.y * horizontalBars);\n  float col = floor(uv.x * verticalSlits);\n  float rowRnd = hash(vec2(row, frame));\n  float colRnd = hash(vec2(col, frame + 27.0));\n  float xTear = (rowRnd - 0.5) * 2.0 * tear * b * h;\n  xTear += sin(uv.y * 120.0 + progress * 95.0) * 0.006 * b;\n  float yDrag = (colRnd - 0.5) * 0.13 * b * v;\n  float micro = (hash(vec2(row, col + frame)) - 0.5) * 0.018 * b * max(h, v);\n  return uv + vec2(xTear * dir + micro, yDrag);\n}\nvec4 transition(vec2 uv) {\n  float b = burst();\n  float frame = floor(progress * 30.0);\n  float h = horizontalMask(uv, frame);\n  float v = verticalMask(uv, frame);\n  float glitch = sat(max(h, v * 0.75));\n  float row = floor(uv.y * horizontalBars);\n  float rowRnd = hash(vec2(row, frame + 5.0));\n  float bandDelay = (rowRnd - 0.5) * 0.30 * h;\n  float reveal = smoothstep(0.18, 0.84, progress + bandDelay);\n  vec2 split = vec2(chroma * b * (1.0 + 1.7 * glitch), chroma * 0.22 * b * v);\n  vec2 fromUv = distortUv(uv,  1.0, b, h, v, frame);\n  vec2 toUv   = distortUv(uv, -1.0, b, h, v, frame);\n  vec4 color = mix(\n    chromaFrom(fromUv, split),\n    chromaTo(toUv, split),\n    reveal\n  );\n  vec2 smearUv = uv;\n  smearUv.x += (rowRnd - 0.5) * 0.46 * b * h;\n  smearUv.y += (hash(vec2(row, frame + 31.0)) - 0.5) * 0.045 * b * h;\n  float sliceReveal = smoothstep(0.28, 0.78, progress + (rowRnd - 0.5) * 0.22);\n  vec4 sliceColor = mix(\n    chromaFrom(smearUv, split * 1.65),\n    chromaTo(smearUv - vec2((rowRnd - 0.5) * 0.18 * b, 0.0), split * 1.65),\n    sliceReveal\n  );\n  color = mix(color, sliceColor, h * b * residue);\n  float hairLine = stripeY(uv, 190.0, frame + 55.0, 0.002, 0.012);\n  hairLine *= step(0.70, hash(vec2(floor(uv.y * 190.0), frame + 56.0)));\n  color.rgb += vec3(0.72, 0.90, 1.0) * hairLine * b * 0.28;\n  float scan = 0.5 + 0.5 * sin(uv.y * 980.0 + progress * 130.0);\n  color.rgb *= 1.0 - scanAmount * b * scan;\n  vec2 nCell = floor(uv * vec2(360.0 * ratio, 210.0));\n  float n = hash(nCell + vec2(frame * 7.0, frame * 13.0));\n  color.rgb += (n - 0.5) * noiseAmount * b * (0.55 + glitch);\n  float luma = dot(color.rgb, vec3(0.299, 0.587, 0.114));\n  color.rgb = mix(color.rgb, vec3(luma), 0.18 * b * glitch);\n  float strobe = step(0.78, hash(vec2(frame, 3.14))) * pow(b, 1.65);\n  color.rgb += vec3(strobe * flashAmount);\n  return vec4(clamp(color.rgb, vec3(0.0), vec3(1.0)), color.a);\n}" },
    VhsTracking: { by: "gre", ms: 138, types: {"bands":"int","noise":"float","bleed":"float","wobble":"float"}, params: {"bands":3,"noise":0.6,"bleed":0.5,"wobble":0.5},
      glsl: "uniform int bands;\nuniform float noise;\nuniform float bleed;\nuniform float wobble;\nconst float LINES = 220.0;\nconst float FRAMES = 40.0;\nconst float BAND = 0.11;\nconst float STRIP = 0.06;\nconst int TAPS = 6;\nfloat hash12(vec2 v) {\n  vec3 v3 = fract(vec3(v.xyx) * 0.1031);\n  v3 += dot(v3, v3.yzx + 33.33);\n  return fract((v3.x + v3.y) * v3.z);\n}\nvec2 mirror(vec2 v) {\n  return 1.0 - abs(1.0 - mod(v, 2.0));\n}\nvec4 tape(vec2 p, bool fresh) {\n  p = mirror(p);\n  vec4 c = fresh ? getToColor(p) : getFromColor(p);\n  return vec4(c.rgb * c.a, c.a);\n}\nfloat luma(vec3 c) {\n  return dot(c, vec3(0.299, 0.587, 0.114));\n}\nfloat bandDensity(float y, float c, float w, float jitter) {\n  float d = abs(y - c) / w + 0.35 * jitter;\n  return 1.0 - smoothstep(0.0, 1.0, d);\n}\nvec4 transition(vec2 uv) {\n  float h = clamp(2.5 * (1.0 - abs(2.0 * progress - 1.0)), 0.0, 1.0);\n  float env = h * h * (3.0 - 2.0 * h);\n  float f = clamp(1.0 - abs(progress - 0.5) / 0.04, 0.0, 1.0);\n  float flash = f * f * (3.0 - 2.0 * f);\n  float frame = floor(progress * FRAMES);\n  float line = floor(uv.y * LINES);\n  float jitter = hash12(vec2(line, frame + 7.0)) - 0.5;\n  float c0 = mix(1.0 + 1.2 * BAND, -1.2 * BAND, progress);\n  bool fresh = uv.y > c0 + 0.8 * BAND * jitter;\n  float dens = bandDensity(uv.y, c0, BAND, jitter);\n  float tear = 1.0 - smoothstep(0.0, 1.0, abs(uv.y - c0) / (2.5 * BAND));\n  for (int i = 1; i < 4; i++) {\n    if (i < bands) {\n      float k = float(i);\n      float w = BAND * (0.35 + 0.2 * hash12(vec2(k, 3.0)));\n      float speed = 1.3 + 0.9 * k;\n      float cy = -w + (1.0 + 2.0 * w) * fract(hash12(vec2(k, 5.0)) - speed * progress);\n      dens = max(dens, 0.6 * bandDensity(uv.y, cy, w, jitter));\n      tear = max(tear, 0.5 * (1.0 - smoothstep(0.0, 1.0, abs(uv.y - cy) / (2.5 * w))));\n    }\n  }\n  dens *= env;\n  tear *= env;\n  float rowTear = hash12(vec2(floor(uv.y * LINES * 0.5), frame + 31.0)) - 0.5;\n  float dx = wobble * env * (0.006 * sin(uv.y * 7.0 + progress * 23.0) + 0.004 * jitter);\n  dx += (0.3 + 0.7 * noise) * tear * 0.18 * rowTear;\n  float strip = env * (1.0 - smoothstep(0.0, STRIP, uv.y));\n  dx += strip * (0.03 + 0.06 * (1.0 - uv.y / STRIP)) * (0.6 + 0.8 * hash12(vec2(frame, 41.0)));\n  vec2 q = vec2(uv.x + dx, uv.y);\n  vec4 c = tape(q, fresh);\n  if (c.a <= 0.0) return vec4(0.0);\n  float len = bleed * (0.02 + 0.05 * dens) * env;\n  vec4 avg = c;\n  if (len > 0.0) {\n    avg = vec4(0.0);\n    for (int i = 0; i < TAPS; i++) {\n      float u = (float(i) + 0.5) / float(TAPS);\n      avg += tape(q - vec2(len * (0.4 + u), 0.0), fresh);\n    }\n    avg /= float(TAPS);\n  }\n  vec3 chroma = (avg.rgb - luma(avg.rgb)) / max(avg.a, 1e-5);\n  vec3 rgb = luma(c.rgb) + chroma * c.a;\n  rgb = mix(rgb, vec3(luma(rgb)), 0.6 * dens);\n  vec2 cell = vec2(floor(uv.x * LINES * 0.3 * ratio + 40.0 * jitter), line);\n  float n = hash12(cell + frame * vec2(37.0, 17.0));\n  float amount = clamp(noise * max(1.3 * dens, 0.8 * strip) + 0.35 * flash, 0.0, 1.0);\n  float snow = amount > 0.0 ? smoothstep(1.0 - amount, 1.0 - 0.6 * amount, n) : 0.0;\n  snow *= 0.55 + 0.45 * hash12(cell.yx + frame);\n  float g = hash12(vec2(floor(uv.x * LINES * ratio), line) + frame * vec2(13.0, 29.0));\n  snow = max(snow, amount > 0.0 ? 0.7 * smoothstep(1.0 - 0.4 * amount, 1.0, g) : 0.0);\n  float dark = g < 0.1 * amount ? min(10.0 * amount, 1.0) : 0.0;\n  float group = floor(uv.y * LINES / 3.0);\n  float drop = step(1.0 - 0.15 * flash, hash12(vec2(group, floor(uv.x * 6.0 + 5.0 * hash12(vec2(group, frame))) + frame * 7.0)));\n  rgb *= 1.0 - 0.5 * dark;\n  snow *= min(10.0 * amount, 1.0);\n  rgb += (clamp(snow + drop + 0.12 * flash, 0.0, 1.0)) * (c.a - rgb);\n  return vec4(clamp(rgb / c.a, 0.0, 1.0), c.a);\n}" },
    TvStatic: { by: "Brandon Anzaldi", ms: 33, types: {"offset":"float"}, params: {"offset":0.05},
      glsl: "uniform float offset;\nhighp float noise(vec2 co)\n{\n    highp float a = 12.9898;\n    highp float b = 78.233;\n    highp float c = 43758.5453;\n    highp float dt= dot(co.xy * progress, vec2(a, b));\n    highp float sn= mod(dt,3.14);\n    return fract(sin(sn) * c);\n}\nvec4 transition(vec2 p) {\n  if (progress < offset) {\n    return getFromColor(p);\n  } else if (progress > (1.0 - offset)) {\n    return getToColor(p);\n  } else {\n    return vec4(vec3(noise(p)), max(getFromColor(p).a, getToColor(p).a));\n  }\n}" },
    ImpactFrames: { by: "gre", ms: 210, types: {"ink":"vec4","paper":"vec4","accent":"vec4","threshold":"float","scratches":"float","zoom":"float"}, params: {"ink":[0.04,0.03,0.07,1],"paper":[0.98,0.97,0.94,1],"accent":[0.95,0.1,0.16,1],"threshold":0.5,"scratches":1,"zoom":0.28},
      glsl: "uniform vec4 ink;\nuniform vec4 paper;\nuniform vec4 accent;\nuniform float threshold;\nuniform float scratches;\nuniform float zoom;\nconst float TAU = 6.2831853;\nconst int TAPS = 12;\nfloat hash(float n) {\n  n = fract(n * 0.1031);\n  n *= n + 33.33;\n  n *= n + n;\n  return fract(n);\n}\nfloat lum(vec3 c) {\n  return dot(c, vec3(0.299, 0.587, 0.114));\n}\nvec2 mirror(vec2 v) {\n  return 1.0 - abs(1.0 - mod(v, 2.0));\n}\nfloat strand(float a, float n, float seed) {\n  float x = fract(a) * n;\n  float i = floor(x);\n  float lo = hash(mod(i, n) + seed);\n  float hi = hash(mod(i + 1.0, n) + seed);\n  return mix(lo, hi, smoothstep(0.3, 0.7, x - i));\n}\nfloat fine(float r, float n) {\n  return smoothstep(0.004, 0.016, TAU * r / n);\n}\nfloat jag(float a, float r) {\n  float spike = strand(a, 23.0, 23.0);\n  return 0.75 + 0.6 * spike * spike\n    + mix(0.15, 0.35 * strand(a, 53.0, 5.0), fine(r, 53.0))\n    + mix(0.12, 0.3 * strand(a, 190.0, 11.0), fine(r, 190.0));\n}\nfloat star(float r, float R, float j, float slope) {\n  float d = (R * j - r) / sqrt(1.0 + R * R * slope * slope);\n  return smoothstep(-0.0015, 0.0015, d) * smoothstep(0.0, 0.004, R);\n}\nfloat localLum(vec2 q, vec2 k, bool incoming) {\n  vec2 s = vec2(0.0);\n  for (int i = 0; i < TAPS; i++) {\n    float t = 2.39996 * float(i);\n    vec2 o = 0.16 * sqrt((float(i) + 0.5) / float(TAPS)) * vec2(cos(t), sin(t));\n    vec2 st = mirror((q + o) / k + 0.5);\n    vec4 c = incoming ? getToColor(st) : getFromColor(st);\n    s += vec2(lum(c.rgb), 1.0) * c.a;\n  }\n  return s.x / max(s.y, 1e-4);\n}\nvec4 drawing(vec4 c, float around, float rough, vec4 dark, vec4 light) {\n  float t = mix(threshold, around, 0.35);\n  float x = smoothstep(t - 0.02, t + 0.02, lum(c.rgb) + 0.8 * rough);\n  return vec4(mix(mix(c.rgb, dark.rgb, dark.a), mix(c.rgb, light.rgb, light.a), x), c.a);\n}\nfloat scratch(float a, float r) {\n  float seed = 257.0 * floor(progress * 12.0 + 0.5);\n  float ray = 0.45 * strand(a, 240.0, seed) + 0.35 * strand(a, 97.0, seed + 7.0) + 0.2 * strand(a, 31.0, seed + 3.0);\n  return scratches * (ray - 0.5) * smoothstep(0.1, 0.7, r);\n}\nvec4 transition(vec2 uv) {\n  vec2 k = vec2(ratio, 1.0);\n  vec2 p = (uv - 0.5) * k;\n  float R = 0.5 * length(k);\n  float r = length(p);\n  float a = atan(p.y, p.x + 1e-6) / TAU;\n  float reach = 1.5 * R;\n  float j = jag(a, r);\n  float da = 0.0006 / (r + 0.01);\n  float slope = (jag(a + da, r) - j) / (TAU * 0.0006);\n  float inked = 1.0 - star(r, reach * (1.0 - smoothstep(0.0, 0.28, progress)), j, slope);\n  float swap = star(r, reach * smoothstep(0.41, 0.6, progress), j, slope);\n  float color = star(r, reach * smoothstep(0.62, 0.95, progress), j, slope);\n  float rough = (inked > 0.0 && swap < 1.0) || (swap > 0.0 && color < 1.0) ? scratch(a, r / R) : 0.0;\n  vec4 A = vec4(0.0);\n  vec4 B = vec4(0.0);\n  if (swap < 1.0) {\n    vec2 q = p * (1.0 - zoom * smoothstep(0.0, 0.5, progress));\n    A = getFromColor(mirror(q / k + 0.5));\n    if (inked > 0.0) A = mix(A, drawing(A, localLum(q, k, false), rough, ink, paper), inked);\n  }\n  if (swap > 0.0) {\n    vec2 q = p * (1.0 - zoom * (1.0 - smoothstep(0.4, 1.0, progress)));\n    B = getToColor(mirror(q / k + 0.5));\n    if (color < 1.0) B = mix(drawing(B, localLum(q, k, true), rough, accent, paper), B, color);\n  }\n  vec4 col = mix(vec4(A.rgb * A.a, A.a), vec4(B.rgb * B.a, B.a), swap);\n  return col.a > 0.0 ? vec4(col.rgb / col.a, col.a) : vec4(0.0);\n}" },
    LensFlare: { by: "gre", ms: 220, types: {"angle":"float","height":"float","intensity":"float","color":"vec3"}, params: {"angle":-12,"height":0.18,"intensity":1,"color":[0.35,0.6,1]},
      glsl: "uniform float angle;\nuniform float height;\nuniform float intensity;\nuniform vec3 color;\nconst int BLOOM_TAPS = 12;\nconst int GHOSTS = 6;\nvec2 mirror(vec2 v) {\n  return 1.0 - abs(1.0 - mod(v, 2.0));\n}\nvec4 premultiplied(vec4 c) {\n  return vec4(c.rgb * c.a, c.a);\n}\nvec4 frame(vec2 st, float m) {\n  if (m <= 0.0) return premultiplied(getFromColor(st));\n  if (m >= 1.0) return premultiplied(getToColor(st));\n  return mix(premultiplied(getFromColor(st)), premultiplied(getToColor(st)), m);\n}\nvec3 highlight(vec4 c) {\n  float lum = dot(c.rgb, vec3(0.2126, 0.7152, 0.0722));\n  return c.rgb * smoothstep(0.55, 0.95, lum);\n}\nvec4 transition(vec2 uv) {\n  float p = progress;\n  float env = 4.0 * p * (1.0 - p);\n  float peak = pow(env, 24.0);\n  vec2 aspect = vec2(ratio, 1.0);\n  vec2 q = (uv - 0.5) * aspect;\n  float r = radians(angle);\n  vec2 dir = vec2(cos(r), -sin(r));\n  vec2 normal = vec2(-dir.y, dir.x);\n  float t = p - 0.5;\n  float travel = 0.5 * (abs(dir.x) * ratio + abs(dir.y)) + 0.3;\n  float along = travel * (2.0 * t) * (0.55 + 1.8 * t * t);\n  vec2 src = dir * along + normal * height;\n  vec2 d = q - src;\n  float dist = length(d);\n  float k = intensity * env;\n  float cut = mix(0.2, 0.06, clamp(intensity, 0.0, 1.0));\n  float s = clamp((p - 0.5 + cut) / (2.0 * cut), 0.0, 1.0);\n  float soft = 0.3;\n  float reach = 0.5 * length(aspect) + length(src) + soft;\n  float front = s * (reach + soft);\n  float m = smoothstep(front, front - soft, dist);\n  vec4 base = frame(uv, m);\n  float ax = abs(d.x);\n  float ay = abs(d.y);\n  float thin = exp(-ay * 140.0) * exp(-ax * 0.7);\n  float wide = exp(-ay * 30.0) * exp(-ax * 1.6);\n  vec3 tint = color;\n  vec3 streak = (thin * mix(vec3(1.0), tint, smoothstep(0.0, 0.3, ax)) + 0.5 * wide * tint) * 3.0;\n  vec3 core = vec3(1.0, 0.97, 0.92) * exp(-dist * dist * 600.0) * 3.0 + mix(vec3(1.0), tint, 0.5) * exp(-dist * 7.0) * 0.6;\n  vec3 ghosts = vec3(0.0);\n  for (int i = 0; i < GHOSTS; i++) {\n    float fi = float(i);\n    float f = -0.45 + 0.42 * fi + 0.08 * sin(fi * 2.3);\n    vec2 g = -src * f;\n    float size = 0.025 + 0.06 * fract(fi * 0.618 + 0.2);\n    float gd = length(q - g) / size;\n    float disc = smoothstep(1.0, 0.8, gd) * (0.35 + 0.65 * smoothstep(0.4, 0.95, gd));\n    vec3 hue = mix(tint, vec3(1.0, 0.65, 0.35), fract(fi * 0.53));\n    hue = mix(hue, vec3(0.5, 1.0, 0.6), step(4.5, fi) * 0.6);\n    ghosts += disc * hue * 0.45;\n  }\n  vec3 bloom = vec3(0.0);\n  if (peak > 1e-3) {\n    float radius = 0.06 * env;\n    for (int i = 0; i < BLOOM_TAPS; i++) {\n      float fi = float(i);\n      float a = fi * 2.39996;\n      float rr = radius * sqrt((fi + 0.5) / float(BLOOM_TAPS));\n      vec2 o = vec2(cos(a), sin(a)) * rr / aspect;\n      bloom += highlight(frame(mirror(uv + o), m));\n    }\n    bloom /= float(BLOOM_TAPS);\n  }\n  vec3 glare = mix(vec3(1.0), tint, 0.5) * peak * (0.45 + 2.2 * exp(-dist * 3.0));\n  vec3 light = k * (streak + core + ghosts) + intensity * (bloom * 2.5 * peak + glare);\n  light = 1.0 - exp(-light);\n  vec3 c = base.rgb + light * base.a - base.rgb * light;\n  if (base.a <= 0.0) return vec4(0.0);\n  return vec4(clamp(c / base.a, 0.0, 1.0), base.a);\n}" },
    Overexposure: { by: "Ben Zhang", ms: 31, types: {"strength":"float"}, params: {"strength":0.6},
      glsl: "uniform float strength;\nconst float PI = 3.141592653589793;\nvec4 transition (vec2 uv) {\n  vec4 from = getFromColor(uv);\n  vec4 to = getToColor(uv);\n  float from_m = 1.0 - progress + sin(PI * progress) * strength;\n  float to_m = progress + sin(PI * progress) * strength;\n  return vec4(\n    from.r * from.a * from_m + to.r * to.a * to_m,\n    from.g * from.a * from_m + to.g * to.a * to_m,\n    from.b * from.a * from_m + to.b * to.a * to_m,\n    mix(from.a, to.a, progress)\n  );\n}" },
    Shockwave: { by: "Gilad Levi, github @Giladx", ms: 60, types: {"tileSize":"float","scatter":"float","diagonal":"float","prism":"float","glow":"float"}, params: {"tileSize":0.035,"scatter":0.85,"diagonal":0.9,"prism":0.65,"glow":0.75},
      glsl: " uniform float tileSize;\n uniform float scatter;\n uniform float diagonal;\n uniform float prism;\n uniform float glow;\n float toseeHash(vec2 p) {\n   return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);\n }\n vec4 transition(vec2 uv) {\n   float size = max(tileSize, 0.008);\n   vec2 grid = max(vec2(1.0), floor(vec2(ratio, 1.0) / size));\n   vec2 cell = floor(uv * grid);\n   vec2 cellUV = fract(uv * grid);\n   vec2 centerUV = (cell + 0.5) / grid;\n   float sweep = mix(\n     centerUV.x,\n     0.64 * centerUV.x + 0.36 * (1.0 - centerUV.y),\n     clamp(diagonal, 0.0, 1.0)\n   );\n   float noise = toseeHash(cell);\n   float start = 0.62 * sweep + 0.07 * noise;\n   float t = clamp((progress - start) / 0.29, 0.0, 1.0);\n   float movement = t * clamp(scatter, 0.0, 1.5);\n   float wobble = toseeHash(cell + vec2(19.3, 7.7)) * 2.0 - 1.0;\n   vec2 drift = vec2(0.65 * wobble, -0.95) * movement;\n   vec2 movingCellUV = cellUV - drift;\n   float inside =\n     step(0.012, movingCellUV.x) *\n     step(movingCellUV.x, 0.988) *\n     step(0.012, movingCellUV.y) *\n     step(movingCellUV.y, 0.988);\n   float tileShape = mix(1.0, inside, smoothstep(0.0, 0.13, t));\n   float oldVisibility = 1.0 - smoothstep(0.48, 0.87, t);\n   float oldMask = tileShape * oldVisibility;\n   vec2 oldUV = clamp(uv - drift / grid, 0.0, 1.0);\n   vec4 oldColor = getFromColor(oldUV);\n   float flare = sin(3.14159265 * t);\n   vec2 shift = vec2(0.006, -0.002) * prism * flare;\n   vec4 offsetColor = getFromColor(\n     clamp(oldUV + shift, 0.0, 1.0)\n   );\n   oldColor.r = offsetColor.r;\n   vec4 result = mix(getToColor(uv), oldColor, oldMask);\n   float edgeDistance = min(\n     min(movingCellUV.x, 1.0 - movingCellUV.x),\n     min(movingCellUV.y, 1.0 - movingCellUV.y)\n   );\n   float edge =\n     (1.0 - smoothstep(0.0, 0.10, edgeDistance)) * inside;\n   vec3 cyan = vec3(0.12, 0.95, 1.0);\n   vec3 pink = vec3(1.0, 0.20, 0.65);\n   vec3 rimColor = mix(\n     cyan,\n     pink,\n     toseeHash(cell + vec2(5.4, 28.6))\n   );\n   result.rgb = clamp(\n     result.rgb + rimColor * edge * flare * glow * oldMask * 0.60,\n     0.0,\n     1.0\n   );\n   return result;\n }" },
    Ripple: { by: "gre", ms: 40, types: {"amplitude":"float","speed":"float"}, params: {"amplitude":100,"speed":50},
      glsl: "uniform float amplitude;\nuniform float speed;\nvec4 transition (vec2 uv) {\n  vec2 dir = uv - vec2(.5);\n  float dist = length(dir);\n  vec2 offset = dir * (sin(progress * dist * amplitude - progress * speed) + .5) / 30. * progress;\n  return mix(\n    getFromColor(uv + offset),\n    getToColor(uv),\n    smoothstep(0.2, 1.0, progress)\n  );\n}" },
    WaterDrop: { by: "Pawe\u0142 P\u0142\u00f3ciennik", ms: 52, types: {"amplitude":"float","speed":"float","center":"vec2","refraction":"float","highlight":"float"}, params: {"amplitude":30,"speed":30,"center":[0.5,0.5],"refraction":0.015,"highlight":0.5},
      glsl: "uniform float amplitude;\nuniform float speed;\nuniform vec2 center;\nuniform float refraction;\nuniform float highlight;\nvec2 mirror(vec2 v) {\n  return 1.0 - abs(1.0 - mod(v, 2.0));\n}\nfloat wave(float s, float k, float lambda, float t) {\n  float env = smoothstep(-0.3 * lambda, 0.6 * lambda, s) * exp(-s / (3.5 * lambda));\n  return env * sin(k * s + speed * t);\n}\nvec4 transition(vec2 uv) {\n  float k = 2.0 * max(amplitude, 1.0);\n  float lambda = 6.2831853 / k;\n  vec2 q = (uv - center) * vec2(ratio, 1.0);\n  float r = length(q);\n  vec2 dir = r > 0.0 ? q / r : vec2(0.0);\n  vec2 far = max(center, 1.0 - center) * vec2(ratio, 1.0);\n  float R = length(far);\n  float edge = 0.35 * lambda;\n  float soft = 0.1 * lambda;\n  float t = progress;\n  float e = mix(t, 1.0 - (1.0 - t) * (1.0 - t), 0.4);\n  float front = mix(-0.3 * lambda, R + edge + soft + 0.01, e);\n  float s = front - r;\n  float calm = 1.0 - smoothstep(0.55, 1.0, t);\n  calm *= calm;\n  float d = 0.02 * lambda;\n  float r0 = max(r - d, 0.0);\n  float slope = calm * (wave(front - r - d, k, lambda, t) - wave(front - r0, k, lambda, t)) / ((r + d - r0) * k);\n  vec2 offset = dir * slope * refraction / vec2(ratio, 1.0);\n  vec4 ca = getFromColor(mirror(uv - offset));\n  vec4 cb = getToColor(mirror(uv - offset));\n  float m = smoothstep(edge - soft, edge + soft, s);\n  vec4 c = mix(vec4(ca.rgb * ca.a, ca.a), vec4(cb.rgb * cb.a, cb.a), m);\n  float h = calm * wave(s, k, lambda, t);\n  float lit = -dot(dir, normalize(vec2(-0.6, 0.8))) * slope;\n  float glint = highlight * (0.2 * h + 0.6 * smoothstep(0.2, 0.9, lit) - 0.3 * smoothstep(0.2, 0.9, -lit));\n  c.rgb = clamp(c.rgb + glint * c.a, 0.0, c.a);\n  return c.a > 0.0 ? vec4(c.rgb / c.a, c.a) : vec4(0.0);\n}" },
    HeatHaze: { by: "gre", ms: 111, types: {"strength":"float","scale":"float","speed":"float"}, params: {"strength":0.04,"scale":6,"speed":2},
      glsl: "uniform float strength;\nuniform float scale;\nuniform float speed;\nvec2 mirror(vec2 v) {\n  return 1.0 - abs(1.0 - mod(v, 2.0));\n}\nfloat hash12(vec2 v) {\n  vec3 v3 = fract(vec3(v.xyx) * 0.1031);\n  v3 += dot(v3, v3.yzx + 33.33);\n  return fract((v3.x + v3.y) * v3.z);\n}\nfloat vnoise(vec2 v) {\n  vec2 i = floor(v);\n  vec2 f = fract(v);\n  f = f * f * (3.0 - 2.0 * f);\n  return mix(\n    mix(hash12(i), hash12(i + vec2(1.0, 0.0)), f.x),\n    mix(hash12(i + vec2(0.0, 1.0)), hash12(i + vec2(1.0, 1.0)), f.x),\n    f.y\n  );\n}\nfloat fbm(vec2 v) {\n  float sum = 0.0;\n  float amp = 0.5;\n  for (int i = 0; i < 4; i++) {\n    sum += amp * vnoise(v);\n    v = mat2(1.6, 1.2, -1.2, 1.6) * v + 5.3;\n    amp *= 0.5;\n  }\n  return (sum / 0.9375 - 0.5) * 3.0;\n}\nvec4 transition(vec2 uv) {\n  const float PI = 3.141592653589793;\n  float p = progress;\n  float amount = sin(PI * p);\n  float t = p * speed;\n  vec2 q = vec2(uv.x * ratio, uv.y * 2.5) * scale;\n  q.y -= t * scale;\n  vec2 w = vec2(fbm(q * 0.35 + vec2(0.0, t)), fbm(q * 0.35 + vec2(7.1, -t)));\n  q += 1.5 * w;\n  vec2 offset = vec2(fbm(q), 0.5 * fbm(q + vec2(3.7, 1.9)));\n  float ground = mix(1.0, 0.3, uv.y);\n  offset *= strength * amount * ground * vec2(1.0 / ratio, 1.0);\n  vec2 d = mirror(uv + offset);\n  float m = smoothstep(0.3, 0.7, p);\n  if (m <= 0.0) return getFromColor(d);\n  if (m >= 1.0) return getToColor(d);\n  vec4 a = getFromColor(d);\n  vec4 b = getToColor(d);\n  vec4 c = mix(vec4(a.rgb * a.a, a.a), vec4(b.rgb * b.a, b.a), m);\n  return c.a > 0.0 ? vec4(c.rgb / c.a, c.a) : vec4(0.0);\n}" },
    Refraction: { by: "gre", ms: 259, types: {"strength":"float","scale":"float","dispersion":"float","brightness":"float"}, params: {"strength":0.15,"scale":2.5,"dispersion":0.5,"brightness":1},
      glsl: "uniform float strength;\nuniform float scale;\nuniform float dispersion;\nuniform float brightness;\nconst int TAPS = 7;\nfloat surface(vec2 q, float t) {\n  q += 0.45 * vec2(sin(1.3 * q.y + 0.9 * t), sin(1.1 * q.x - 1.2 * t));\n  float h = sin(q.x + 0.6 * t) * sin(1.2 * q.y - 0.8 * t);\n  h += 0.5 * sin(dot(q, vec2(1.6, -1.2)) + 1.4 * t);\n  h += 0.3 * sin(dot(q, vec2(-1.1, 2.9)) - 1.9 * t + 1.7 * sin(0.9 * q.x));\n  h += 0.15 * sin(dot(q, vec2(4.3, 3.1)) + 2.6 * t);\n  return h;\n}\nfloat hash12(vec2 v) {\n  vec3 v3 = fract(vec3(v.xyx) * 0.1031);\n  v3 += dot(v3, v3.yzx + 33.33);\n  return fract((v3.x + v3.y) * v3.z);\n}\nvec2 mirror(vec2 v) {\n  return 1.0 - abs(1.0 - mod(v, 2.0));\n}\nvec3 spectrum(float w) {\n  vec3 c = vec3(\n    1.0 - smoothstep(0.0, 0.55, w) + 0.35 * smoothstep(0.75, 1.0, w),\n    1.0 - abs(2.0 * w - 1.0) * 1.2,\n    smoothstep(0.45, 1.0, w)\n  );\n  return clamp(c, 0.0, 1.0);\n}\nvec4 transition(vec2 uv) {\n  float p = progress;\n  float h = 1.0 - abs(2.0 * p - 1.0);\n  float amount = h * h * (2.0 - h);\n  vec2 q = (uv - 0.5) * vec2(ratio, 1.0) * scale;\n  float t = 3.0 * p;\n  float e = 0.01;\n  vec2 slope = vec2(\n    surface(q + vec2(e, 0.0), t) - surface(q - vec2(e, 0.0), t),\n    surface(q + vec2(0.0, e), t) - surface(q - vec2(0.0, e), t)\n  ) / (2.0 * e);\n  vec2 offset = slope * strength * amount / scale;\n  float wave = clamp(0.5 * surface(q, t), -1.0, 1.0);\n  float m = smoothstep(-0.015, 0.015, p - 0.5 + 0.1 * wave);\n  vec3 color = vec3(0.0);\n  vec3 weights = vec3(0.0);\n  float alpha = 0.0;\n  float jitter = hash12(uv * vec2(ratio, 1.0) * 1000.0) - 0.5;\n  for (int i = 0; i < TAPS; i++) {\n    float w = float(i) / float(TAPS - 1);\n    float wj = (float(i) + jitter) / float(TAPS - 1);\n    vec2 st = mirror(uv + offset * (1.0 + dispersion * (wj - 0.5) * 1.6));\n    vec4 c = mix(getFromColor(st), getToColor(st), m);\n    vec3 s = spectrum(w);\n    color += s * c.rgb * c.a;\n    weights += s;\n    alpha += c.a;\n  }\n  alpha /= float(TAPS);\n  color = color / weights / max(alpha, 1e-5);\n  float flare = 2.0 * brightness * pow(h, 8.0);\n  color = color * (1.0 + flare) / (1.0 + flare * color);\n  color += 0.1 * flare * dot(color, vec3(0.3333));\n  return vec4(clamp(color, 0.0, 1.0), alpha);\n}" },
    Kaleidoscope: { by: "nwoeanhinnogaehr", ms: 80, types: {"speed":"float","angle":"float","power":"float"}, params: {"speed":1,"angle":1,"power":1.5},
      glsl: "uniform float speed;\nuniform float angle;\nuniform float power;\nvec4 transition(vec2 uv) {\n  vec2 p = uv.xy / vec2(1.0).xy;\n  vec2 q = p;\n  float t = pow(progress, power)*speed;\n  p = p -0.5;\n  for (int i = 0; i < 7; i++) {\n    p = vec2(sin(t)*p.x + cos(t)*p.y, sin(t)*p.y - cos(t)*p.x);\n    t += angle;\n    p = abs(mod(p, 2.0) - 1.0);\n  }\n  abs(mod(p, 1.0));\n  return mix(\n    mix(getFromColor(q), getToColor(q), progress),\n    mix(getFromColor(p), getToColor(p), progress), 1.0 - 2.0*abs(progress - 0.5));\n}" },
    Pixelize: { by: "gre", ms: 34, types: {"squaresMin":"ivec2","steps":"int"}, params: {"squaresMin":[20,20],"steps":50},
      glsl: "uniform ivec2 squaresMin;\nuniform int steps;\nvec4 transition(vec2 uv) {\n  float d = min(progress, 1.0 - progress);\n  float dist = steps>0 ? ceil(d * float(steps)) / float(steps) : d;\n  vec2 squareSize = 2.0 * dist / vec2(squaresMin);\n  vec2 p = dist>0.0 ? (floor(uv / squareSize) + 0.5) * squareSize : uv;\n  return mix(getFromColor(p), getToColor(p), progress);\n}" },
    DreamyZoom: { by: "Zeh Fernando", ms: 40, types: {"rotation":"float","scale":"float"}, params: {"rotation":6,"scale":1.2},
      glsl: "#define DEG2RAD 0.03926990816987241548078304229099\nuniform float rotation;\nuniform float scale;\nvec4 transition(vec2 uv) {\n  float phase = progress < 0.5 ? progress * 2.0 : (progress - 0.5) * 2.0;\n  float angleOffset = progress < 0.5 ? mix(0.0, rotation * DEG2RAD, phase) : mix(-rotation * DEG2RAD, 0.0, phase);\n  float newScale = progress < 0.5 ? mix(1.0, scale, phase) : mix(scale, 1.0, phase);\n  vec2 center = vec2(0, 0);\n  vec2 assumedCenter = vec2(0.5, 0.5);\n  vec2 p = (uv.xy - vec2(0.5, 0.5)) / newScale * vec2(ratio, 1.0);\n  float angle = atan(p.y, p.x) + angleOffset;\n  float dist = distance(center, p);\n  p.x = cos(angle) * dist / ratio + 0.5;\n  p.y = sin(angle) * dist + 0.5;\n  vec4 c = progress < 0.5 ? getFromColor(p) : getToColor(p);\n  return vec4(c.rgb + (progress < 0.5 ? mix(0.0, 1.0, phase) : mix(1.0, 0.0, phase)), c.a);\n}" },
    SpeedLines: { by: "gre", ms: 46, types: {"center":"vec2","lineColor":"vec4","density":"float","focus":"float","zoom":"float"}, params: {"center":[0.5,0.5],"lineColor":[1,1,1,1],"density":110,"focus":0.35,"zoom":0.12},
      glsl: "uniform vec2 center;\nuniform vec4 lineColor;\nuniform float density;\nuniform float focus;\nuniform float zoom;\nconst float PI = 3.141592653589793;\nconst float AA = 0.0012;\nfloat hash12(vec2 p) {\n  vec3 p3 = fract(vec3(p.xyx) * 0.1031);\n  p3 += dot(p3, p3.yzx + 33.33);\n  return fract((p3.x + p3.y) * p3.z);\n}\nfloat reachOf(float h) {\n  float d = 0.05 * h;\n  float a = 1.0 - clamp((progress - d) / 0.4, 0.0, 1.0);\n  float b = clamp((progress - 0.5 - d) / 0.4, 0.0, 1.0);\n  return (1.0 - a * a * a) * (1.0 - b * b * b);\n}\nfloat layer(float a, float e, float r, float n, float seed, float E) {\n  float cell = mod(floor(a * n), n);\n  float h1 = hash12(vec2(cell, seed));\n  float h2 = hash12(vec2(cell, seed + 7.0));\n  float h3 = hash12(vec2(cell, seed + 13.0));\n  float on = step(0.22, h1);\n  float h4 = hash12(vec2(cell, seed + 50.0 + floor(progress * 12.0)));\n  float len = 1.0 - 0.85 * h2 * h2 - 0.15 * h4;\n  float tipPeak = E * (1.0 - (1.0 - focus) * (0.55 + 0.45 * len));\n  float tip = mix(E + 0.05, tipPeak, reachOf(h3));\n  float t = clamp((e - tip) / max(E * (0.2 + 0.5 * h2), 1e-4), 0.0, 1.0);\n  float cellWidth = 2.0 * PI * r / n;\n  float offset = 0.3 + 0.4 * h3;\n  float width = min(cellWidth * (0.06 + 0.22 * h1) * sqrt(t), (0.5 - abs(offset - 0.5)) * cellWidth - AA);\n  float across = abs(fract(a * n) - offset) * cellWidth;\n  return on * (1.0 - smoothstep(width - AA, width + AA, across)) * step(tip, e);\n}\nvec4 transition(vec2 uv) {\n  float p = progress;\n  vec2 asp = vec2(ratio, 1.0);\n  vec2 d = (uv - center) * asp;\n  float r = length(d);\n  float a = atan(d.y, d.x + 1e-6) / (2.0 * PI) + 0.5;\n  float e = length((uv - center) * 2.0);\n  vec2 w = uv - center;\n  vec2 room = vec2(w.x > 0.0 ? 1.0 - center.x : center.x, w.y > 0.0 ? 1.0 - center.y : center.y);\n  vec2 exits = room / max(abs(w), vec2(1e-6));\n  float E = e * min(exits.x, exits.y);\n  float k = p < 0.5 ? smoothstep(0.0, 0.5, p) : 1.0 - smoothstep(0.5, 1.0, p);\n  float s = 1.0 - zoom * k * k;\n  vec2 q = center + (uv - center) * s;\n  vec4 c = p < 0.5 ? getFromColor(q) : getToColor(q);\n  float n = max(floor(density), 2.0);\n  float l = layer(a, e, r, n, 1.0, E);\n  l = max(l, layer(fract(a + 0.5 / n), e, r, n, 31.0, E));\n  l *= lineColor.a;\n  vec4 pc = vec4(c.rgb * c.a, c.a);\n  pc = pc * (1.0 - l) + vec4(lineColor.rgb, 1.0) * l;\n  return pc.a > 0.0 ? vec4(pc.rgb / pc.a, pc.a) : vec4(0.0);\n}" },
    Swirl: { by: "Sergey Kosarevsky", ms: 360, types: {"strength":"float","radius":"float","center":"vec2"}, params: {"strength":1,"radius":0.9,"center":[0.5,0.5]},
      glsl: "uniform float strength;\nuniform float radius;\nuniform vec2 center;\nconst float PI = 3.141592653589793;\nconst float TAU = 6.283185307179586;\nconst float ZOOM = 0.12;\nconst float BLUR = 0.05;\nconst int TAPS = 12;\nvec2 mirrored(vec2 v) {\n  vec2 m = mod(v, 2.0);\n  return mix(m, 2.0 - m, step(1.0, m));\n}\nvec4 transition(vec2 uv) {\n  float s = sin(PI * progress);\n  float amount = s * s;\n  float speed = PI * sin(TAU * progress);\n  float reveal = smoothstep(0.3, 0.7, progress);\n  vec2 aspect = vec2(ratio, 1.0);\n  vec2 d = (uv - center) * aspect;\n  float x = clamp(length(d) / max(radius, 1e-3), 0.0, 1.0);\n  float falloff = (1.0 - x) * (1.0 - x);\n  float twist = strength * TAU * falloff;\n  float angle = twist * amount;\n  float spread = clamp(twist * speed * BLUR, -1.2, 1.2);\n  d *= 1.0 - ZOOM * amount * falloff;\n  vec4 col = vec4(0.0);\n  float total = 0.0;\n  for (int i = 0; i < TAPS; i++) {\n    float k = float(i) / float(TAPS - 1) - 0.5;\n    float w = 1.0 - abs(k);\n    float a = angle + spread * k;\n    float c = cos(a);\n    float sn = sin(a);\n    vec2 q = mirrored(center + vec2(c * d.x - sn * d.y, sn * d.x + c * d.y) / aspect);\n    col += mix(getFromColor(q), getToColor(q), reveal) * w;\n    total += w;\n  }\n  return col / total;\n}" },
    LightningFlash: { by: "gre", ms: 409, types: {"bolts":"int","strike":"float","seed":"float","color":"vec3","glow":"float","flashes":"int"}, params: {"bolts":2,"strike":0.55,"seed":0,"color":[0.75,0.85,1],"glow":0.5,"flashes":3},
      glsl: "uniform int bolts;\nuniform float strike;\nuniform float seed;\nuniform vec3 color;\nuniform float glow;\nuniform int flashes;\nconst float LEADER = 0.3;\nfloat hash(vec2 p) {\n  vec3 p3 = fract(vec3(p.xyx) * 0.1031);\n  p3 += dot(p3, p3.yzx + 33.33);\n  return fract((p3.x + p3.y) * p3.z);\n}\nfloat jag(float s, float k) {\n  float i = floor(s);\n  return mix(hash(vec2(i, k)), hash(vec2(i + 1.0, k)), fract(s)) - 0.5;\n}\nfloat zigzag(float y, float k) {\n  return min(ratio, 1.0) * (0.15 * jag(y * 5.0, k) + 0.06 * jag(y * 13.0, k + 1.0) + 0.03 * jag(y * 31.0, k + 2.0) + 0.012 * jag(y * 67.0, k + 3.0));\n}\nfloat boltX(float y, float x0, float x1, float y1, float z0, float z1, float k) {\n  float t = (1.0 - y) / (1.0 - y1);\n  return mix(x0 - z0, x1 - z1, t) + zigzag(y, k);\n}\nfloat branchX(float y, float xb, float yb, float zb, float dir, float k) {\n  return xb + dir * (yb - y) + 0.6 * (zigzag(y, k) - zb);\n}\nfloat curveDist(vec2 q, float x, float slope, float outside) {\n  float dx = abs(q.x - x);\n  float d = dx * mix(inversesqrt(1.0 + slope * slope), 1.0, smoothstep(0.0, 0.08, dx));\n  return length(vec2(d, max(outside, 0.0)));\n}\nfloat pulse(float p, float t0, float hold, float decay) {\n  float x = p - t0;\n  if (x < 0.0) return smoothstep(-0.012, 0.0, x);\n  return exp(-max(x - hold, 0.0) / decay);\n}\nvec4 transition(vec2 uv) {\n  float p = progress;\n  vec2 q = vec2(uv.x * ratio, uv.y);\n  float k0 = floor(seed) * 61.0;\n  int nb = bolts < 1 ? 1 : (bolts > 3 ? 3 : bolts);\n  int nf = flashes < 1 ? 1 : (flashes > 4 ? 4 : flashes);\n  int cut = nf > 1 ? 1 : 0;\n  float flash = 0.0;\n  float lit = 0.0;\n  float tCut = LEADER;\n  float tLast = LEADER;\n  float t = LEADER;\n  for (int i = 0; i < 4; i++) {\n    if (i < nf) {\n      bool isCut = i == cut;\n      float amp = isCut ? 1.0 : (i < cut ? 0.55 : 0.7 * pow(0.75, float(i - cut - 1)));\n      float s = amp * pulse(p, t, isCut ? 0.025 : 0.004, isCut ? 0.03 : 0.022);\n      flash = max(flash, s);\n      lit = max(lit, pulse(p, t, 0.01, 0.045));\n      if (isCut) tCut = t;\n      tLast = t;\n      t += (isCut ? 0.12 : 0.08) + 0.04 * hash(vec2(float(i), k0 + 5.0));\n    }\n  }\n  float stutter = mix(0.7, 1.0, hash(vec2(floor(p * 70.0), k0 + 9.0)));\n  flash *= stutter;\n  float whiteout = pulse(p, tCut, 0.025, 0.02);\n  float tail = p > tLast ? exp(-(p - tLast) / 0.1) * smoothstep(0.03, 0.06, p - tLast) : 0.0;\n  flash = max(flash, 0.35 * tail * step(0.45, hash(vec2(floor(p * 40.0), k0 + 13.0))));\n  float grow = clamp(p / LEADER, 0.0, 1.0);\n  grow = (floor(grow * 7.0) + smoothstep(0.0, 1.0, fract(grow * 7.0))) / 7.0;\n  float faint = 0.5 * mix(0.6, 1.0, hash(vec2(floor(p * 50.0), k0 + 11.0)));\n  float boltLight = p < LEADER ? faint * smoothstep(0.0, 0.06, p) : max(lit * stutter, faint * exp(-(p - LEADER) / 0.12));\n  boltLight = max(boltLight, 0.6 * flash * tail);\n  boltLight *= 1.0 - smoothstep(tLast + 0.1, tLast + 0.3, p);\n  float core = 0.0;\n  float halo = 0.0;\n  float near = 10.0;\n  bool lightsOn = boltLight > 0.0 || flash > 0.0;\n  for (int b = 0; b < 3; b++) {\n    if (b < nb && lightsOn) {\n      float fb = float(b);\n      float kb = k0 + fb * 17.0;\n      float x1 = strike * ratio;\n      float y1 = -0.05;\n      float bright = 1.0;\n      if (b > 0) {\n        float roomy = strike < 0.5 ? 1.0 : -1.0;\n        bool cramped = min(strike, 1.0 - strike) < 0.25;\n        float side = b == 1 || cramped ? roomy : -roomy;\n        float dist = b == 2 && cramped ? 0.5 : 0.22;\n        x1 = clamp(x1 + side * ratio * (dist + 0.12 * hash(vec2(fb, kb))), 0.08 * ratio, 0.92 * ratio);\n        y1 = 0.25 + 0.25 * hash(vec2(fb, kb + 1.0));\n        bright = 0.7;\n      }\n      float x0 = clamp(x1 + (hash(vec2(fb, kb + 2.0)) - 0.5) * 0.5 * min(ratio, 1.0), 0.1 * ratio, 0.9 * ratio);\n      float tip = mix(1.02, y1, grow);\n      float e = 0.01;\n      float z0 = zigzag(1.0, kb);\n      float z1 = zigzag(y1, kb);\n      float x = boltX(q.y, x0, x1, y1, z0, z1, kb);\n      float slope = (boltX(q.y + e, x0, x1, y1, z0, z1, kb) - boltX(q.y - e, x0, x1, y1, z0, z1, kb)) / (2.0 * e);\n      float d = curveDist(q, x, slope, max(max(y1, tip) - q.y, q.y - 1.05));\n      near = min(near, d);\n      float w = 0.003 * mix(1.0, 0.7, fb / 2.0);\n      core += bright * exp(-d * d / (w * w));\n      halo += bright * (0.7 * exp(-d * 24.0) + 0.25 * exp(-d * 6.0));\n      for (int j = 0; j < 3; j++) {\n        float fj = float(j);\n        float kj = kb + 3.0 + fj * 5.0;\n        float tb = 0.12 + 0.2 * fj + 0.15 * hash(vec2(fj, kj));\n        float yb = mix(1.0, y1, tb);\n        float len = (0.3 + 0.25 * hash(vec2(fj, kj + 1.0))) * (1.0 - tb) * (1.0 - y1);\n        float dir = (j == 1 ? -1.0 : 1.0) * (0.2 + 0.45 * hash(vec2(fj, kj + 2.0))) * min(ratio, 1.0);\n        float xb = boltX(yb, x0, x1, y1, z0, z1, kb);\n        float zb = zigzag(yb, kj);\n        float bx = branchX(q.y, xb, yb, zb, dir, kj);\n        float bs = (branchX(q.y + e, xb, yb, zb, dir, kj) - branchX(q.y - e, xb, yb, zb, dir, kj)) / (2.0 * e);\n        float bd = curveDist(q, bx, bs, max(max(yb - len, tip) - q.y, q.y - yb));\n        near = min(near, bd);\n        float along = clamp((yb - q.y) / len, 0.0, 1.0);\n        float fade = bright * (1.0 - 0.8 * along);\n        float bw = w * mix(0.8, 0.4, along);\n        core += fade * exp(-bd * bd / (bw * bw));\n        halo += fade * 0.6 * (0.7 * exp(-bd * 24.0) + 0.25 * exp(-bd * 6.0));\n      }\n    }\n  }\n  float m = smoothstep(tCut, tCut + 0.025, p);\n  vec4 c = vec4(0.0);\n  if (m < 1.0) {\n    vec4 a = getFromColor(uv);\n    c += (1.0 - m) * vec4(a.rgb * a.a, a.a);\n  }\n  if (m > 0.0) {\n    vec4 a = getToColor(uv);\n    c += m * vec4(a.rgb * a.a, a.a);\n  }\n  if (c.a <= 0.0) return vec4(0.0);\n  vec3 col = c.rgb / c.a;\n  float live = smoothstep(0.0, 0.03, p) * (1.0 - smoothstep(0.85, 1.0, p));\n  float dim = 0.4 * smoothstep(0.0, LEADER, p) * (1.0 - smoothstep(tCut, tLast + 0.15, p));\n  float f = flash * mix(0.6 + 0.4 * exp(-near * 4.0), 1.0, smoothstep(0.6, 1.0, flash));\n  col *= 1.0 - dim * live;\n  col = col * (1.0 + 2.5 * f * live) + color * (1.1 * f * live);\n  float g = 0.4 + 1.2 * glow;\n  vec3 light = mix(color, vec3(1.0), 0.75) * min(core, 1.5) * 1.6 + color * g * halo;\n  col += light * boltLight * live;\n  col = mix(col, vec3(1.0), 0.92 * whiteout * live);\n  return vec4(clamp(col, 0.0, 1.0), c.a);\n}" },
    KickSnare: { by: "gre", ms: 612, types: {"punch":"float","spread":"float"}, params: {"punch":0.16,"spread":0.07},
      glsl: "uniform float punch;\nuniform float spread;\nconst int TAPS = 14;\nvec2 mirror(vec2 v) {\n  return 1.0 - abs(1.0 - mod(v, 2.0));\n}\nvec4 pm(vec4 c) {\n  return vec4(c.rgb * c.a, c.a);\n}\nfloat beat(float t) {\n  return t < 0.0 ? 0.0 : t * 22.2 * exp(1.0 - t * 22.0);\n}\nvec4 transition(vec2 uv) {\n  vec2 p = uv - 0.5;\n  float low = smoothstep(0.2, 0.28, progress);\n  float high = smoothstep(0.6, 0.68, progress);\n  float kick = beat(progress - 0.2), snare = beat(progress - 0.6) * (1.0 - smoothstep(0.8, 1.0, progress));\n  float split = smoothstep(0.02, 0.24, progress) * (1.0 - smoothstep(0.6, 0.95, progress));\n  vec2 pl = p * (1.0 - punch * kick) + 0.5;\n  vec2 ph = p * (1.0 - 0.1 * split - punch * snare) + 0.5;\n  vec2 r = spread * split / vec2(ratio, 1.0);\n  float jit = fract(52.9829189 * fract(dot(floor(uv * vec2(ratio, 1.0) * 1080.0 + 0.283), vec2(0.06711056, 0.00583715))));\n  float gain = 1.0 + 0.6 * split;\n  vec4 base = vec4(0.0);\n  for (int i = 0; i < TAPS; i++) {\n    float f = float(i);\n    float a = f * 2.4 + 0.9 * jit;\n    vec2 d = sqrt((f + jit) / float(TAPS)) * vec2(cos(a), sin(a)) * r;\n    float turn = mod(f * 5.0, float(TAPS));\n    float l = clamp(low * float(TAPS) - turn, 0.0, 1.0);\n    float h = clamp(high * float(TAPS) - turn, 0.0, 1.0) * gain;\n    if (l < 1.0) base += (1.0 - l) * pm(getFromColor(mirror(pl + d)));\n    if (l > 0.0) base += l * pm(getToColor(mirror(pl + d)));\n    if (h < gain) base -= (gain - h) * pm(getFromColor(mirror(ph + d)));\n    if (h > 0.0) base -= h * pm(getToColor(mirror(ph + d)));\n  }\n  base /= float(TAPS);\n  base += gain * mix(pm(getFromColor(mirror(ph))), pm(getToColor(mirror(ph))), high);\n  base.rgb *= 1.0 + 0.3 * (kick + snare);\n  base = clamp(base, 0.0, 1.0);\n  return base.a > 0.0 ? vec4(min(base.rgb / base.a, 1.0), base.a) : vec4(0.0);\n}" },
  };

  FX._gl = { prepare: prepare, runCuts: runCuts };
  FX.glCut = U.checked("glCut", glCut);
  FX.shaderLook = U.checked("shaderLook", shaderLook);
  FX.shaderLooks = Object.keys(LOOKS);
  FX.depthParallax = U.checked("depthParallax", depthParallax);
  FX.depthMoves = Object.keys(MOVES);
  // Name -> rough ms per 1080p frame on SwiftShader, for choosing and for check_video.
  FX.glTransitions = Object.keys(GLT).reduce(function (m, k) {
    m[k] = GLT[k].ms;
    return m;
  }, {});
})(typeof window !== "undefined" ? window : this);
