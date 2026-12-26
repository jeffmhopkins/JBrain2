// Shared mock helpers: icons, the status bar, and the SVG charts. Data is made up but plausible.
const P = {
  cam: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.6"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  scale: '<rect x="4" y="4" width="16" height="16" rx="4"/><path d="M9 9a4 4 0 0 1 6 0l-3 3"/>',
  barcode: '<path d="M4 6v12M7 6v12M10 6v12M14 6v12M16 6v12M20 6v12"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  more: '<circle cx="12" cy="5" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="12" cy="19" r="1"/>',
  check: '<path d="M5 12l5 5 9-10"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  chev: '<path d="M9 5l7 7-7 7"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  send: '<path d="M4 12l16-8-6 16-3-7z"/>',
  chart: '<path d="M4 19h16M7 16v-5M12 16V7M17 16v-8"/>',
  flash: '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
  gallery: '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M4 16l5-5 4 4 3-3 4 4"/>',
  wifi: '<path d="M3 9a14 14 0 0 1 18 0M6 12.5a9 9 0 0 1 12 0M9.5 16a4 4 0 0 1 5 0"/>',
  bat: '<rect x="3" y="8" width="16" height="9" rx="2"/><path d="M21 11v3"/>',
  spark: '<path d="M12 3v5M12 16v5M3 12h5M16 12h5M6 6l3 3M15 15l3 3M18 6l-3 3M9 15l-3 3"/>',
  undo: '<path d="M9 7L4 12l5 5M4 12h11a5 5 0 0 1 0 10h-2"/>',
};
const ic = (n, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24">${P[n]}</svg>`;
const sbar = (t = '12:29') => `<div class="sbar"><span>${t}</span><span class="r">${ic('wifi')}${ic('bat')}</span></div>`;

// Weight: six weeks (Nov 15 to Dec 26) of daily weigh-ins that bounce on water, drifting down,
// with a bump over the Dec 21-24 holidays. Shifted so today's 7-day average reads 183.8.
function weightSeries(n = 42, seed = 3) {
  let s = seed; const r = () => ((s = (s * 9301 + 49297) % 233280) / 233280);
  const out = [];
  for (let i = 0; i < n; i++) { const bump = i >= 37 ? 1.4 - (i - 37) * 0.22 : 0; out.push(186.9 - 0.095 * i + bump + (r() - 0.5) * 1.8); }
  const a = avg7(out); const k = 183.8 - a[a.length - 1];
  const v = out.map((x) => +(x + k).toFixed(1)); v[n - 1] = 183.4; v[n - 2] = 183.8; return v;
}
var avg7 = (a) => a.map((_, i) => { const w = a.slice(Math.max(0, i - 6), i + 1); return w.reduce((x, y) => x + y, 0) / w.length; });
function calSeries(n = 42, seed = 11) {
  let s = seed; const r = () => ((s = (s * 9301 + 49297) % 233280) / 233280);
  return Array.from({ length: n }, (_, i) => Math.round(2050 + (r() - 0.5) * 900 + (i % 7 === 0 || i % 7 === 6 ? 250 : 0) + (i >= 36 && i <= 39 ? 800 : 0)));
}

// Line chart: raw points as dots, the 7-day average as the line. No goal line: none is set.
function weightChart(vals, { w = 360, h = 170, from } = {}) {
  const a = avg7(vals); const lo = Math.floor(Math.min(...vals) - 1), hi = Math.ceil(Math.max(...vals) + 1);
  const x = (i) => 30 + (i / (vals.length - 1)) * (w - 40), y = (v) => 10 + (1 - (v - lo) / (hi - lo)) * (h - 34);
  const grid = [lo, Math.round((lo + hi) / 2), hi].map((v) => `<line x1="30" x2="${w - 6}" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)"/><text x="0" y="${y(v) + 4}" font-size="11" fill="var(--text-3)">${v}</text>`).join('');
  const dots = vals.map((v, i) => `<circle cx="${x(i)}" cy="${y(v)}" r="2.6" fill="var(--text-3)" opacity=".7"/>`).join('');
  const line = a.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
  const names = from ? ['Nov 26', 'Dec 6', 'Dec 16', 'Dec 26'] : ['Nov 15', 'Nov 29', 'Dec 13', 'Dec 26'];
  const labels = [0, 0.33, 0.66, 1].map((f, k) => [Math.round((vals.length - 1) * f), names[k]])
    .map(([i, t], k) => `<text x="${x(i)}" y="${h - 4}" font-size="11" fill="var(--text-3)" text-anchor="${k === 0 ? 'start' : k === 3 ? 'end' : 'middle'}">${t}</text>`).join('');
  return `<svg class="chart" viewBox="0 0 ${w} ${h}">${grid}${dots}<path d="${line}" fill="none" stroke="var(--steel)" stroke-width="2.5" stroke-linecap="round"/><circle cx="${x(vals.length - 1)}" cy="${y(a[a.length - 1])}" r="5" fill="var(--steel)"/>${labels}</svg>`;
}
// Bars: each day's calories, the weekly average as a stepped line.
function calChart(vals, { w = 360, h = 150, n = 28 } = {}) {
  const v = vals.slice(-n); const hi = 3400; const bw = (w - 40) / v.length;
  const y = (k) => 8 + (1 - k / hi) * (h - 30);
  const grid = [1000, 2000, 3000].map((k) => `<line x1="30" x2="${w - 6}" y1="${y(k)}" y2="${y(k)}" stroke="var(--border)"/><text x="0" y="${y(k) + 4}" font-size="11" fill="var(--text-3)">${k / 1000}k</text>`).join('');
  const bars = v.map((k, i) => `<rect x="${30 + i * bw + 1.5}" y="${y(k)}" width="${bw - 3}" height="${y(0) - y(k)}" rx="2.5" fill="var(--amber)" opacity="${i === v.length - 1 ? 0.45 : 0.85}"/>`).join('');
  let step = '';
  for (let wk = 0; wk < v.length / 7; wk++) { const s = v.slice(wk * 7, wk * 7 + 7); const m = s.reduce((a, b) => a + b, 0) / s.length; step += `<line x1="${30 + wk * 7 * bw}" x2="${30 + (wk * 7 + s.length) * bw}" y1="${y(m)}" y2="${y(m)}" stroke="var(--text)" stroke-width="2" opacity=".7"/>`; }
  const labs = [[0, 'Nov 29'], [v.length - 1, 'Today']].map(([i, t], k) => `<text x="${30 + i * bw + (k ? bw : 0)}" y="${h - 4}" font-size="11" fill="var(--text-3)" text-anchor="${k ? 'end' : 'start'}">${t}</text>`).join('');
  return `<svg class="chart" viewBox="0 0 ${w} ${h}">${grid}${bars}${step}${labs}</svg>`;
}
document.querySelectorAll('[data-sbar]').forEach((el) => { el.outerHTML = sbar(el.dataset.sbar || undefined); });
document.querySelectorAll('[data-ic]').forEach((el) => { el.outerHTML = ic(el.dataset.ic, el.className || 'ic'); });
