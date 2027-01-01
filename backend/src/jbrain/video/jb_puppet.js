/* JBPuppet: a talking puppet on a paused GSAP timeline (docs/plans/PUPPETS_PLAN.md §1-§2).
 *
 * A puppet is a sanitized SVG rig whose ids carry its key: `<key>-head`, `<key>-mouth` (a
 * rect marking where the mouth goes), `<key>-eye-l`/`-r`, and optionally `<key>-pupil-l`/`-r`,
 * `<key>-brow-l`/`-r` and `<key>-body`. This file draws the mouth in the rig's style from
 * Rhubarb's cues and moves the rest. A painted puppet's rig (mouth style `painted`) carries
 * `<key>-mouth-mm`, `-ee`, `-eh`, `-ah`, `-oh`, `-oo` and `-fv`, pictures of its mouth shapes, and
 * its eyes are pictures of them closed: those are shown and hidden instead. Every frame is a pure function of the timeline's time
 * and the puppet's seed, so a render worker that seeks frame 900 before frame 10 draws the
 * same picture as one that plays it through, and the Puppets screen's preview runs this same
 * file.
 *
 *   JBPuppet.mount(tl, {key, mouth: {style, line, fill, tongue}, motion: {bob, blink, brow},
 *                       seed, lines: [{start, dur, cues: [[start, end, shape], ...],
 *                                      gestures: [[start, name], ...]}]})
 *
 * A line's cues and gestures are relative to its start. A line with no cues gets a seeded
 * babble, so a box without Rhubarb still has a puppet that talks while the narration plays. A
 * waist-up puppet's rig carries `<key>-pose-<name>` and `<key>-pose-<name>-mid` pictures of its
 * arms, each with a `<key>-hole-<name>` that cuts the resting arms out of the body under it
 * (docs/plans/PUPPET_GESTURES_PLAN.md): a gesture shows them, and a name the rig has no pose
 * for is skipped.
 */
(function () {
  "use strict";
  // One mouth's shape per Rhubarb value: half-width, how far the top and bottom lips part,
  // the corners' smile, a pressed line for M/B/P, and the tongue. The jaw does the opening:
  // the top lip barely moves and the bottom one drops, so a mouth under a mustache or a
  // visor stays tucked against it instead of floating free of the face (owner, 2026-12-29:
  // "the mouth needs a little bit of work to get it lined up").
  const SHAPES = {
    X: { w: 32, top: 0, bot: 0, smile: 8 },
    A: { w: 27, top: 0, bot: 0, smile: 1, press: 1 },
    B: { w: 36, top: 3, bot: 11, smile: 3 },
    C: { w: 41, top: 5, bot: 27, smile: 1, tongue: 0.8 },
    D: { w: 45, top: 7, bot: 48, tongue: 1 },
    E: { w: 27, top: 6, bot: 32, tongue: 0.6 },
    F: { w: 14, top: 6, bot: 17 },
    G: { w: 35, top: 1, bot: 8, smile: 2, press: 0.4 },
    H: { w: 37, top: 5, bot: 28, tongueUp: 1 },
  };
  const KEYS = ["w", "top", "bot", "smile", "press", "tongue", "tongueUp"];
  // A painted puppet's replacement mouths, one per Rhubarb cue as stop-motion swaps them, and
  // what a cue shows when its own was not painted, nearest first. A closure (A) is its own
  // pressed shape or the face at rest, and a consonant (B, G) its own near-shut shape or
  // rest, never a vowel's open mouth: falling back to "eh" left the mouth half open most of
  // the time (owner, 2026-12-30: "Maybe need more consonant and vowel differentiation"). A
  // felt puppet paints only "ee" and "eh", so an f or a w falls to its nearly shut "ee", and a
  // puppet the image model left without "ee" shows its nearly shut f/v for a B: one cloned voice
  // read as B for most of a line rested a clay puppet's mouth through it (2026-12-31).
  const PAINTED = ["mm", "ee", "eh", "ah", "oh", "oo", "fv"];
  const PAINT_OF = {
    A: ["mm"], B: ["ee", "fv"], C: ["eh", "ah", "ee"], D: ["ah", "eh", "oh"], E: ["oh", "oo", "ah"],
    F: ["oo", "oh", "ee", "eh"], G: ["fv", "ee"], H: ["eh", "ah", "ee"],
  };
  const SHUT = new Set(["A", "B", "G", "X"]);
  // When none of a vowel's own fallbacks was painted: any open mouth beats a shut one.
  const ANY_PAINT = ["eh", "ah", "oh", "ee", "oo", "fv"];
  // Replacement-mouth timing, in frames at 30 fps (the research behind it is in
  // docs/plans/PUPPETS_PLAN.md P4): every mouth holds at least 2, swaps land on 2s, the wide
  // D is kept for accents of 3 or more, and closing from it passes through C.
  const FRAME = 1 / 30;
  const MIN_HOLD = 2 * FRAME;
  // Rhubarb already starts a closure 40-120 ms before its sound and tweens into shapes, so the
  // drawn mouths' lead stacked on it put painted closures up to ~180 ms early. Swaps take one
  // frame of lead of their own.
  const PAINT_LEAD = FRAME;
  const BLEND_S = 0.07;
  // A shape shows this much before its sound: the eye reads a mouth that lands with the
  // sound as late, and the blend into each shape would otherwise trail it by a frame or two.
  const LEAD_S = 0.06;
  const BABBLE = ["B", "C", "E", "D", "F", "C", "B", "H", "G", "C"];
  // Arm gestures, swapped like the mouths on 2s: the in-between for two frames going in and
  // coming out, the pose held until the next gesture or GESTURE_HOLD_S. An arm starts moving
  // GESTURE_LEAD_S before its word, as an animator leads a gesture so it lands on the stress.
  const GESTURE_LEAD_S = 0.2;
  const GESTURE_HOLD_S = 2.5;
  const GESTURE_NAME = /^[a-z]{1,20}(-mid)?$/;
  const NS = "http://www.w3.org/2000/svg";

  function shape(v) {
    const s = SHAPES[v] || SHAPES.X, o = {};
    for (const k of KEYS) o[k] = s[k] || 0;
    return o;
  }

  // mulberry32: 32-bit integer math throughout, so every seed has its own long sequence.
  function rng(seed) {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // The cue a time falls in, by binary search, or -1.
  function find(cues, t) {
    let lo = 0, hi = cues.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1, c = cues[mid];
      if (t < c[0]) hi = mid - 1;
      else if (t >= c[1]) lo = mid + 1;
      else return mid;
    }
    return -1;
  }

  function blend(a, b, k) {
    const s = k * k * (3 - 2 * k), o = {};
    for (const key of KEYS) o[key] = a[key] + (b[key] - a[key]) * s;
    return o;
  }

  // The mouth's shape at a time in a line, blended from the shape before over BLEND_S (rest,
  // for the first cue), so the lips travel between shapes the way speech does.
  function mouthAt(cues, t) {
    const i = find(cues, t);
    if (i < 0) return shape("X");
    const cur = shape(cues[i][2]), d = t - cues[i][0];
    if (d >= BLEND_S) return cur;
    return blend(shape(i === 0 ? "X" : cues[i - 1][2]), cur, d / BLEND_S);
  }

  // A line's cues as replacement mouths: short shapes and rest blips merged into a neighbor, closures kept
  // and lengthened from the shape before (the release must land on its sound), a short D
  // made C, a C eased in before shutting from D, and a near-shut B for two frames after a
  // closure that opens into a long vowel ("a fully shut to partial a couple frames later").
  function plan(cues) {
    let segs = cues.map((c) => [Number(c[0]) || 0, Number(c[1]) || 0, String(c[2])]).filter((c) => c[1] > c[0]);
    for (const c of segs) if (c[2] === "D" && c[1] - c[0] < 3 * FRAME - 1e-6) c[2] = "C";
    for (let i = 0; i < segs.length; i++) {
      const c = segs[i];
      if (c[2] !== "A" || c[1] - c[0] >= MIN_HOLD || i === 0) continue;
      const prev = segs[i - 1], take = Math.min(MIN_HOLD - (c[1] - c[0]), Math.max(0, prev[1] - prev[0] - MIN_HOLD));
      prev[1] -= take; c[0] -= take;
    }
    const out = [];
    for (let i = 0; i < segs.length; i++) {
      const c = segs[i];
      const last = out[out.length - 1];
      const next = segs[i + 1];
      // A short vowel between two closures is a syllable ("mama"): kept, and grown below,
      // rather than merged into a closure that would then swallow it.
      const sandwiched = last && last[2] === "A" && next && next[2] === "A";
      if (last && c[2] !== "A" && !sandwiched && c[1] - c[0] < MIN_HOLD - 1e-6) { last[1] = c[1]; continue; }
      // A blip of rest inside open speech read as the mouth snapping shut and open again, and
      // so did a near-shut held only one swap; a longer B is a consonant and stays, and a
      // closure (A) always stays, since a lost M or B is worse.
      const open = last && next && !SHUT.has(last[2]) && !SHUT.has(next[2]);
      const len = c[1] - c[0];
      const blip = (c[2] === "X" && len < 4 * FRAME - 1e-6) || (c[2] === "B" && len < 3 * FRAME - 1e-6);
      if (open && blip) { last[1] = c[1]; continue; }
      if (last && last[2] !== "A" && last[1] - last[0] < MIN_HOLD - 1e-6 && c[2] !== "A") { last[1] = c[1]; last[2] = c[2]; continue; }
      if (last && last[2] === c[2]) { last[1] = c[1]; continue; }
      out.push(c.slice());
    }
    // Whatever is still under two frames (a closure with nothing before it to borrow from, a
    // kept syllable) takes the rest from its neighbors' spare, the one before first.
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      let need = MIN_HOLD - (c[1] - c[0]);
      if (need <= 1e-6) continue;
      const prev = out[i - 1], next = out[i + 1];
      if (prev) { const take = Math.min(need, Math.max(0, prev[1] - prev[0] - MIN_HOLD)); prev[1] -= take; c[0] -= take; need -= take; }
      if (need > 1e-6 && next) { const take = Math.min(need, Math.max(0, next[1] - next[0] - MIN_HOLD)); next[0] += take; c[1] += take; }
    }
    const done = [];
    for (let i = 0; i < out.length; i++) {
      const c = out[i], next = out[i + 1];
      if (c[2] === "D" && next && SHUT.has(next[2]) && c[1] - c[0] >= 4 * FRAME) {
        done.push([c[0], c[1] - MIN_HOLD, "D"], [c[1] - MIN_HOLD, c[1], "C"]);
      } else if (c[2] === "A" && next && !SHUT.has(next[2]) && next[1] - next[0] >= 8 * FRAME) {
        done.push(c, [next[0], next[0] + MIN_HOLD, "B"]);
        next[0] += MIN_HOLD;
      } else done.push(c);
    }
    return done;
  }

  // The lines' gestures as stop-motion swaps, [[start, end, pose name], ...] in time order, on
  // 2s from the first frame: an in-between in and out when the rig has one and the hold leaves
  // room, none out when the next gesture follows straight on. A gesture with no pose is dropped.
  function gestures(lines, pose) {
    const step = 2 * FRAME, hold = Math.round(GESTURE_HOLD_S / step) * step, marks = [];
    for (const ln of lines) {
      for (const g of ln.gestures) {
        const name = Array.isArray(g) ? String(g[1]) : "";
        const at = ln.start + (Number(Array.isArray(g) ? g[0] : NaN)) - GESTURE_LEAD_S;
        if (Number.isFinite(at) && pose(name)) marks.push([Math.max(0, Math.round(at / step) * step), name]);
      }
    }
    marks.sort((a, b) => a[0] - b[0]);
    const out = [];
    for (let i = 0; i < marks.length; i++) {
      const [start, name] = marks[i], next = marks[i + 1];
      const end = next ? Math.min(next[0], start + hold) : start + hold;
      if (end - start < step - 1e-6) continue;
      const mid = pose(name + "-mid") ? name + "-mid" : null;
      const into = mid && end - start >= 3 * step - 1e-6;
      const away = into && !(next && next[0] <= end + 1e-6);
      let a = start, b = end;
      if (into) { out.push([a, a + step, mid]); a += step; }
      if (away) b -= step;
      out.push([a, b, name]);
      if (away) out.push([b, end, mid]);
    }
    return out;
  }

  // The pose shown at a time, read on 2s as the mouths are, or null at rest.
  function poseAt(moves, t) {
    const at = Math.floor(t / (2 * FRAME) + 1e-6) * 2 * FRAME, i = find(moves, at + 1e-6);
    return i < 0 ? null : moves[i][2];
  }

  function babble(dur, seed) {
    const r = rng(seed), out = [];
    let t = 0.04;
    while (t < dur - 0.08) {
      const len = 0.08 + r() * 0.1, v = r() < 0.12 ? "X" : BABBLE[Math.floor(r() * BABBLE.length)];
      out.push([t, Math.min(dur, t + len), v]);
      t += len;
    }
    return out;
  }

  // The lip outline every opening style shares: a lens whose top and bottom part by the shape.
  function lens(p) {
    const w = p.w, tp = p.top, bt = p.bot;
    return `M${-w},0 C${-w * 0.7},${-tp * 1.5} ${w * 0.7},${-tp * 1.5} ${w},0 ` +
      `C${w * 0.75},${bt * 1.4} ${-w * 0.75},${bt * 1.4} ${-w},0 Z`;
  }

  // lips and screen: an outlined mouth with a soft fill and a tinted tongue, no teeth (the
  // owner, 2026-12-29: "I didn't like the detailed mouth with the teeth"). screen glows.
  function opening(p, st, clip, glow) {
    if (p.top + p.bot < 4) {
      return `<path d="M${-p.w},0 Q0,${p.smile * 1.6} ${p.w},0" stroke="${st.line}"` +
        ` stroke-width="${7 + p.press * 4}" fill="none" stroke-linecap="round"${glow}/>`;
    }
    const d = lens(p), tongue = Math.max(p.tongue, p.tongueUp * 0.8);
    const t = tongue > 0.05
      ? `<ellipse cx="0" cy="${p.bot * (1 - 0.9 * p.tongueUp)}" rx="${p.w * 0.62}"` +
        ` ry="${p.bot * 0.48 * tongue}" fill="${st.tongue}"/>`
      : "";
    return `<clipPath id="${clip}"><path d="${d}"/></clipPath><g clip-path="url(#${clip})">` +
      `<rect x="-80" y="-80" width="160" height="180" fill="${st.fill}"/>${t}</g>` +
      `<path d="${d}" fill="none" stroke="${st.line}" stroke-width="7" stroke-linejoin="round"${glow}/>`;
  }

  // bars: an LED meter, taller in the middle, its height the mouth's opening.
  function bars(p, st) {
    const open = Math.min(1, (p.top + p.bot) / 55), n = 7, bw = 10, gap = 4;
    let s = "";
    for (let i = 0; i < n; i++) {
      const mid = 1 - Math.abs(i - (n - 1) / 2) / n, h = 6 + open * 44 * mid * (0.6 + 0.4 * (p.w / 46));
      s += `<rect x="${(i - (n - 1) / 2) * (bw + gap) - bw / 2}" y="${-h / 2}" width="${bw}"` +
        ` height="${h}" rx="3" fill="${st.line}"/>`;
    }
    return s;
  }

  // beak: two halves hinged at the back, the bottom one dropping with the opening.
  function beak(p, st) {
    const gape = (p.top + p.bot) * 0.54, w = 40 + p.w * 0.2;
    return `<path d="M${-w},0 Q0,${-30 - p.top * 0.3} ${w},${-2} L${w},2 Q0,-6 ${-w},0 Z"` +
      ` fill="${st.fill}" stroke="${st.line}" stroke-width="5" stroke-linejoin="round"/>` +
      `<path d="M${-w},2 Q0,${gape + 22} ${w * 0.85},${gape * 0.6 + 4} Q0,${gape * 0.5 + 6} ${-w},2 Z"` +
      ` fill="${st.fill}" stroke="${st.line}" stroke-width="5" stroke-linejoin="round"/>`;
  }

  // Only plain colors reach the markup, whatever the spec says.
  const COLOR = /^(?:#[0-9a-fA-F]{3,8}|rgba?\(\s*[0-9.,\s%]{1,60}\))$/;
  function color(value, fallback) {
    return typeof value === "string" && COLOR.test(value.trim()) ? value.trim() : fallback;
  }

  function drawMouth(style, p, st, clip) {
    if (style === "bars") return bars(p, st);
    if (style === "beak") return beak(p, st);
    return opening(p, st, clip, style === "screen" ? ` filter="url(#${clip}-glow)"` : "");
  }

  function clamp01(v, fallback) {
    const n = Number(v);
    return Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : fallback;
  }

  function mount(tl, spec) {
    const key = String(spec.key), root = document.getElementById(key);
    if (!root || !tl) return null;
    // By id, never a selector built in a template literal: HyperFrames' bundler refuses a
    // page whose script has one (its lint rule template_literal_selector).
    const part = (name) => document.getElementById(key + "-" + name);
    const head = part("head"), body = part("body"), rect = part("mouth");
    const eyes = [part("eye-l"), part("eye-r")], pupils = [part("pupil-l"), part("pupil-r")];
    const brows = [part("brow-l"), part("brow-r")];
    const m = spec.mouth || {};
    // painted: the rig carries its own painted mouth shapes and closed eyes as pictures, shown
    // and hidden here rather than drawn. A rig without the shapes talks with lips instead.
    const layers = {};
    for (const name of PAINTED) layers[name] = part("mouth-" + name);
    const painted = m.style === "painted" && Object.values(layers).some(Boolean);
    const style = painted ? "painted" : ["lips", "screen", "bars", "beak"].includes(m.style) ? m.style : "lips";
    const st = { line: color(m.line, "#3e2718"), fill: color(m.fill, "#4a1616"), tongue: color(m.tongue, "#c9605a") };
    const motion = spec.motion || {};
    const bob = clamp01(motion.bob, 0.5), blinkRate = clamp01(motion.blink, 0.5), browLift = clamp01(motion.brow, 0.5);
    const seed = Math.abs(Math.floor(Number(spec.seed) || 7));

    // The mouth is drawn beside its marker rect, in the same parent, so whatever transforms
    // the rig's author put above it apply to the drawn mouth too.
    let mouth = null, clip = `${key}-mclip`;
    if (rect && !painted) {
      const x = +rect.getAttribute("x") || 0, y = +rect.getAttribute("y") || 0;
      const w = +rect.getAttribute("width") || 100, h = +rect.getAttribute("height") || 60;
      mouth = document.createElementNS(NS, "g");
      mouth.setAttribute("transform", `translate(${x + w / 2},${y + h / 2}) scale(${w / 100})`);
      rect.setAttribute("visibility", "hidden");
      rect.parentNode.insertBefore(mouth, rect.nextSibling);
      if (style === "screen") {
        const defs = document.createElementNS(NS, "defs");
        // A region in the mouth's own units: the default box of a nearly flat closed mouth
        // would cut its stroke and glow to a sliver.
        defs.innerHTML = `<filter id="${clip}-glow" filterUnits="userSpaceOnUse" x="-90" y="-70" width="180" height="150">` +
          `<feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/>` +
          `<feMergeNode in="SourceGraphic"/></feMerge></filter>`;
        root.insertBefore(defs, root.firstChild);
      }
    }

    // Pivots from the rig's own geometry, read once: the head nods from its chin, an eye
    // blinks about its middle.
    const box = (el) => { try { return el.getBBox(); } catch (_) { return null; } };
    const hb = head && box(head), pivot = hb ? [hb.x + hb.width / 2, hb.y + hb.height * 0.9] : [0, 0];
    const eyeMid = eyes.map((el) => { const b = el && box(el); return b ? [b.x + b.width / 2, b.y + b.height / 2, b.width] : null; });
    const bb = body && box(body), base = bb ? [bb.x + bb.width / 2, bb.y + bb.height] : [0, 0];

    const lines = (Array.isArray(spec.lines) ? spec.lines : []).map((ln, i) => {
      const start = Number(ln.start) || 0, dur = Math.max(0, Number(ln.dur) || 0);
      const cues = Array.isArray(ln.cues) && ln.cues.length ? ln.cues : babble(dur, seed * 31 + i);
      const gestures = Array.isArray(ln.gestures) ? ln.gestures : [];
      return { start, dur, cues, swaps: plan(cues), gestures };
    }).sort((a, b) => a.start - b.start);

    // Each pose the rig has, by name, with the hole it cuts in the body: [picture, hole].
    const poses = {};
    function pose(name) {
      if (!GESTURE_NAME.test(name)) return null;
      if (!(name in poses)) {
        const el = part("pose-" + name);
        poses[name] = el ? [el, part("hole-" + name)] : null;
      }
      return poses[name];
    }
    const moves = gestures(lines, pose);
    // One arm pose at a time, its hole with it, so the resting arms never show behind it.
    function showPose(name) {
      for (const [n, got] of Object.entries(poses)) {
        if (!got) continue;
        const on = n === name ? "1" : "0";
        got[0].setAttribute("opacity", on);
        if (got[1]) got[1].setAttribute("opacity", on);
      }
    }


    const r = rng(seed), blinks = [], looks = [];
    const gap = 5.5 - 3.5 * blinkRate;
    for (let t = 0.6 + r(); t < 960; t += gap * (0.6 + r() * 0.8)) blinks.push(t);
    for (let t = 0; t < 960; t += 1.2 + r() * 2.2) looks.push([t, (r() - 0.5) * 2, (r() - 0.5) * 0.8]);

    function openAt(t) {
      for (const b of blinks) {
        if (b > t) break;
        const d = t - b;
        if (d < 0.17) return Math.abs(d - 0.085) / 0.085;
      }
      return 1;
    }
    // Where the eyes rest, eased over LOOK_S from the last glance so the head that follows
    // them never jumps between frames.
    const LOOK_S = 0.3;
    function lookAt(t) {
      let lo = 0, hi = looks.length - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (looks[mid][0] <= t) lo = mid; else hi = mid - 1; }
      const cur = looks[lo], d = t - cur[0];
      if (lo === 0 || d >= LOOK_S) return cur;
      const prev = looks[lo - 1], k = d / LOOK_S, s = k * k * (3 - 2 * k);
      return [cur[0], prev[1] + (cur[1] - prev[1]) * s, prev[2] + (cur[2] - prev[2]) * s];
    }
    function speaking(t) {
      for (const ln of lines) if (t >= ln.start && t < ln.start + ln.dur) return ln;
      return null;
    }
    // The shape at a time: a line's, or after one ends, its last shape easing shut.
    function mouthShape(t) {
      const ln = speaking(t);
      if (ln) return mouthAt(ln.cues, t - ln.start);
      for (const done of lines) {
        const after = t - (done.start + done.dur);
        if (after >= 0 && after < BLEND_S) {
          return blend(mouthAt(done.cues, Math.max(0, done.dur - 0.001)), shape("X"), after / BLEND_S);
        }
      }
      return shape("X");
    }

    // One painted mouth at a time, never two blended: a crossfade showed two mouths at once
    // (owner, 2026-12-30: "this might be more to how to cross faded the images"). The cue is
    // the line's planned swap at the time, read on 2s; a mouth the image model didn't paint
    // gives way to the next nearest it did.
    function cueAt(t) {
      const ln = speaking(t);
      if (!ln) return "X";
      // The epsilon keeps a time that is a whole step from rounding down a step, which held
      // some mouths one frame and the next three. Each step shows the swap at its middle, so
      // with PAINT_LEAD a mouth lands on its sound or up to two frames early, never late: a
      // step read at its start showed a mouth that began just after it a frame late, where
      // the eye forgives early but not late (research, 2027-01-01: 45 ms late is noticed).
      const at = Math.floor((t - ln.start) / (2 * FRAME) + 1e-6) * 2 * FRAME, i = find(ln.swaps, at + FRAME + 1e-6);
      return i < 0 ? "X" : ln.swaps[i][2];
    }
    function showShapes(t) {
      const cue = cueAt(t), own = (PAINT_OF[cue] || []).find((name) => layers[name]);
      const pick = own || (SHUT.has(cue) ? null : ANY_PAINT.find((name) => layers[name]) || null);
      for (const [name, el] of Object.entries(layers)) if (el) el.setAttribute("opacity", name === pick ? "1" : "0");
    }

    function draw(t) {
      if (moves.length) showPose(poseAt(moves, t));
      const p = mouthShape(t + LEAD_S);

      // D, the widest shape, opens 55: the brows and tilt follow the opening as a share of it.
      const talk = Math.min(1, (p.top + p.bot) / 42);
      if (mouth) mouth.innerHTML = drawMouth(style, p, st, clip);
      if (painted) showShapes(t + PAINT_LEAD);
      const look = lookAt(t), open = openAt(t);
      if (head) {
        const rot = bob * (2.5 * Math.sin(t * 1.05 + seed) + talk * 3 + look[1] * 1.5);
        // A small lift on the open sounds: a larger one moved the whole face, mustache and
        // all, with every syllable, so the mouth seemed to slide against the voice.
        const lift = bob * (-talk * 4 + 3 * Math.sin(t * 2.0 + seed));
        head.setAttribute("transform", `translate(0,${lift.toFixed(2)}) rotate(${rot.toFixed(2)},${pivot[0]},${pivot[1]})`);
      }
      if (body) {
        const s = 1 + 0.01 * Math.sin(t * 1.8 + seed);
        body.setAttribute("transform", `translate(${base[0]},${base[1]}) scale(1,${s.toFixed(4)}) translate(${-base[0]},${-base[1]})`);
      }
      eyes.forEach((el, i) => {
        if (!el) return;
        // A painted eye is its closed picture, shown whole or not at all, as the mouth is.
        if (painted) { el.setAttribute("opacity", open < 0.5 ? "1" : "0"); return; }
        const c = eyeMid[i];
        if (!c) return;
        const k = Math.max(0.08, open);
        el.setAttribute("transform", `translate(0,${c[1]}) scale(1,${k.toFixed(3)}) translate(0,${-c[1]})`);
        if (pupils[i]) pupils[i].setAttribute("transform", `translate(${(look[1] * c[2] * 0.12).toFixed(2)},${(look[2] * c[2] * 0.08).toFixed(2)})`);
      });
      const raise = -browLift * talk * 12;
      brows.forEach((el) => el && el.setAttribute("transform", `translate(0,${raise.toFixed(2)})`));
    }

    // Driven by a tween's property setter, not an onUpdate callback: GSAP assigns a tween's
    // value on every render, even a seek that suppresses callbacks, and a recipe's own
    // onUpdate stays its own.
    const length = Number(spec.duration) > 0 ? Number(spec.duration) : tl.duration();
    let now = 0;
    const clock = { get t() { return now; }, set t(v) { now = v; draw(v); } };
    draw(0);
    tl.fromTo(clock, { t: 0 }, { t: length, duration: length, ease: "none", immediateRender: false }, 0);
    return { draw };
  }

  window.JBPuppet = { mount, shapes: Object.keys(SHAPES) };
})();
