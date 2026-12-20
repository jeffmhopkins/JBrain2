// Shared by the three scroll concepts: a fake Gufo stream, the shipped word fade (240 ms,
// bursts rippling over at most 80 ms, length adjustable here), and a follower per scrolling
// box. Each concept page only sets window.SCROLL = "glide" | "drift" | "pixel".

const THINK = `The owner wants the streamed reply to feel smooth now that Gufo decodes far faster than the old pooled model. The constraint that matters is that nothing waits: every token has to be on screen the moment it lands, so the effect can only soften how it appears, never hold it back.

A typewriter queue fails that test at 200 tokens a second, because it either trails the stream or has to sprint to catch up and then the sprint is the jank. A fade keyed to each token's arrival has no queue at all. The cost is the number of nodes animating at once, so finished words have to fold back into plain text.

Check the three surfaces that stream today: the answer, the thinking trace, and the vitals ticker. They each have their own pacing code. One clock should drive all of them.
`;

const ANSWER = `Here's what changed on the box this week, and what it means for streaming.

Gufo is now the default engine. It decodes at roughly 140 to 220 tokens a second on long answers, about four times the pooled model, and it sends deltas as they come rather than in quarter-second slices. That speed is what made the old typewriter reveal look wrong: at 30 tokens a second of pacing it fell behind within a sentence, then had to race to catch up, so text arrived in lurches instead of a steady flow.

The new approach drops pacing entirely. Text is placed the instant it arrives, and only its appearance is eased: each new piece starts transparent and fades up over a fraction of a second. Because nothing is queued, a fast model reads fast and a slow one reads slow, and the screen is never behind the box.

A few things keep it cheap at high speed:

- One animation clock for every streaming surface, instead of one per component.
- New text is grouped per frame, so 400 tokens a second is still at most one batch every 16 ms.
- A piece that has finished fading is folded back into plain text, so a long answer never carries thousands of animated nodes.
- Reduced motion turns the fade off and shows text as it lands.

The same effect runs in the thinking trace, a tool call's draft window, research previews, and the vitals ticker, so they all move the same way. If any of them ever lags the stream, the HUD above says so in red.

That should make long replies feel calm without costing a single millisecond of latency.
`;

function tokenize(t) { return t.match(/\s*[^\s]{1,4}|\s+/g); }
const THINK_T = tokenize(THINK), ANSWER_T = tokenize(ANSWER);


// ---- the word fade (as shipped; here as spans, the real one paints highlights) ----------
const state = { rate: 120, every: 0, dur: 240, follow: true, gen: 0, loop: false };
const SPREAD = 80;
const hosts = new Set();
class Host {
  constructor(el) { this.el = el; this.buf = ""; this.live = []; this.lastPush = 0; this.gap = 90; this.reset(); hosts.add(this); }
  reset() { this.el.textContent = ""; this.settled = document.createTextNode(""); this.el.append(this.settled); this.live = []; this.buf = ""; }
  push(t, now) { if (this.lastPush) this.gap = this.gap * 0.7 + (now - this.lastPush) * 0.3; this.lastPush = now; this.buf += t; }
  flush(now) {
    if (this.buf) {
      const pieces = this.buf.match(/\s*\S+|\s+/g); this.buf = "";
      const spread = Math.min(SPREAD, this.gap * 0.9);
      pieces.forEach((p, i) => {
        const d = pieces.length > 1 ? (spread * i) / pieces.length : 0;
        const s = document.createElement("span"); s.className = "sf"; s.textContent = p;
        s.style.animationDelay = d + "ms"; s.style.animationDuration = state.dur + "ms";
        this.el.append(s); this.live.push({ s, end: now + d + state.dur });
      });
    }
    let n = 0; while (n < this.live.length && this.live[n].end <= now) n++;
    if (n) { let add = ""; for (let i = 0; i < n; i++) { add += this.live[i].s.textContent; this.live[i].s.remove(); } this.live.splice(0, n); this.settled.data += add; }
  }
}

// ---- the followers ----------------------------------------------------------------------
// Today: snap to the foot each frame, so every wrapped line is a whole-line jump.
// glide:  ease toward the foot (about a 110 ms time constant): a wrap is a short glide.
// drift:  move at the speed the text is growing, so the column rises steadily like a
//         teleprompter; trails the foot by up to a line and settles when the stream ends.
// pixel:  scroll by how far the newest line is written: a line rises one line-height over
//         the time it takes to write, so motion is continuous within the line and a wrap
//         adds nothing. A line of runway under the text keeps the newest line in view.
const followers = [];
class Follower {
  constructor(box, textEl) {
    this.box = box; this.textEl = () => (typeof textEl === "function" ? textEl() : textEl);
    this.pos = 0; this.v = 0; this.stuck = true; this.lastH = 0; this.lastT = 0; this.mine = 0;
    box.addEventListener("scroll", () => {
      if (Math.abs(box.scrollTop - this.mine) > 2) {
        const foot = box.scrollHeight - box.clientHeight - box.scrollTop;
        this.stuck = foot < 24; this.pos = box.scrollTop;
      }
    });
    followers.push(this);
  }
  // Where the newest line ends across the box, 0..1, for the pixel follow.
  lineFill() {
    const el = this.textEl(); if (!el) return 1;
    const r = document.createRange(); r.selectNodeContents(el);
    const rects = r.getClientRects(); if (!rects.length) return 1;
    const last = rects[rects.length - 1]; const box = el.getBoundingClientRect();
    return Math.max(0, Math.min(1, (last.right - box.left) / box.width));
  }
  tick(now, dt, mode, streaming) {
    const b = this.box; const foot = b.scrollHeight - b.clientHeight;
    if (this.forceSnap) mode = "snap";
    if (!this.stuck) return 0;
    let target = foot;
    const lh = parseFloat(getComputedStyle(this.textEl() || b).lineHeight) || 24;
    if (mode === "pixel" && streaming) target = foot - lh + this.lineFill() * lh;
    const before = this.pos;
    if (mode === "snap" || !state.follow) this.pos = target;
    else if (mode === "glide" || (mode === "pixel")) this.pos += (target - this.pos) * (1 - Math.exp(-dt / (mode === "pixel" ? 70 : 110)));
    else if (mode === "drift") {
      const grow = (foot - this.lastH) / Math.max(dt, 1);
      if (this.lastT) this.v = this.v * 0.96 + grow * 0.04;
      this.pos += this.v * dt + (target - this.pos) * (1 - Math.exp(-dt / (streaming ? 900 : 160)));
    }
    this.lastH = foot; this.lastT = now;
    if (this.pos > foot) this.pos = foot;
    b.scrollTop = this.pos; this.mine = b.scrollTop;
    return Math.abs(this.pos - before);
  }
}

// ---- clock + HUD ------------------------------------------------------------------------
const stats = { jumps: [], snaps: [], frames: [], lag: -1e9 };
let last = 0, streaming = false;
function frame(now) {
  const dt = last ? now - last : 16; last = now;
  for (const h of hosts) h.flush(now);
  let jump = 0, snapJump = 0;
  for (const f of followers) {
    const d = f.tick(now, dt, window.SCROLL, streaming);
    if (f.forceSnap) snapJump = Math.max(snapJump, d); else jump = Math.max(jump, d);
  }
  // How much of the newest text sits below the fold, past the runway the concept keeps.
  for (const f of followers) if (!f.forceSnap && f.box.classList.contains("thread")) {
    const t = f.textEl(); if (!t) continue;
    const r = document.createRange(); r.selectNodeContents(t); const rs = r.getClientRects();
    if (rs.length) stats.lag = Math.max(stats.lag, rs[rs.length - 1].bottom - f.box.getBoundingClientRect().bottom);
  }
  stats.jumps.push(jump); stats.snaps.push(snapJump); stats.frames.push(dt);
  if (stats.frames.length > 60) { stats.frames.shift(); stats.jumps.shift(); stats.snaps.shift(); }
  requestAnimationFrame(frame);
}
function hud() {
  const f = stats.frames, avg = f.reduce((a, b) => a + b, 0) / (f.length || 1);
  const j = Math.max(0, ...stats.jumps), sj = Math.max(0, ...stats.snaps);
  document.getElementById("hud").innerHTML =
    `<span>stream <b>${state.rate}</b> tok/s</span><span>fps <b>${(1000 / avg).toFixed(0)}</b></span>` +
    `<span>biggest scroll step in one frame: this concept <b class="${j > 12 ? "bad" : "ok"}">${j.toFixed(1)} px</b> · today <b class="${sj > 12 ? "bad" : "ok"}">${sj.toFixed(1)} px</b></span>` +
    `<span>newest line cut off at the bottom <b class="${stats.lag > 4 ? "bad" : "ok"}">${Math.max(0, stats.lag).toFixed(0)} px</b></span>`;
  stats.lag = -1e9;
}

// ---- stream -----------------------------------------------------------------------------
const phones = [];
function start() {
  const gen = ++state.gen;
  for (const ph of phones) { ph.think.reset(); ph.answer.reset(); ph.pending.style.display = ""; ph.strip.textContent = "Thinking…"; ph.answerEl.classList.add("live"); ph.traceEl.classList.add("live"); }
  const all = [...THINK_T.map((t) => ["t", t]), ...ANSWER_T.map((t) => ["a", t])];
  const t0 = performance.now(); let i = 0; streaming = true;
  const tick = () => {
    if (gen !== state.gen) return;
    const now = performance.now();
    const due = Math.min(all.length, Math.floor(((now - t0) / 1000) * state.rate));
    let t = "", a = "";
    for (; i < due; i++) (all[i][0] === "t" ? (t += all[i][1]) : (a += all[i][1]));
    for (const ph of phones) {
      if (t) ph.think.push(t, now);
      if (a) { ph.answer.push(a, now); ph.pending.style.display = "none"; ph.strip.innerHTML = "<b>Thought</b> · writing"; }
    }
    if (i >= all.length) {
      streaming = false;
      for (const ph of phones) { ph.strip.innerHTML = "<b>Thought</b> for 3s · done"; ph.answerEl.classList.remove("live"); ph.traceEl.classList.remove("live"); }
      if (state.loop) setTimeout(() => gen === state.gen && start(), 1500);
      return;
    }
    setTimeout(tick, state.every || 4);
  };
  tick();
}

function phone(theme, mode, label) {
  const w = document.createElement("div"); w.className = mode === "snap" ? "col" : "col concept";
  w.innerHTML = `<div class="cap">${label}</div>
  <div class="phone" data-theme="${theme}"><div class="topbar">Gufo speed check</div>
    <div class="thread">
      <div class="me">What changed on the box this week? Keep it short.</div>
      <div class="strip">Thinking…</div>
      <pre class="trace"></pre>
      <p class="pending">Thinking…</p>
      <p class="answer"></p>
    </div><div class="composer">Message jerv</div></div>`;
  const q = (s) => w.querySelector(s);
  const ph = { think: new Host(q(".trace")), answer: new Host(q(".answer")), pending: q(".pending"), strip: q(".strip"), answerEl: q(".answer"), traceEl: q(".trace") };
  const ans = q(".answer"), tr = q(".trace");
  // The thread follows the answer once it has words, the thinking before that.
  new Follower(q(".thread"), () => (ans.textContent ? ans : tr));
  new Follower(tr, tr);
  phones.push(ph);
  return w;
}

function controls() {
  const c = document.getElementById("ctl");
  const grp = (label, opts, key, fmt, restart = true) => {
    const g = document.createElement("div"); g.className = "grp"; g.innerHTML = `<span class="lbl">${label}</span>`;
    for (const v of opts) {
      const b = document.createElement("button"); b.textContent = fmt(v);
      b.onclick = () => { state[key] = v; [...g.querySelectorAll("button")].forEach((x) => x.classList.toggle("on", x === b)); if (restart) start(); };
      if (state[key] === v) b.classList.add("on"); g.append(b);
    }
    c.append(g);
  };
  grp("Speed", [40, 80, 120, 200, 400], "rate", (v) => v + " tok/s");
  grp("Arrives", [0, 50, 250], "every", (v) => (v ? `every ${v} ms` : "per token"));
  grp("Fade", [240, 400, 600], "dur", (v) => v + " ms", false);
  const r = document.createElement("button"); r.textContent = "↻ Replay"; r.onclick = start; c.append(r);
  const l = document.createElement("button"); l.textContent = "Loop"; l.onclick = () => { state.loop = !state.loop; l.classList.toggle("on", state.loop); if (state.loop) start(); }; c.append(l);
}

window.addEventListener("DOMContentLoaded", () => {
  controls();
  const row = document.getElementById("row");
  const mode = window.SCROLL;
  // The concept beside today's whole-line snap, same stream, same fade.
  row.append(phone("dark", mode, `${window.SCROLL_NAME} <span>· this concept</span>`));
  const today = phone("dark", "snap", `Today <span>· snaps a whole line each wrap</span>`);
  today.dataset.snap = "1"; row.append(today);
  for (const f of followers.slice(-2)) f.forceSnap = true;
  requestAnimationFrame(frame); setInterval(hud, 1000); start();
});
