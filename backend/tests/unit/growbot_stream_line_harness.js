// Runs growbot-box.js's __gbStreamLine (the streamed first line) in node with a fake Web Audio
// context and a fake fetch, so its scheduling, its hand-back and its stop can be checked
// without a phone. Prints one JSON line of what happened.
"use strict";
const fs = require("fs");
const [file, scenario] = process.argv.slice(2);
const src = fs.readFileSync(file, "utf8");
const start = src.indexOf("/* A reply's first line in a Qwen3 voice");
const end = src.indexOf("/* The installed app", start);
const code = src.slice(start, end);

const log = [];
const timers = [];
let now = 0;
global.setTimeout = (fn, ms) => { const t = { at: now + (ms || 0), fn, live: true }; timers.push(t); return t; };
global.clearTimeout = (t) => { if (t) t.live = false; };
function runTimers(until) {
  for (;;) {
    const due = timers.filter((t) => t.live && t.at <= until).sort((a, b) => a.at - b.at)[0];
    if (!due) break;
    due.live = false; now = due.at; due.fn();
  }
  now = until;
}
const sources = [];
const ac = {
  state: "running",
  get currentTime() { return now / 1000; },
  destination: {},
  createGain() { return { gain: { value: 1 }, connect() {}, disconnect() { log.push("gain-off"); } }; },
  createBuffer(ch, n, rate) {
    const data = new Float32Array(n);
    return { duration: n / rate, length: n, getChannelData: () => data };
  },
  createBufferSource() {
    const s = { buffer: null, onended: null, connect() {}, start(at) { s.at = at; sources.push(s); },
      stop() { s.stopped = true; } };
    return s;
  },
};
const store = { gb_vstream: scenario === "off" ? "0" : "1" };
global.window = { actx: ac, FISH_WA: 2, FISH_WA_GAIN: 1, _fishWaLn: null };
if (scenario === "frz") window._fishWaWhy = () => "frz";
if (scenario === "arm1") {
  // An iPhone: the page routes Web Audio through its element, which must be playing first.
  window._fishWaWhy = () => "";
  window.FISH_WA = 1;
  window._fishWaOut = () => { log.push("out"); return {}; };
  window._fishWaTickOn = () => log.push("tick");
  window._fishWaEl = { paused: true, play() { log.push("el-play"); return Promise.resolve(); } };
}
global.localStorage = { getItem: (k) => (k in store ? store[k] : null) };
global.AbortController = class { constructor() { this.signal = {}; } abort() { log.push("abort"); } };

function wav(samples, rate) {
  const b = Buffer.alloc(44 + samples * 2);
  b.write("RIFF", 0); b.writeUInt32LE(0xffffffff, 4); b.write("WAVEfmt ", 8);
  b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(rate, 24); b.writeUInt32LE(rate * 2, 28); b.writeUInt16LE(2, 32);
  b.writeUInt16LE(16, 34); b.write("data", 36); b.writeUInt32LE(0xffffffff, 40);
  for (let i = 0; i < samples; i++) b.writeInt16LE(16384, 44 + i * 2);
  return new Uint8Array(b);
}
let sent = null;
let endAt = null;
// One second; "late" is three whole frames (0.12 s and two of 0.3 s), so all of it is
// scheduled before its end arrives.
const whole = scenario === "late" ? wav(17280, 24000) : scenario === "empty" ? wav(0, 24000) : wav(24000, 24000);
// "late": a render near real time, in odd-sized pieces, whose end comes after its last frame.
const parts = scenario === "empty" ? [whole] : scenario === "late"
  ? [whole.slice(0, 30), whole.slice(30, 6000), whole.slice(6000, 20011), whole.slice(20011)]
  : [whole.slice(0, 30), whole.slice(30, 9000), whole.slice(9000)];
process.on("unhandledRejection", () => log.push("unhandled"));
global.fetch = (url, opts) => {
  sent = { url, body: JSON.parse(opts.body), key: opts.headers["x-fish-key"] };
  if (scenario === "down") return Promise.resolve({ status: 503, body: null });
  let i = 0;
  const reader = {
    read() {
      if (scenario === "silent") return new Promise(() => {});
      if (scenario === "cut" && i === 2) return Promise.reject(new Error("reset"));
      if (scenario === "stale" && i === 2) mine = false;
      if (i < parts.length) return Promise.resolve({ done: false, value: parts[i++] });
      if (scenario === "late") {
        // The end arrives once every frame has played and said so.
        for (const s of sources.slice()) { runTimers(s.at * 1000 + s.buffer.duration * 1000); if (!s.stopped && s.onended) s.onended(); }
        endAt = now;
      }
      return Promise.resolve({ done: true });
    },
    cancel() { log.push("cancel"); return Promise.reject(new Error("AbortError")); },
  };
  return Promise.resolve({ status: 200, body: { getReader: () => reader } });
};
global.ReadableStream = function () {};
eval(code);

let mine = true;
let seen = null;
let doneAt = null;
const h = {
  mine: () => mine,
  started: () => { log.push("started"); seen = window._fishWaLn; },
  done: () => { log.push("done"); doneAt = now; },
  fallback: () => log.push("fallback"),
};
const voice = scenario === "kokoro" ? "kokoro-bm_lewis" : "qwen3-ryan";
const took = window.__gbStreamLine({ text: "Hi.", voice, stream: 1 }, "box", h);
(async () => {
  for (let k = 0; k < 20; k++) await Promise.resolve();
  if (scenario === "stop") {
    // fishStop: a new generation, and the page's _fishWaKill stops its Web Audio line.
    mine = false;
    const ln = window._fishWaLn;
    if (ln && ln.st === 1) { ln.st = 2; ln.src.onended = null; ln.src.stop(); }
  }
  if (scenario === "silent") runTimers(5000);
  if (scenario === "watchdog") runTimers(10000); // a context that never says a frame ended
  for (const s of sources.slice()) { runTimers(s.at * 1000 + s.buffer.duration * 1000); if (!s.stopped && s.onended) s.onended(); }
  for (let k = 0; k < 20; k++) await Promise.resolve();
  console.log(JSON.stringify({
    took, log, sent,
    starts: sources.map((s) => Math.round(s.at * 1000)),
    durs: sources.map((s) => Math.round(s.buffer.duration * 1000)),
    stopped: sources.filter((s) => s.stopped).length,
    line: window._fishWaLn === null,
    arm: seen ? seen.arm : null,
    when: seen && seen.src ? Math.round(seen.src.when * 1000) : null,
    env: seen && seen.src && seen.src.env ? seen.src.env.length : null,
    tail: typeof window._fishWaTail === "number",
    doneAt: doneAt, endAt: endAt,
    envMs: seen && seen.src && seen.src.env ? seen.src.env.length * 20 : null,
  }));
})();
