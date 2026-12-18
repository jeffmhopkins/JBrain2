// Shared by the three concepts: a fake Gufo stream, ONE fade clock that every streaming
// surface registers with, and the HUD that checks it stays realtime. Each concept page
// only sets window.SF = { unit, durMs, spreadMs } and its own @keyframes sf-in.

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

// ---- the single fade clock -------------------------------------------------------------
const hosts = new Set();
const stats = { live: 0, maxStart: 0, frames: [], arrived: 0, arrivedAt: [] };

class Host {
  // el: the element text streams into. keep: chars of settled text to keep (ticker trims).
  constructor(el, keep = Infinity) {
    this.el = el; this.keep = keep; this.buf = ""; this.live = [];
    this.settled = document.createTextNode(""); el.append(this.settled);
    this.lastPush = 0; this.gap = 50; hosts.add(this);
  }
  reset() { this.el.textContent = ""; this.settled = document.createTextNode(""); this.el.append(this.settled); this.live = []; this.buf = ""; }
  push(text, now) {
    if (this.lastPush) this.gap = this.gap * 0.7 + (now - this.lastPush) * 0.3;
    this.lastPush = now; this.buf += text;
  }
  flush(now) {
    const SF = window.SF;
    if (this.buf) {
      const text = this.buf; this.buf = "";
      if (!state.effect) { this.settled.data += text; }
      else {
        const pieces = SF.unit === "frame" ? [text] : text.match(/\s*\S+|\s+/g);
        // Spread a burst's words across the gap to the next delivery, never past spreadMs:
        // this is the only delay the effect ever adds, and the HUD reports it.
        const spread = SF.unit === "frame" ? 0 : Math.min(SF.spreadMs, this.gap * 0.9);
        pieces.forEach((p, i) => {
          const delay = pieces.length > 1 ? (spread * i) / pieces.length : 0;
          const s = document.createElement("span");
          s.className = "sf"; s.textContent = p;
          s.style.animationDelay = delay.toFixed(1) + "ms";
          s.style.animationDuration = SF.durMs + "ms";
          this.el.append(s);
          this.live.push({ s, end: now + delay + SF.durMs });
          if (delay > stats.maxStart) stats.maxStart = delay;
        });
      }
    }
    // Fold finished pieces back into the one plain text node ahead of them.
    let n = 0;
    while (n < this.live.length && this.live[n].end <= now) n++;
    if (n) {
      let add = "";
      for (let i = 0; i < n; i++) { add += this.live[i].s.textContent; this.live[i].s.remove(); }
      this.live.splice(0, n);
      this.settled.data += add;
    }
    if (this.settled.data.length > this.keep * 2) this.settled.data = this.settled.data.slice(-this.keep);
    stats.live += this.live.length;
  }
}

let lastFrame = 0;
function frame(now) {
  stats.live = 0;
  for (const h of hosts) h.flush(now);
  if (lastFrame) stats.frames.push(now - lastFrame);
  if (stats.frames.length > 60) stats.frames.shift();
  lastFrame = now;
  for (const sc of document.querySelectorAll("[data-pin]")) {
    if (sc.dataset.stuck !== "0") sc.scrollTop = sc.scrollHeight;
  }
  requestAnimationFrame(frame);
}

// ---- the fake stream -------------------------------------------------------------------
const state = { rate: 160, every: 0, effect: true, gen: 0 };
const surfaces = []; // {think:Host, answer:Host, pending:el, strip:el} per phone
let ticker, four, vrate;

function start() {
  const gen = ++state.gen;
  for (const ph of surfaces) { ph.think.reset(); ph.answer.reset(); ph.pending.style.display = ""; ph.strip.textContent = "Thinking…"; }
  ticker.reset(); four.reset();
  const all = [...THINK_T.map((t) => ["t", t]), ...ANSWER_T.map((t) => ["a", t])];
  const t0 = performance.now(); let i = 0;
  const tick = () => {
    if (gen !== state.gen) return;
    const now = performance.now();
    // Token i is due at i/rate with a little jitter, delivered on the chosen cadence.
    const due = Math.min(all.length, Math.floor(((now - t0) / 1000) * state.rate));
    let t = "", a = "";
    for (; i < due; i++) (all[i][0] === "t" ? (t += all[i][1]) : (a += all[i][1]));
    if (t) { for (const ph of surfaces) ph.think.push(t, now); }
    if (a) {
      for (const ph of surfaces) { ph.answer.push(a, now); ph.pending.style.display = "none"; ph.strip.innerHTML = "<b>Thought</b> · writing"; }
    }
    if (t || a) {
      const flat = (t + a).replace(/\s+/g, " ");
      ticker.push(flat, now); four.push(t + a, now);
      stats.arrived += due; stats.arrivedAt.push([now, due]);
    }
    if (i >= all.length) {
      for (const ph of surfaces) ph.strip.innerHTML = "<b>Thought</b> for 3s · done";
      if (state.loop) setTimeout(() => gen === state.gen && start(), 1500);
      return;
    }
    setTimeout(tick, state.every || 4);
  };
  tick();
}

// ---- HUD -------------------------------------------------------------------------------
function hud() {
  const f = stats.frames; const avg = f.reduce((x, y) => x + y, 0) / (f.length || 1);
  const worst = Math.max(0, ...f);
  const lagOk = stats.maxStart <= (window.SF.spreadMs || 0) + 1;
  document.getElementById("hud").innerHTML =
    `<span>stream <b>${state.rate}</b> tok/s</span>` +
    `<span>fps <b>${(1000 / avg).toFixed(0)}</b> · worst frame <b class="${worst > 34 ? "bad" : "ok"}">${worst.toFixed(0)} ms</b></span>` +
    `<span>animating nodes <b>${stats.live}</b></span>` +
    `<span>added delay before a word starts showing <b class="${lagOk ? "ok" : "bad"}">≤ ${stats.maxStart.toFixed(0)} ms</b></span>` +
    `<span>queued behind the stream <b class="ok">0 chars</b> (no queue)</span>`;
  stats.maxStart = 0;
}

// ---- page ------------------------------------------------------------------------------
function phone(theme) {
  const w = document.createElement("div"); w.className = "col";
  w.innerHTML = `<div class="cap">${theme === "light" ? "Light" : "Dark"} <span>· live chat turn</span></div>
  <div class="phone" data-theme="${theme}"><div class="topbar">Gufo speed check</div>
    <div class="thread" data-pin>
      <div class="me">What changed on the box this week? Keep it short.</div>
      <div class="strip">Thinking…</div>
      <pre class="trace" data-pin></pre>
      <p class="pending">Thinking…</p>
      <p class="answer"></p>
    </div><div class="composer">Message jerv</div></div>`;
  const q = (s) => w.querySelector(s);
  for (const sc of w.querySelectorAll("[data-pin]")) sc.addEventListener("scroll", () => {
    sc.dataset.stuck = sc.scrollHeight - sc.scrollTop - sc.clientHeight < 24 ? "1" : "0";
  });
  surfaces.push({ think: new Host(q(".trace")), answer: new Host(q(".answer")), pending: q(".pending"), strip: q(".strip") });
  return w;
}

function controls() {
  const c = document.getElementById("ctl");
  const grp = (label, opts, key, fmt) => {
    const g = document.createElement("div"); g.className = "grp";
    g.innerHTML = `<span class="lbl">${label}</span>`;
    for (const v of opts) {
      const b = document.createElement("button"); b.textContent = fmt(v);
      b.onclick = () => { state[key] = v; [...g.querySelectorAll("button")].forEach((x) => x.classList.toggle("on", x === b)); if (key !== "effect") start(); };
      if (state[key] === v) b.classList.add("on");
      g.append(b);
    }
    c.append(g);
  };
  grp("Speed", [30, 80, 160, 250, 400], "rate", (v) => v + " tok/s");
  grp("Arrives", [0, 50, 250], "every", (v) => (v ? `every ${v} ms` : "per token"));
  grp("Fade", [true, false], "effect", (v) => (v ? "on" : "off (raw)"));
  const r = document.createElement("button"); r.textContent = "↻ Replay"; r.onclick = start; c.append(r);
  const l = document.createElement("button"); l.textContent = "Loop"; l.onclick = () => { state.loop = !state.loop; l.classList.toggle("on", state.loop); if (state.loop) start(); }; c.append(l);
}

window.addEventListener("DOMContentLoaded", () => {
  controls();
  const row = document.getElementById("row");
  row.append(phone("dark"), phone("light"));
  const v = document.createElement("div"); v.className = "col";
  v.innerHTML = `<div class="cap">Same effect elsewhere <span>· Vitals, dark</span></div>
   <div class="vit"><div class="vcard"><div class="vhead"><b>jerv · chat</b><i>gufo</i></div><div class="ticker"><span class="sf-host"></span></div></div>
   <div class="vcard"><div class="vhead"><b>Running call · writing</b><i>gufo · decode</i></div><div class="four"><div class="sf-host"></div></div></div>
   <p class="note">The Vitals one-line ticker and a running call's four-line page register with the same clock as the chat, so every streaming surface on the box fades the same way.</p></div>`;
  row.append(v);
  ticker = new Host(v.querySelector(".ticker .sf-host"), 300);
  four = new Host(v.querySelector(".four .sf-host"), 1200);
  requestAnimationFrame(frame);
  setInterval(hud, 1000);
  state.loop = false;
  start();
});
