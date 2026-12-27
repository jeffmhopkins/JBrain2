// Shared mock code for the health-tabs directions: icons, made-up but plausible data, charts,
// and a tiny per-phone state machine so the tabs, spans, filters and sheets are clickable.
const P = {
  cam: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.6"/>',
  scale: '<rect x="4" y="4" width="16" height="16" rx="4"/><path d="M9 9a4 4 0 0 1 6 0l-3 3"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  next: '<path d="M9 5l7 7-7 7"/>',
  more: '<circle cx="12" cy="5" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="12" cy="19" r="1"/>',
  check: '<path d="M5 12l5 5 9-10"/>',
  chev: '<path d="M9 5l7 7-7 7"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
  flame: '<path d="M12 3c1 4 5 5.5 5 10a5 5 0 0 1-10 0c0-2.5 1.5-3.5 2-5 1 1.5 1.5 2 2 2 0-3 0-5 1-7z"/>',
  heart: '<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/>',
  fork: '<path d="M7 3v8M5 3v5a2 2 0 0 0 4 0V3M7 11v10M17 3c-2 0-3 2-3 5v4h3v9"/>',
  trash: '<path d="M5 7h14M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  watch: '<rect x="7" y="6" width="10" height="12" rx="3"/><path d="M9 6l1-3h4l1 3M9 18l1 3h4l1-3"/>',
  wifi: '<path d="M3 9a14 14 0 0 1 18 0M6 12.5a9 9 0 0 1 12 0M9.5 16a4 4 0 0 1 5 0"/>',
  bat: '<rect x="3" y="8" width="16" height="9" rx="2"/><path d="M21 11v3"/>',
  gallery: '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M4 16l5-5 4 4 3-3 4 4"/>',
};
const ic = (n, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24">${P[n]}</svg>`;
const sbar = (t = '12:29') => `<div class="sbar"><span>${t}</span><span class="r">${ic('wifi')}${ic('bat')}</span></div>`;
const fmt = (n) => Math.round(n).toLocaleString('en-US');
const hm = (h) => `${Math.floor(h)}h ${String(Math.round((h % 1) * 60)).padStart(2, '0')}m`;

// --- A year of days ending today (Dec 27). Index N-1 is today, still being lived.
const N = 365;
const day0 = new Date(2026, 11, 27);
const dateOf = (i) => { const d = new Date(day0); d.setDate(d.getDate() - (N - 1 - i)); return d; };
const short = (d) => d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
function rng(seed) { let s = seed; return () => ((s = (s * 9301 + 49297) % 233280) / 233280); }
const R = rng(7);
const D = Array.from({ length: N }, (_, i) => {
  const d = dateOf(i); const wk = d.getDay() === 0 || d.getDay() === 6; const hol = i >= N - 7 && i <= N - 4;
  const sleep = Math.max(5.2, Math.min(8.9, 7.1 + (R() - 0.5) * 1.8 + (wk ? 0.5 : 0) - (hol ? 0.7 : 0)));
  const eaten = R() < 0.06 ? null : Math.round(2080 + (R() - 0.5) * 900 + (wk ? 250 : 0) + (hol ? 800 : 0));
  const burned = Math.round(2520 + (R() - 0.5) * 520 + (wk ? 180 : -40));
  const trend = 191.4 - i * 0.0205 + (hol ? 0.6 : 0);
  const weight = R() < 0.2 ? null : +(trend + (R() - 0.5) * 1.8).toFixed(1);
  return { d, sleep: +sleep.toFixed(2), eaten, burned, weight, rhr: Math.round(57 + (R() - 0.5) * 6 + (hol ? 3 : 0)) };
});
// Today so far.
Object.assign(D[N - 1], { sleep: 7.2, eaten: 800, burned: 1640, weight: 183.4, rhr: 58 });
D[N - 2].weight = 183.8;
const avg7 = (vals) => vals.map((_, i) => { const w = vals.slice(Math.max(0, i - 6), i + 1).filter((x) => x != null); return w.length ? w.reduce((a, b) => a + b, 0) / w.length : null; });
const WAVG = avg7(D.map((x) => x.weight));
const TODAY = { sleep: 7.2, bed: '11:18 PM', wake: '6:30 AM', stages: { deep: 1.4, rem: 1.6, light: 3.85, awake: 0.35 }, eaten: 800, burned: 1640, active: 420, weight: 183.4, avg: WAVG[N - 1], rhr: 58 };
const SPANS = [['1W', 7], ['1M', 30], ['6W', 42], ['3M', 90], ['1Y', 365]];

const MEALS = [
  { when: 'Breakfast', t: '7:40 AM', img: 'steak', name: 'Steak and eggs, greens', k: 610, sub: '42 g protein' },
  { when: 'Snack', t: '10:15 AM', img: null, name: 'Latte, 16 oz', k: 190, sub: 'remembered' },
  { when: 'Lunch', t: '12:29 PM', img: 'sausage', name: null, k: null, sub: null },
];
const mealRow = (m) => `<div class="when">${m.when} · ${m.t}</div>
  <div class="card meal" data-act="sheet" data-sheet="meal">${m.img ? `<img class="thumb" src="../img/${m.img}.jpg">` : `<div class="thumb" style="display:grid;place-items:center;color:var(--text-3)">${ic('gallery')}</div>`}
  ${m.name ? `<div class="t"><div class="ell">${m.name}</div><div class="sm dim">${m.sub}</div></div><div class="k">${m.k}</div>` : `<div class="t"><div class="pending" style="height:14px;border-radius:6px;width:70%"></div><div class="sm dim" style="margin-top:6px">Estimating…</div></div>`}</div>`;

// --- Log entries, newest first.
const LOG = [
  { day: 'Today', t: '12:29 PM', kind: 'meal', img: 'sausage', title: 'Lunch', sub: 'Estimating…', v: '–' },
  { day: 'Today', t: '', kind: 'burn', title: 'Burned so far', sub: 'Health Connect · watch', v: '1,640', u: 'kcal' },
  { day: 'Today', t: '10:15 AM', kind: 'meal', img: null, title: 'Latte, 16 oz', sub: 'Snack · remembered', v: '190', u: 'kcal' },
  { day: 'Today', t: '7:40 AM', kind: 'meal', img: 'steak', title: 'Steak and eggs, greens', sub: 'Breakfast', v: '610', u: 'kcal' },
  { day: 'Today', t: '6:55 AM', kind: 'weight', title: 'Weigh-in', sub: 'Typed', v: '183.4', u: 'lb' },
  { day: 'Today', t: '', kind: 'sleep', title: 'Slept 7h 12m', sub: '11:18 PM – 6:30 AM · watch', v: '7.2', u: 'h' },
  { day: 'Yesterday', t: '', kind: 'burn', title: 'Burned', sub: 'all day · Health Connect · watch', v: '2,690', u: 'kcal' },
  { day: 'Yesterday', t: '7:05 PM', kind: 'meal', img: 'pizza', title: 'Pizza, side salad', sub: 'Dinner · fixed by you', v: '880', u: 'kcal' },
  { day: 'Yesterday', t: '12:50 PM', kind: 'meal', img: 'caesar', title: 'Caesar salad, chicken', sub: 'Lunch', v: '670', u: 'kcal' },
  { day: 'Yesterday', t: '8:05 AM', kind: 'meal', img: 'salmon', title: 'Salmon, avocado toast', sub: 'Breakfast', v: '540', u: 'kcal' },
  { day: 'Yesterday', t: '6:50 AM', kind: 'weight', title: 'Weigh-in', sub: 'Typed', v: '183.8', u: 'lb' },
  { day: 'Yesterday', t: '', kind: 'sleep', title: 'Slept 6h 05m', sub: '12:36 AM – 6:41 AM · watch', v: '6.1', u: 'h' },
];
const KIND_ICON = { meal: 'fork', burn: 'flame', weight: 'scale', sleep: 'moon' };
const FILTERS = [['all', 'All'], ['meal', 'Meals'], ['weight', 'Weight'], ['sleep', 'Sleep'], ['burn', 'Burned']];

// --- Charts. Every chart takes a slice of D and draws on the same x scale, so stacked charts
// line up day for day.
const X = (i, n, w, l = 30, r = 6) => l + (n <= 1 ? 0 : (i / (n - 1)) * (w - l - r));
function grid(lo, hi, y, w, fmtv = (v) => v, l = 30) {
  return [lo, (lo + hi) / 2, hi].map((v) => `<line x1="${l}" x2="${w - 6}" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)"/><text x="0" y="${y(v) + 4}" font-size="11" fill="var(--text-3)">${fmtv(v)}</text>`).join('');
}
function dates(sl, w, h, l = 30) {
  const n = sl.length; const at = [0, Math.round((n - 1) / 2), n - 1];
  return at.map((i, k) => `<text x="${X(i, n, w, l)}" y="${h - 3}" font-size="11" fill="var(--text-3)" text-anchor="${k === 0 ? 'start' : k === 2 ? 'end' : 'middle'}">${k === 2 ? 'Today' : short(sl[i].d)}</text>`).join('');
}
function weightChart(sl, { w = 360, h = 150, axis = true, cursor } = {}) {
  const off = N - sl.length; const vals = sl.map((x) => x.weight).filter((v) => v != null);
  const av = WAVG.slice(off);
  const lo = Math.floor(Math.min(...vals) - 0.5), hi = Math.ceil(Math.max(...vals) + 0.5);
  const y = (v) => 8 + (1 - (v - lo) / (hi - lo)) * (h - (axis ? 30 : 14));
  const n = sl.length; const r = n > 120 ? 1.4 : 2.4;
  const dots = sl.map((x, i) => x.weight == null ? '' : `<circle cx="${X(i, n, w)}" cy="${y(x.weight)}" r="${r}" fill="var(--text-3)" opacity=".75"/>`).join('');
  const line = av.map((v, i) => v == null ? '' : `${i ? 'L' : 'M'}${X(i, n, w).toFixed(1)},${y(v).toFixed(1)}`).join('');
  return `<svg class="chart" viewBox="0 0 ${w} ${h}">${grid(lo, hi, y, w, (v) => v.toFixed(0))}${dots}<path d="${line}" fill="none" stroke="var(--steel)" stroke-width="2.5" stroke-linecap="round"/><circle cx="${X(n - 1, n, w)}" cy="${y(av[n - 1])}" r="4.5" fill="var(--steel)"/>${cursorLine(cursor, n, w, h)}${axis ? dates(sl, w, h) : ''}</svg>`;
}
function weekly(sl, key) {
  const out = []; for (let e = sl.length; e > 0; e -= 7) { const s = Math.max(0, e - 7); const v = sl.slice(s, e).map((x) => x[key]).filter((x) => x != null); out.unshift({ s, len: e - s, v: v.length ? v.reduce((a, b) => a + b, 0) / v.length : null }); } return out;
}
function calChart(sl, { w = 360, h = 150, axis = true, cursor } = {}) {
  const n = sl.length; const daily = n <= 90; const hi = 3600;
  const y = (k) => 8 + (1 - k / hi) * (h - (axis ? 30 : 14));
  const bw = (w - 36) / (daily ? n : Math.ceil(n / 7));
  const ys = [1000, 2000, 3000].map((k) => `<line x1="30" x2="${w - 6}" y1="${y(k)}" y2="${y(k)}" stroke="var(--border)"/><text x="0" y="${y(k) + 4}" font-size="11" fill="var(--text-3)">${k / 1000}k</text>`).join('');
  let bars = ''; let burn = '';
  if (daily) {
    bars = sl.map((x, i) => x.eaten == null ? '' : `<rect x="${30 + i * bw + Math.min(1.5, bw * .2)}" y="${y(x.eaten)}" width="${Math.max(1, bw - Math.min(3, bw * .4))}" height="${y(0) - y(x.eaten)}" rx="${Math.min(2.5, bw / 4)}" fill="var(--amber)" opacity="${i === n - 1 ? .45 : .85}"/>`).join('');
    burn = sl.map((x, i) => `${i ? 'L' : 'M'}${(30 + (i + .5) * bw).toFixed(1)},${y(x.burned).toFixed(1)}`).join('');
  } else {
    const we = weekly(sl, 'eaten'), wb = weekly(sl, 'burned');
    bars = we.map((x, k) => x.v == null ? '' : `<rect x="${30 + k * bw + 1}" y="${y(x.v)}" width="${bw - 2}" height="${y(0) - y(x.v)}" rx="2" fill="var(--amber)" opacity=".85"/>`).join('');
    burn = wb.map((x, k) => `${k ? 'L' : 'M'}${(30 + (k + .5) * bw).toFixed(1)},${y(x.v).toFixed(1)}`).join('');
  }
  return `<svg class="chart" viewBox="0 0 ${w} ${h}">${ys}${bars}<path d="${burn}" fill="none" stroke="var(--rose)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>${cursorLine(cursor, n, w, h, true)}${axis ? dates(sl, w, h) : ''}</svg>`;
}
function sleepChart(sl, { w = 360, h = 120, axis = true, cursor } = {}) {
  const n = sl.length; const daily = n <= 90; const lo = 4, hi = 10;
  const y = (v) => 8 + (1 - (v - lo) / (hi - lo)) * (h - (axis ? 30 : 14));
  const vals = daily ? sl.map((x) => x.sleep) : weekly(sl, 'sleep').map((x) => x.v);
  const bw = (w - 36) / vals.length;
  const ys = [6, 8].map((v) => `<line x1="30" x2="${w - 6}" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)"/><text x="0" y="${y(v) + 4}" font-size="11" fill="var(--text-3)">${v}h</text>`).join('');
  const bars = vals.map((v, i) => `<rect x="${30 + i * bw + Math.min(1.5, bw * .2)}" y="${y(v)}" width="${Math.max(1, bw - Math.min(3, bw * .4))}" height="${y(lo) - y(v)}" rx="${Math.min(2.5, bw / 4)}" fill="var(--violet)" opacity=".8"/>`).join('');
  return `<svg class="chart" viewBox="0 0 ${w} ${h}">${ys}${bars}${cursorLine(cursor, n, w, h, true)}${axis ? dates(sl, w, h) : ''}</svg>`;
}
function cursorLine(i, n, w, h, bars) {
  if (i == null) return '';
  const x = bars ? 30 + (i + .5) * ((w - 36) / n) : X(i, n, w);
  return `<line x1="${x}" x2="${x}" y1="2" y2="${h - 14}" stroke="var(--text-2)" stroke-width="1" stroke-dasharray="3 3"/>`;
}
function spark(vals, color, w = 120, h = 36) {
  const v = vals.filter((x) => x != null); const lo = Math.min(...v), hi = Math.max(...v);
  const y = (x) => 3 + (1 - (x - lo) / (hi - lo || 1)) * (h - 6);
  const p = vals.map((x, i) => x == null ? '' : `${i ? 'L' : 'M'}${(i / (vals.length - 1) * w).toFixed(1)},${y(x).toFixed(1)}`).join('');
  return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:${h}px;display:block"><path d="${p}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round"/></svg>`;
}
// The night as a ring of its stages, a composition, not progress toward anything.
function stageRing(st, size = 104) {
  const tot = st.deep + st.rem + st.light + st.awake; const r = size / 2 - 8, c = 2 * Math.PI * r; let o = 0;
  const seg = (v, col) => { const l = (v / tot) * c; const s = `<circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${col}" stroke-width="10" stroke-dasharray="${Math.max(0, l - 3)} ${c}" stroke-dashoffset="${-o}" transform="rotate(-90 ${size / 2} ${size / 2})"/>`; o += l; return s; };
  return `<svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}">${seg(st.deep, 'var(--violet)')}${seg(st.rem, 'color-mix(in srgb, var(--violet) 60%, var(--steel))')}${seg(st.light, 'color-mix(in srgb, var(--violet) 35%, var(--surface-2))')}${seg(st.awake, 'var(--amber)')}</svg>`;
}
const stageBar = (st) => { const t = st.deep + st.rem + st.light + st.awake; return `<div class="stagebar"><i class="st-deep" style="width:${st.deep / t * 100}%"></i><i class="st-rem" style="width:${st.rem / t * 100}%"></i><i class="st-light" style="width:${st.light / t * 100}%"></i><i class="st-awake" style="width:${st.awake / t * 100}%"></i></div>`; };
const stageLegend = (st) => `<div class="legend2"><span><i class="st-deep"></i>Deep ${hm(st.deep)}</span><span><i class="st-rem"></i>REM ${hm(st.rem)}</span><span><i class="st-light"></i>Light ${hm(st.light)}</span><span><i class="st-awake"></i>Awake ${Math.round(st.awake * 60)}m</span></div>`;

// --- Sheets every direction shares.
const SHEETS = {
  meal: () => `<div class="lab">Lunch · 12:29 PM</div><div class="row"><div class="big grow">740<small>kcal</small></div><span class="chip green">${ic('check')}Saved</span></div>
    <div class="macros"><div class="macro"><b>28 g</b><span>protein</span></div><div class="macro"><b>38 g</b><span>carbs</span></div><div class="macro"><b>54 g</b><span>fat</span></div></div>
    <div class="items">${[['Sausage, sliced', 130, 430], ['Almonds', 35, 205], ['Grapes', 100, 70], ['Cantaloupe', 100, 35]].map(([n, g, k]) => `<div class="item"><div class="nm">${n}<div class="g">~${g} g</div></div><div class="k">${k}</div><span class="dim3">${ic('chev')}</span></div>`).join('')}</div>
    <div class="note" style="padding-top:0">The same estimate and fix-a-line sheets as today's Food screen.</div>`,
  sleep: () => `<div class="lab">Last night · from the watch</div><div class="row"><div class="big grow">7h 12m</div><span class="chip">11:18 PM – 6:30 AM</span></div>
    ${stageBar(TODAY.stages)}${stageLegend(TODAY.stages)}
    <div><div class="rowk"><span class="dim">Resting heart rate</span><span>58 bpm</span></div><div class="rowk"><span class="dim">Source</span><span>Health Connect</span></div></div>
    <div class="row" style="gap:8px"><button class="btn ghost" style="flex:1">Edit times</button><button class="btn danger" style="flex:1">${ic('trash')}Delete night</button></div>`,
  burn: () => `<div class="lab">Burned · today so far</div><div class="row"><div class="big grow">1,640<small>kcal</small></div><span class="chip">Health Connect</span></div>
    <div><div class="rowk"><span class="dim">Active</span><span>420 kcal</span></div><div class="rowk"><span class="dim">Resting (estimated)</span><span>1,220 kcal</span></div><div class="rowk"><span class="dim">Steps</span><span>6,240</span></div></div>
    <div class="note" style="padding:0">Read from Health Connect; correct it on the watch, not here.</div>`,
  weight: () => `<div class="lab">Weight · now</div><div class="row" style="justify-content:center;gap:14px"><div class="stepper"><button>−</button></div><div style="font-size:64px;font-weight:300;letter-spacing:-.02em">183.4</div><div class="stepper"><button>+</button></div></div>
    <div class="note" style="padding:0">Last weighed 6:55 AM · each tap is 0.2 lb · tap the number to type it</div><button class="btn primary block">Save weight</button>`,
};

// --- The phone shell. Each phone keeps its own state; `render` comes from the direction.
const STATE = {};
function phone(id, opts) {
  STATE[id] = { tab: 'today', span: 2, filter: 'all', sheet: null, cursor: null, ...opts };
  draw(id);
}
function draw(id) {
  const s = STATE[id]; const el = document.getElementById(id); el.dataset.theme = s.theme || 'dark';
  const title = s.title || 'Body';
  const right = s.tab === 'today' ? `<button class="ibtn">${ic('back')}</button><button class="ibtn" style="color:var(--text-3)">${ic('next')}</button>` : `<button class="ibtn">${ic('more')}</button>`;
  el.innerHTML = `${sbar(s.clock)}<div class="topbar"><button class="ibtn">${ic('back')}</button><span class="ttl">${title}</span>${right}</div>
    <div class="tabs" role="tablist">${[['today', 'Today'], ['trends', 'Trends'], ['log', 'Log']].map(([k, l]) => `<button role="tab" class="${s.tab === k ? 'on' : ''}" data-act="tab" data-v="${k}">${l}</button>`).join('')}</div>
    ${RENDER[s.tab](s)}
    ${s.sheet ? `<div class="scrim" data-act="close"></div><div class="sheet"><div class="grab"></div>${SHEETS[s.sheet]()}</div>` : ''}`;
}
document.addEventListener('click', (e) => {
  const t = e.target.closest('[data-act]'); if (!t) return; const ph = t.closest('.phone'); if (!ph) return; const s = STATE[ph.id];
  const a = t.dataset.act;
  if (a === 'tab') { s.tab = t.dataset.v; s.sheet = null; }
  if (a === 'span') s.span = +t.dataset.v;
  if (a === 'filter') s.filter = t.dataset.v;
  if (a === 'sheet') s.sheet = t.dataset.sheet;
  if (a === 'close') s.sheet = null;
  if (a === 'set') s[t.dataset.k] = t.dataset.v;
  if (a === 'cursor') { const r = t.getBoundingClientRect(); const n = SPANS[s.span][1]; s.cursor = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left) / r.width * 360 - 30) / ((360 - 36) / n) - .5))); }
  draw(ph.id);
});
const spanSeg = (s) => `<div class="seg">${SPANS.map(([l], i) => `<button class="${s.span === i ? 'on' : ''}" data-act="span" data-v="${i}">${l}</button>`).join('')}</div>`;
const slice = (s) => D.slice(N - SPANS[s.span][1]);
const mean = (a) => { const v = a.filter((x) => x != null); return v.length ? v.reduce((x, y) => x + y, 0) / v.length : null; };
const chipsBar = (s) => `<div class="chips">${FILTERS.map(([k, l]) => `<button class="${s.filter === k ? 'on' : ''}" data-act="filter" data-v="${k}">${l}</button>`).join('')}</div>`;
const logIco = (e) => e.img ? `<img class="ico" src="../img/${e.img}.jpg">` : `<div class="ico ${e.kind}">${ic(KIND_ICON[e.kind])}</div>`;
let RENDER = {};
const when = (e) => (e.t ? `${e.t} · ${e.sub}` : e.sub);
