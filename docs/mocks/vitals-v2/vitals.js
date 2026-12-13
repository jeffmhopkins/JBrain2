// Mock data + drawing for the Box vitals reimagining. Deterministic, so the three options
// show the same morning: "now" is Sunday 10:29.
const ACT = [
  { key: "chat", name: "Chat & assistant", color: "var(--steel)" },
  { key: "games", name: "Games & creatures", color: "var(--amber)" },
  { key: "coder", name: "Coder", color: "var(--violet)" },
  { key: "jobs", name: "Background jobs", color: "var(--green)" },
];
const NOW_MIN = 10 * 60 + 29; // minutes since midnight, Sunday

function rnd(seed) { const x = Math.sin(seed * 12.9898) * 43758.5453; return x - Math.floor(x); }
function jit(t, k, amp) { return (rnd(Math.floor(t * 7) + k * 1000) - 0.5) * amp; }

// GPU share per activity at `ago` minutes before now (0..100 each, sum <= 100).
function at(ago) {
  const o = { chat: 0, games: 0, coder: 0, jobs: 0 };
  const day = Math.floor((NOW_MIN - ago) / 1440); // 0 = today, -1 = yesterday...
  const tod = ((NOW_MIN - ago) % 1440 + 1440) % 1440; // time of day in minutes
  if (day === 0 || ago < 120) {
    if (tod >= 570 && tod < 581) o.jobs = 55 + jit(ago, 1, 30);           // 09:30 wiki + triage
    if (tod >= 588 && tod < 593) o.chat = 88 + jit(ago, 2, 14);           // 09:48 garage shelves
    if (tod >= 595 && tod < 610 && rnd(Math.floor(ago * 2)) > 0.25) o.coder = 80 + jit(ago, 3, 30);
    if (tod >= 622) o.games = 71 + jit(ago, 4, 6);                         // 10:22 campaign GM
    if (tod >= 619 && tod < 622) o.chat = 92 + jit(ago, 5, 8);             // 10:19 chat turn
    if (tod >= 622 && rnd(Math.floor(ago * 4) + 9) > 0.15) o.games += 24 + jit(ago, 6, 6); // Dave
  }
  if (day < 0) {
    if (tod >= 120 && tod < 200) o.jobs = 45 + jit(ago, 7, 40);           // nightly wiki lint
    if (tod >= 420 && tod < 428) o.jobs = 70 + jit(ago, 8, 20);           // daily briefing
    if (tod >= 1140 && tod < 1320 && rnd(day * 3 + 1) > 0.3) o.games = 70 + jit(ago, 9, 20);
    if (tod >= 600 && tod < 780 && rnd(day * 5 + 2) > 0.4 && rnd(Math.floor(ago / 9)) > 0.4) o.coder = 75 + jit(ago, 10, 30);
    if (rnd(Math.floor(ago / 6) + day) > 0.93 && tod > 480) o.chat = 85 + jit(ago, 11, 20);
  }
  let s = 0;
  for (const a of ACT) { o[a.key] = Math.max(0, Math.min(100, o[a.key])); s += o[a.key]; }
  if (s > 98) for (const a of ACT) o[a.key] *= 98 / s;
  o.idle = rnd(Math.floor(ago * 3) + 77) * 2.5;
  return o;
}

// The calls in flight at a moment of the last hour, by name: the tooltip names work, it does
// not pretend to split one GPU's busy-ness between concurrent calls.
function inFlight(ago) {
  const t = NOW_MIN - ago, o = [];
  if (t >= 570 && t < 581) o.push(["jobs", "Wiki · Strix Halo article"], ["jobs", "Sorting the inbox"]);
  if (t >= 588 && t < 593) o.push(["chat", "Chat · “Garage shelf plan”"]);
  if (t >= 595 && t < 610) o.push(["coder", "Coder · jbrain2 · vitals ranges"]);
  if (t >= 619 && t < 622) o.push(["chat", "Chat · “What's on this week?”"]);
  if (t >= 622) o.push(["games", "Campaign GM · The Sunken Keep"], ["games", "Dave · thinking"]);
  return o;
}

function series(rangeMin, buckets) {
  const out = [];
  const step = rangeMin / buckets;
  const sub = Math.max(1, Math.min(12, Math.round(step / 0.5)));
  for (let i = 0; i < buckets; i++) {
    const ago = rangeMin - i * step;
    const acc = { chat: 0, games: 0, coder: 0, jobs: 0, idle: 0, peak: 0 };
    for (let j = 0; j < sub; j++) {
      const v = at(ago - (j * step) / sub);
      let tot = v.idle;
      for (const k of ["chat", "games", "coder", "jobs", "idle"]) acc[k] += v[k] / sub;
      for (const a of ACT) tot += v[a.key];
      acc.peak = Math.max(acc.peak, tot);
    }
    acc.ago = ago;
    out.push(acc);
  }
  return out;
}

function clock(ago) {
  const m = ((NOW_MIN - ago) % 1440 + 1440) % 1440;
  const h = Math.floor(m / 60), mm = Math.floor(m % 60);
  const hh = ((h + 11) % 12) + 1;
  return `${hh}:${String(mm).padStart(2, "0")}${h < 12 ? "a" : "p"}`;
}
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
function dayName(ago) { const d = Math.floor((NOW_MIN - ago) / 1440); return DAYS[((d % 7) + 7) % 7]; }

// Stacked area by activity, with a hover crosshair whose tooltip names who used the GPU.
function stacked(el, rangeMin, buckets, opts = {}) {
  const W = el.clientWidth || 340, H = opts.h || 120;
  const data = series(rangeMin, buckets);
  const x = (i) => (i / (buckets - 1)) * W;
  const y = (v) => H - (v / 100) * H;
  let svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="display:block;overflow:visible">`;
  for (const g of [25, 50, 75]) svg += `<line x1="0" x2="${W}" y1="${y(g)}" y2="${y(g)}" stroke="var(--border)" stroke-dasharray="2 4"/>`;
  if (opts.peak) {
    let p = "";
    data.forEach((d, i) => (p += `${i ? "L" : "M"}${x(i).toFixed(1)},${y(d.peak).toFixed(1)}`));
    svg += `<path d="${p}" fill="none" stroke="var(--text-3)" stroke-width="1" stroke-dasharray="1 2"/>`;
  }
  const base = data.map(() => 0);
  for (const a of ACT) {
    const top = data.map((d, i) => base[i] + d[a.key]);
    let p = "";
    top.forEach((v, i) => (p += `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`));
    for (let i = buckets - 1; i >= 0; i--) p += `L${x(i).toFixed(1)},${y(base[i]).toFixed(1)}`;
    svg += `<path d="${p}Z" fill="${a.color}" fill-opacity=".78" stroke="var(--surface)" stroke-width="1"/>`;
    top.forEach((v, i) => (base[i] = v));
  }
  svg += `<line x1="0" x2="${W}" y1="${H}" y2="${H}" stroke="var(--border)"/>`;
  svg += `<g class="xh" style="display:none"><line y1="0" y2="${H}" stroke="var(--text-2)" stroke-width="1"/></g></svg>`;
  el.innerHTML = svg + `<div class="tip" style="display:none"></div>`;
  const tip = el.querySelector(".tip"), xh = el.querySelector(".xh");
  const show = (i) => {
    const d = data[i];
    xh.style.display = ""; xh.querySelector("line").setAttribute("x1", x(i)); xh.querySelector("line").setAttribute("x2", x(i));
    const tot = ACT.reduce((s, a) => s + d[a.key], d.idle);
    const named = rangeMin <= 60 ? inFlight(d.ago) : null;
    const rows = named ? named.map(([k, n]) => `<div><i style="background:${C(k)}"></i>${n}</div>`).join("")
      : ACT.filter((a) => d[a.key] >= 1).map((a) => `<div><i style="background:${a.color}"></i>${a.name}<b>${Math.round(d[a.key])}%</b></div>`).join("");
    const when = rangeMin > 1440 ? `${dayName(d.ago)} ${clock(d.ago)}` : clock(d.ago);
    tip.innerHTML = `<p><b>${when}</b> · ${Math.round(tot)}% busy${opts.peak ? ` · peak ${Math.round(d.peak)}%` : ""}</p>${rows || '<div class="dim">idle</div>'}`;
    tip.style.display = "";
    tip.style.left = Math.min(Math.max(x(i) - 80, 0), W - 190) + "px";
  };
  el.onmousemove = (e) => { const r = el.getBoundingClientRect(); show(Math.round(((e.clientX - r.left) / W) * (buckets - 1))); };
  if (opts.pin != null) show(Math.round(opts.pin * (buckets - 1)));
  else el.onmouseleave = () => { tip.style.display = "none"; xh.style.display = "none"; };
  return data;
}

// Plain GPU line (one series, like today) for the lanes option.
function line(el, rangeMin, buckets, opts = {}) {
  const W = el.clientWidth || 340, H = opts.h || 80;
  const data = series(rangeMin, buckets);
  const tot = (d) => ACT.reduce((s, a) => s + d[a.key], d.idle);
  let p = "", f = "";
  data.forEach((d, i) => { const X = (i / (buckets - 1)) * W, Y = H - (tot(d) / 100) * H; p += `${i ? "L" : "M"}${X.toFixed(1)},${Y.toFixed(1)}`; });
  f = p + `L${W},${H}L0,${H}Z`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="display:block">
    <line x1="0" x2="${W}" y1="${H / 2}" y2="${H / 2}" stroke="var(--border)" stroke-dasharray="2 4"/>
    <path d="${f}" fill="var(--amber-tint)"/><path d="${p}" fill="none" stroke="var(--amber)" stroke-width="1.5"/>
    <line x1="0" x2="${W}" y1="${H}" y2="${H}" stroke="var(--border)"/>
    ${opts.mark != null ? `<line x1="${opts.mark * W}" x2="${opts.mark * W}" y1="0" y2="${H}" stroke="var(--text-2)"/>` : ""}</svg>`;
}

// Tiny live tokens/sec sparkline for running rows.
function spark(el, seed, n = 40, color = "var(--steel)") {
  const W = el.clientWidth || 70, H = el.clientHeight || 18;
  let p = "";
  for (let i = 0; i < n; i++) { const v = 0.55 + (rnd(seed * 31 + i) - 0.5) * 0.4; p += `${i ? "L" : "M"}${((i / (n - 1)) * W).toFixed(1)},${(H - v * H).toFixed(1)}`; }
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}"><path d="${p}" fill="none" stroke="${color}" stroke-width="1.5"/></svg>`;
}

function legend(el) {
  el.innerHTML = ACT.map((a) => `<span><i style="background:${a.color}"></i>${a.name}</span>`).join("");
}

function axis(el, rangeMin, ticks) {
  el.innerHTML = ticks.map((t) => `<span>${t}</span>`).join("");
}

// ---- shared pieces of the three options -------------------------------------------------

function topbar(title = "Box vitals", back = "‹") {
  const bars = [4, 6, 5, 8, 7, 12, 16, 18, 19, 18, 19, 20].map((h) => `<i style="height:${h}px"></i>`).join("");
  return `<div class="topbar"><button class="back">${back}</button><div class="ttl">${title}</div><div class="meter">${bars}</div><span class="meterpct">96%</span></div>`;
}

function rangeSegs(on) {
  return `<div class="segs r5">${["15m", "1h", "6h", "24h", "7d"].map((r) => `<button class="${r === on ? "on" : ""}">${r}</button>`).join("")}</div>`;
}

const C = (k) => ACT.find((a) => a.key === k).color;

// The running call that pins the GPU in Jeff's screenshot, named the way the new page would.
function runningGM(chev = true) {
  return `<div class="call"><span class="st" style="background:${C("games")}"></span><div class="bd2">
    <div class="what"><span class="pulse"></span><span class="t">Campaign GM · narrating</span><span class="el">6m 53s</span></div>
    <div class="where">The Sunken Keep · round 14</div>
    <div class="why">Writing the GM's reply to the party's turn</div>
    <div class="live"><span class="sp" data-spark="3" data-c="var(--amber)"></span><span class="phase">writing · <b style="color:var(--text)">31 tok/s</b></span></div>
    <div class="nums"><span><b>38.2k</b> in · 92% cached</span><span><b>1,212</b> out</span><span>qwen4-35b · GPU</span></div>
  </div>${chev ? '<span class="chev">›</span>' : ""}</div>`;
}
function runningDave(chev = true) {
  return `<div class="call"><span class="st" style="background:${C("games")}"></span><div class="bd2">
    <div class="what"><span class="pulse"></span><span class="t">Dave · thinking</span><span class="el">3s</span></div>
    <div class="where">GrowBot creature · Bleepbloop City</div>
    <div class="why">Choosing its next move · think 215 this hour</div>
    <div class="live"><span class="sp" data-spark="7" data-c="var(--amber)"></span><span class="phase">reading prompt · <b style="color:var(--text)">1.9k/2.1k</b></span></div>
    <div class="nums"><span><b>2.1k</b> in · 97% cached</span><span>avg <b>88</b> out</span><span>qwen4-35b · GPU</span></div>
  </div>${chev ? '<span class="chev">›</span>' : ""}</div>`;
}
function settled(k, what, where, why, nums, el, extra = "") {
  return `<div class="call compact"><span class="st" style="background:${C(k)}"></span><div class="bd2">
    <div class="what"><span class="t">${what}</span>${extra}<span class="el dim">${el}</span></div>
    <div class="where">${where}</div>${why ? `<div class="why">${why}</div>` : ""}
    <div class="nums">${nums}</div></div><span class="chev">›</span></div>`;
}

// Level 2: one call, whichever option leads to it.
function detailBody() {
  return `
  <div class="card" style="display:flex;flex-direction:column;gap:6px">
    <div style="display:flex;align-items:center;gap:8px"><span class="pulse"></span><span class="sm dim">Running · 6m 53s · started 10:22a</span><span class="badge n" style="margin-left:auto">Games</span></div>
    <div style="font-size:var(--fs-title);font-weight:500">Campaign GM · narrating</div>
    <div class="sm">The Sunken Keep · round 14 <span class="link">Open campaign ›</span></div>
    <div class="sm dim">Writing the GM's reply to the party's turn. Started by seat 2's move ("we force the drowned door").</div>
  </div>
  <div class="sec">Where the time went</div>
  <div class="card" style="display:flex;flex-direction:column;gap:10px">
    <div class="phases"><i style="flex:.4;background:var(--text-3)"></i><i style="flex:93;background:var(--steel)"></i><i style="flex:320;background:var(--amber)"></i></div>
    <div class="phl"><span>waited 0.4s</span><span>read prompt 1m 33s</span><span>writing 5m 20s…</span></div>
    <div class="metrics">
      <div><span>Prompt in</span><b>38,204</b></div><div><span>Reused cache</span><b>92%</b></div><div><span>Read speed</span><b>410 t/s</b></div>
      <div><span>Written</span><b>1,212</b></div><div><span>Write speed</span><b>31 t/s</b></div><div><span>First word</span><b>1m 34s</b></div>
    </div>
    <div><div class="micro dim3" style="margin-bottom:3px">Write speed, this call</div><div class="sp" data-spark="11" data-c="var(--amber)" style="width:100%;height:26px"></div></div>
  </div>
  <div class="sec">Ran on</div>
  <div class="card"><dl class="kv" style="margin:0">
    <dt>Model</dt><dd>qwen4-35b-a3b-q8e <span class="dim">· on the GPU</span></dd>
    <dt>Effort</dt><dd>medium <span class="dim">· 64k window, 41% used</span></dd>
    <dt>Feature</dt><dd>Campaigns <span class="dim">· rpg runner, GM persona</span></dd>
    <dt>Process</dt><dd>api</dd>
  </dl></div>
  <div class="sec">Calls in this GM turn</div>
  <div class="card rounds">
    <div><span class="num">1</span><span><b>Rules check</b> · referee</span><span>4.1k → 210 · 9s</span></div>
    <div><span class="num">2</span><span><b>Narrating</b> · this call</span><span>38.2k → 1,212… </span></div>
  </div>
  <div style="display:flex;gap:8px"><button class="btn block">Show the prompt</button></div>`;
}

function hydrate(root = document) {
  root.querySelectorAll("[data-spark]").forEach((e) => spark(e, +e.dataset.spark, 40, e.dataset.c));
}
