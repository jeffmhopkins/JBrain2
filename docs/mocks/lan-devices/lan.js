// Shared mock code for the three watched-devices directions: a made-up week of online spans,
// the phone framework (several independent phones on one page sharing one house), the
// add flow's data, the Edit task page, and the reviewer's Wi-Fi simulator.
// A direction file defines DIRECTION = {list, dev, add, trigger} renderers and calls boot().

const DAY = 1440;
// Minute 0 is Wed Dec 23, 12:00 AM; "today" is Tue Dec 29 (day 6).
const DAYNAMES = ['Wed', 'Thu', 'Fri', 'Sat', 'Sun', 'Mon', 'Tue'];
const DATES = [23, 24, 25, 26, 27, 28, 29];
let NOW = 6 * DAY + 14 * 60 + 40;
const TODAY0 = () => Math.floor(NOW / DAY) * DAY;

const I = {
  back: '<svg class="i" viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></svg>',
  chev: '<svg class="i" viewBox="0 0 24 24" style="width:16px;height:16px;color:var(--text-3)"><path d="m9 18 6-6-6-6"/></svg>',
  phone: '<svg class="i" viewBox="0 0 24 24"><rect x="6" y="2" width="12" height="20" rx="2.5"/><path d="M11 18h2"/></svg>',
  tv: '<svg class="i" viewBox="0 0 24 24"><rect x="2" y="7" width="20" height="13" rx="2"/><path d="m17 2-5 5-5-5"/></svg>',
  printer: '<svg class="i" viewBox="0 0 24 24"><path d="M6 9V3h12v6"/><rect x="3" y="9" width="18" height="8" rx="2"/><path d="M7 14h10v7H7z"/></svg>',
  speaker: '<svg class="i" viewBox="0 0 24 24"><rect x="4" y="2" width="16" height="20" rx="2"/><circle cx="12" cy="14" r="4"/><path d="M12 6h.01"/></svg>',
  device: '<svg class="i" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>',
  plus: '<svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
  pencil: '<svg class="i" viewBox="0 0 24 24"><path d="M21.17 6.81a1 1 0 0 0-3.99-3.99L3.84 16.17a2 2 0 0 0-.5.83l-1.32 4.35a.5.5 0 0 0 .62.62l4.35-1.32a2 2 0 0 0 .83-.5z"/></svg>',
  trash: '<svg class="i" viewBox="0 0 24 24"><path d="M3 6h18M8 6V4h8v2m-9 0 1 14h8l1-14"/></svg>',
  bell: '<svg class="i" viewBox="0 0 24 24"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>',
  wifi: '<svg class="i" viewBox="0 0 24 24"><path d="M5 12.55a11 11 0 0 1 14.08 0M1.42 9a16 16 0 0 1 21.16 0M8.53 16.11a6 6 0 0 1 6.95 0M12 20h.01"/></svg>',
  wifioff: '<svg class="i" viewBox="0 0 24 24"><path d="m2 2 20 20M8.5 16.5a5 5 0 0 1 7 0M2 8.82a15 15 0 0 1 4.17-2.65M10.66 5c4.01-.36 8.14.9 11.34 3.76M16.85 11.25a10 10 0 0 1 2.22 1.68M5 13a10 10 0 0 1 5.24-2.76M12 20h.01"/></svg>',
  check: '<svg class="i" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>',
  refresh: '<svg class="i" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>',
  brain: '<svg class="i" viewBox="0 0 24 24" style="width:16px;height:16px"><path d="M9 3a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V6a3 3 0 0 0-3-3zM15 3a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1"/></svg>',
  task: '<svg class="i" viewBox="0 0 24 24"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>',
};

// ---------- the house: a made-up week ----------
let seed = 11;
const rnd = () => { seed = (seed * 9301 + 49297) % 233280; return seed / 233280; };
const R = (a, b) => Math.round(a + rnd() * (b - a));

function pixelWeek() {
  const s = [];
  for (let d = 0; d < 6; d++) {
    const o = d * DAY;
    if (d === 3 || d === 4) { // the weekend: home but for an errand
      const out = R(600, 780), back = out + R(70, 160);
      s.push([o, o + out], [o + back, o + DAY]);
    } else {
      const leave = R(470, 505), back = R(1040, 1100);
      s.push([o, o + leave], [o + back, o + DAY]);
    }
  }
  const t = 6 * DAY;
  s.push([t, t + 490], [t + 750, null]);
  return merge(s);
}
function quorraWeek() {
  // The phone on the edge of the Wi-Fi: home all evening, but it keeps dropping off.
  const s = [];
  for (let d = 0; d < 6; d++) {
    const o = d * DAY;
    s.push([o, o + R(420, 450)]);
    let m = R(900, 960);
    while (m < DAY - 30) { const on = R(18, 95); s.push([o + m, o + Math.min(DAY, m + on)]); m += on + R(6, 40); }
  }
  const t = 6 * DAY;
  s.push([t, t + 445], [t + 770, t + 845]);
  return merge(s);
}
function tvWeek() {
  const t = 6 * DAY;
  return merge([[0, 2 * DAY + 200], [2 * DAY + 204, t + 190], [t + 194, null]]);
}
function printerWeek() {
  return merge([[0, 3 * DAY + 610], [3 * DAY + 640, 5 * DAY + 18 * 60 + 2]]);
}
function merge(s) {
  s.sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const x of s) {
    const last = out[out.length - 1];
    if (last && last[1] !== null && x[0] <= last[1]) last[1] = x[1] === null ? null : Math.max(last[1], x[1]);
    else out.push([x[0], x[1]]);
  }
  return out;
}

const DEVICES = [
  { id: 'pixel', name: "Jeff's Pixel", kind: 'phone', mac: 'aa:bb:cc:00:00:01', priv: true, ip: '192.168.1.54', host: null, wait: 5, notify: true, from: 0, spans: pixelWeek() },
  { id: 'quorra', name: "Quorra's phone", kind: 'phone', mac: 'aa:bb:cc:00:00:02', priv: true, ip: '192.168.1.58', host: null, wait: 5, notify: false, from: 0, spans: quorraWeek() },
  { id: 'tv', name: 'Living room TV', kind: 'tv', mac: 'aa:bb:cc:00:00:03', priv: false, ip: '192.168.1.30', host: 'Samsung-TV', wait: 1, notify: false, from: 0, spans: tvWeek() },
  { id: 'printer', name: 'Printer', kind: 'printer', mac: 'aa:bb:cc:00:00:04', priv: false, ip: '192.168.1.23', host: 'HPLJ-M234', wait: 1, notify: true, from: 0, spans: printerWeek() },
];
const byId = (id) => DEVICES.find((d) => d.id === id);

// Who answered the last look, as the box would list them: address, the hostname when the
// device gave one, and whether its MAC is a private (randomized) one. Nothing else is kept.
const NETWORK_NOW = [
  { ip: '192.168.1.1', host: 'Spectrum router', fixed: 'The router' },
  { ip: '192.168.1.10', host: 'jbrain', fixed: 'This box' },
  { ip: '192.168.1.23', host: 'HPLJ-M234', watched: 'printer' },
  { ip: '192.168.1.30', host: 'Samsung-TV', watched: 'tv' },
  { ip: '192.168.1.33', host: 'chromecast', mac: 'aa:bb:cc:00:00:11' },
  { ip: '192.168.1.40', host: 'echo-kitchen', mac: 'aa:bb:cc:00:00:12' },
  { ip: '192.168.1.54', priv: true, watched: 'pixel' },
  { ip: '192.168.1.61', priv: true, mac: 'aa:bb:cc:00:00:13' },
  { ip: '192.168.1.62', host: 'Galaxy-Tab-A9', priv: true, mac: 'aa:bb:cc:00:00:14' },
  { ip: '192.168.1.70', mac: 'aa:bb:cc:00:00:15' },
  { ip: '192.168.1.71', host: 'roku-ultra', mac: 'aa:bb:cc:00:00:16' },
];

const TASKS = [
  { id: 't1', name: 'Phone off the Wi-Fi', prompt: 'Tell me my phone left the Wi-Fi, and when.', agent: 'Jerv', kind: 'device', dev: 'pixel', edge: 'offline', done: 'Push' },
  { id: 't2', name: 'Phone back on the Wi-Fi', prompt: 'Tell me my phone is back on the Wi-Fi.', agent: 'Jerv', kind: 'device', dev: 'pixel', edge: 'online', done: 'Push' },
];

// ---------- time and history helpers ----------
const pad2 = (n) => String(n).padStart(2, '0');
function clock(m) {
  const t = ((m % DAY) + DAY) % DAY; let h = Math.floor(t / 60); const mm = t % 60;
  const ap = h < 12 ? 'AM' : 'PM'; h = h % 12 || 12; return `${h}:${pad2(mm)} ${ap}`;
}
function dayOf(m) { return Math.floor(m / DAY); }
function dayName(d) { const today = dayOf(NOW); return d === today ? 'Today' : d === today - 1 ? 'Yesterday' : `${DAYNAMES[d]} ${DATES[d]}`; }
function when(m) {
  const d = dayOf(m), today = dayOf(NOW);
  if (d === today) return clock(m);
  if (d === today - 1) return 'yesterday ' + clock(m);
  return `${DAYNAMES[d]} ${clock(m)}`;
}
function dur(mins) {
  mins = Math.round(mins);
  if (mins < 1) return 'under a minute';
  if (mins < 60) return mins + ' min';
  if (mins < DAY) { const h = Math.floor(mins / 60), m = mins % 60; return m ? `${h} h ${m} min` : `${h} h`; }
  const d = Math.floor(mins / DAY), h = Math.floor((mins % DAY) / 60); return h ? `${d} d ${h} h` : `${d} d`;
}
const end = (s) => (s[1] === null ? NOW : s[1]);
function clip(d, from, to) {
  const out = [];
  for (const s of d.spans) { const a = Math.max(s[0], from), b = Math.min(end(s), to); if (b > a) out.push([a, b]); }
  return out;
}
function uptime(d, from, to) {
  const a = Math.max(from, d.from), b = Math.min(to, NOW);
  if (b <= a) return null;
  return clip(d, a, b).reduce((t, s) => t + s[1] - s[0], 0) / (b - a);
}
const todayUp = (d) => uptime(d, TODAY0(), NOW);
const pct = (f) => (f === null ? '—' : Math.round(f * 100) + '%');
// Online and offline stretches in [from, to], newest first.
function segments(d, from, to) {
  const a0 = Math.max(from, d.from), b0 = Math.min(to, NOW); const on = clip(d, a0, b0); const out = []; let cur = a0;
  for (const s of on) { if (s[0] > cur) out.push({ on: false, s: cur, e: s[0] }); out.push({ on: true, s: s[0], e: s[1] }); cur = s[1]; }
  if (cur < b0) out.push({ on: false, s: cur, e: b0 });
  return out.reverse();
}
// Each change of state, for the event feeds and the trigger preview.
function transitions(d, from, to) {
  const out = [];
  for (const s of d.spans) {
    if (s[0] > Math.max(d.from, 0) && s[0] >= from && s[0] <= to) out.push({ dev: d, at: s[0], edge: 'online' });
    if (s[1] !== null && s[1] >= from && s[1] <= to) out.push({ dev: d, at: s[1], edge: 'offline', noticed: s[1] + d.wait });
  }
  return out;
}

const S = { theme: 'dark', missing: null, down: false, empty: false, pushes: [] };
function status(d) {
  if (S.down) return { cls: 'unk', word: 'Unknown', line: 'Not checked since 2:31 PM', short: 'Unknown' };
  if (d.id === 'pixel' && S.missing !== null) {
    return { cls: 'warn', word: 'Missed a check', line: `Last seen ${clock(S.missing)} · offline at ${clock(S.missing + d.wait)} unless it answers`, short: 'Missed a check' };
  }
  if (!d.spans.length) return { cls: 'unk', word: 'Not seen yet', line: 'Not seen yet · checking every 30 s', short: 'Not seen yet' };
  const last = d.spans[d.spans.length - 1];
  if (last[1] === null) return { cls: 'ok', word: 'Online', since: last[0], line: last[0] <= d.from ? `Online since ${when(last[0])}` : `Online since ${when(last[0])}`, short: 'Online ' + dur(NOW - last[0]) };
  return { cls: 'bad', word: 'Offline', since: last[1], line: `Offline since ${when(last[1])}`, short: 'Offline ' + dur(NOW - last[1]) };
}
function visible() { return S.empty ? [] : DEVICES; }

// ---------- drawing ----------
// A strip of one device's spans over [from, to]: online green, offline a quiet rose, no data the
// surface, a missed check amber. sep draws a hairline between days.
function strip(d, from, to, h = 10, sep = false) {
  const W = 1000, x = (m) => ((m - from) / (to - from)) * W; let r = '';
  const seen = Math.max(from, d.from);
  if (seen > from) r += `<rect x="0" y="0" width="${x(seen)}" height="${h}" style="fill:var(--surface-2)"/>`;
  const lim = Math.min(to, NOW);
  if (lim > seen) r += `<rect x="${x(seen)}" y="0" width="${x(lim) - x(seen)}" height="${h}" style="fill:var(--rose);opacity:.32"/>`;
  for (const s of clip(d, from, lim)) r += `<rect x="${x(s[0])}" y="0" width="${Math.max(1.5, x(s[1]) - x(s[0]))}" height="${h}" style="fill:var(--green)"/>`;
  if (d.id === 'pixel' && S.missing !== null && S.missing < to) r += `<rect x="${x(S.missing)}" y="0" width="${x(lim) - x(S.missing)}" height="${h}" style="fill:var(--amber)"/>`;
  if (S.down) { const dn = Math.max(from, NOW - 9); r += `<rect x="${x(dn)}" y="0" width="${x(lim) - x(dn)}" height="${h}" style="fill:var(--text-3)"/>`; }
  if (lim < to) r += `<rect x="${x(lim)}" y="0" width="${W - x(lim)}" height="${h}" style="fill:var(--surface-2);opacity:.6"/>`;
  if (sep) for (let m = Math.ceil(from / DAY) * DAY; m < to; m += DAY) if (m > from) r += `<rect x="${x(m) - 1.5}" y="0" width="3" height="${h}" style="fill:var(--surface)"/>`;
  return `<svg class="strip" viewBox="0 0 ${W} ${h}" preserveAspectRatio="none" style="height:${h}px" aria-hidden="true">${r}</svg>`;
}
function ring(f, size = 64, sw = 6, color = 'var(--green)', inner = '') {
  const r = (size - sw) / 2, c = 2 * Math.PI * r, v = f === null ? 0 : f;
  return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" style="display:block;flex:none" aria-hidden="true">
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" style="fill:none;stroke:var(--surface-2);stroke-width:${sw}"/>
    ${v > 0 ? '' : '<!--'}<circle cx="${size / 2}" cy="${size / 2}" r="${r}" style="fill:none;stroke:${color};stroke-width:${sw};stroke-linecap:round" stroke-dasharray="${c * v} ${c}" transform="rotate(-90 ${size / 2} ${size / 2})"/>${v > 0 ? '' : '-->'}${inner}</svg>`;
}
const kindIcon = (k) => I[k] || I.device;
const kindTile = (d) => `<span class="kind ${d.kind === 'tv' ? 'tv' : ''}">${kindIcon(d.kind)}</span>`;
function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
const ringColor = (d) => { const st = status(d).cls; return st === 'ok' ? 'var(--green)' : st === 'warn' ? 'var(--amber)' : st === 'bad' ? 'var(--rose)' : 'var(--text-3)'; };

// ---------- phones ----------
const PHONES = [];
function go(i, patch) { Object.assign(PHONES[i].v, patch); renderAll(); }
function back(i) { const p = PHONES[i]; const prev = p.stack.pop(); p.v = prev || { screen: 'list' }; renderAll(); }
function push(i, patch) { const p = PHONES[i]; p.stack.push({ ...p.v, sheet: null }); p.v = { ...p.v, sheet: null, ...patch }; renderAll(); }
function sheet(i, name, extra) { Object.assign(PHONES[i].v, { sheet: name }, extra || {}); renderAll(); }
function closeSheet(i) { PHONES[i].v.sheet = null; renderAll(); }
function toast(i, msg) {
  const ph = PHONES[i].el; ph.querySelectorAll('.toast').forEach((t) => t.remove());
  const t = document.createElement('div'); t.className = 'toast'; t.textContent = msg; ph.appendChild(t); setTimeout(() => t.remove(), 3000);
}
function header(i, title, opts = {}) {
  const b = opts.root ? `<button class="iconbtn" aria-label="Back">${I.back}</button>` : `<button class="iconbtn" aria-label="Back" onclick="back(${i})">${I.back}</button>`;
  return `<div class="bar">${b}<div class="ttl">${esc(title)}</div>${opts.right || ''}</div>`;
}
function wrapSheet(i, html) {
  const p = PHONES[i]; const fresh = p.lastSheet !== p.v.sheet; p.lastSheet = p.v.sheet;
  return `<div class="sheet-wrap" onclick="if(event.target===this)closeSheet(${i})"><div class="sheet${fresh ? ' anim' : ''}" role="dialog" aria-modal="true"><div class="grab"></div>${html}</div></div>`;
}
function renderPhone(p) {
  const v = p.v; let html = '';
  if (v.screen === 'list') html = DIRECTION.list(p.i, v);
  else if (v.screen === 'dev') html = byId(v.dev) ? DIRECTION.dev(p.i, v, byId(v.dev)) : DIRECTION.list(p.i, v);
  else if (v.screen === 'add') html = DIRECTION.add(p.i, v);
  else if (v.screen === 'task') html = taskEditor(p.i, v);
  if (v.sheet) {
    const fn = DIRECTION.sheets?.[v.sheet] || SHEETS[v.sheet];
    if (fn) html += wrapSheet(p.i, fn(p.i, v));
  } else p.lastSheet = null;
  const sc = p.el.querySelector('.scroll'); const top = sc && p.lastScreen === v.screen + v.dev ? sc.scrollTop : 0;
  p.el.querySelector('.screen').innerHTML = html;
  const sc2 = p.el.querySelector('.scroll'); if (sc2) sc2.scrollTop = top;
  p.lastScreen = v.screen + v.dev;
}
function renderAll() { PHONES.forEach(renderPhone); renderSim(); }

// ---------- shared device pieces ----------
const WAITS = [1, 2, 3, 5, 10, 15];
function waitChips(sel, onpick) {
  return `<div class="chips wrap">${WAITS.map((w) => `<button class="chip" aria-pressed="${sel === w}" onclick="${onpick}(${w})">${w} min</button>`).join('')}</div>`;
}
function setWait(id, w) { byId(id).wait = w; renderAll(); }
function setNotify(id) { const d = byId(id); d.notify = !d.notify; renderAll(); }
function waitHint(d) {
  return d.kind === 'phone'
    ? 'A phone asleep or on the edge of the Wi-Fi can miss a check or two, so give it a few minutes.'
    : 'An always-on device answers every check, so a minute is enough.';
}
// The settings card every direction's device page ends with.
function settingsCard(i, v, d) {
  const tasks = TASKS.filter((t) => t.kind === 'device' && t.dev === d.id);
  const confirm = v.confirmStop === d.id;
  return `<div class="card">
    <div class="setcol"><div style="display:flex;justify-content:space-between;align-items:baseline"><span class="t" style="font-size:var(--fs-body)">Wait before offline</span><span class="micro faint">checked every 30 s</span></div>
      ${waitChips(d.wait, `setWait.bind(null,'${d.id}')`)}
      <div class="hint">${waitHint(d)} Offline is counted from when it was last seen.</div></div>
    <div class="setrow"><span class="main"><div class="t">Push when it leaves or comes back</div><div class="s">${d.notify ? 'To this phone, both ways' : 'Off · history is still kept'}</div></span>
      <button class="switch" role="switch" aria-label="Push when it leaves or comes back" aria-checked="${d.notify}" onclick="setNotify('${d.id}')"><i></i></button></div>
    <button class="row" onclick="sheet(${i},'rename')"><span class="main"><span class="t">Name</span><span class="s">${esc(d.name)}</span></span>${I.pencil}</button>
    ${tasks.length ? tasks.map((t) => `<button class="row" onclick="openTask(${i},'${t.id}')"><span class="main"><span class="t">${esc(t.name)}</span><span class="s">Task · when it ${t.edge === 'offline' ? 'goes offline' : 'comes back online'}</span></span>${I.chev}</button>`).join('') : ''}
    <div class="setcol"><div class="micro faint mono">${esc(d.mac)}${d.priv ? ' · private address' : ''} · last at ${esc(d.ip)}</div></div>
  </div>
  <button class="btn ${confirm ? 'danger' : ''} wide" onclick="${confirm ? `stopWatching(${i},'${d.id}')` : `go(${i},{confirmStop:'${d.id}'})`}">${I.trash}${confirm ? 'Tap again: stop and delete its history' : 'Stop watching'}</button>
  <div class="hint" style="text-align:center;margin-top:-4px">${confirm ? `Deletes ${esc(d.name)}'s week of history${tasks.length ? ` and turns ${tasks.length === 1 ? 'its task' : 'its ' + tasks.length + ' tasks'} to On demand` : ''}.` : 'Stops checking it and deletes its history.'}</div>`;
}
function stopWatching(i, id) {
  const d = byId(id); DEVICES.splice(DEVICES.indexOf(d), 1);
  TASKS.forEach((t) => { if (t.dev === id) { t.kind = 'on_demand'; t.dev = ''; } });
  PHONES[i].v = { screen: 'list' }; PHONES[i].stack = []; renderAll(); toast(i, `Stopped watching ${d.name}. Its history is deleted.`);
}
const SHEETS = {
  rename(i, v) {
    const d = byId(v.dev);
    return `<h3>Name this device</h3><input class="input" id="nm${i}" value="${esc(d.name)}" aria-label="Name">
      <div class="hint">The name is what tasks, pushes and Jerv call it.</div>
      <div class="acts"><button class="btn primary" onclick="renameDev(${i},'${d.id}')">Save</button><button class="btn" onclick="closeSheet(${i})">Cancel</button></div>`;
  },
  name(i, v) { // name a picked or typed device, its wait and its push, then watch it
    const n = v.pick; const isPhone = !!n.priv;
    return `<h3>Watch this device</h3>
      <div class="micro faint mono">${esc(n.ip || 'typed by hand')}${n.host ? ' · ' + esc(n.host) : ''}${n.priv ? ' · private address' : ''}</div>
      <div class="field"><label for="nn${i}">Name</label><input class="input" id="nn${i}" value="${esc(v.newName ?? '')}" placeholder="${isPhone ? "Quorra's tablet" : n.host ? esc(n.host) : 'Kitchen speaker'}" oninput="PHONES[${i}].v.newName=this.value"></div>
      <div class="field"><label>Wait before offline</label>${waitChips(v.newWait ?? (isPhone ? 5 : 1), `((w)=>{PHONES[${i}].v.newWait=w;renderAll()})`)}
        <div class="hint">${isPhone ? 'A private address is most often a phone or tablet, which can miss a check while asleep.' : 'Most always-on devices answer every check, so a minute is enough.'}</div></div>
      <div class="setrow" style="padding:0;border:0"><span class="main"><div class="t">Push when it leaves or comes back</div></span>
        <button class="switch" role="switch" aria-label="Push when it leaves or comes back" aria-checked="${!!v.newNotify}" onclick="PHONES[${i}].v.newNotify=!PHONES[${i}].v.newNotify;renderAll()"><i></i></button></div>
      <div class="acts"><button class="btn primary" onclick="watchIt(${i})">Start watching</button><button class="btn" onclick="closeSheet(${i})">Cancel</button></div>
      <div class="hint">Its history starts now. Nothing is kept about the devices you don't pick.</div>`;
  },
};
function renameDev(i, id) { const val = document.getElementById('nm' + i).value.trim(); if (val) byId(id).name = val; closeSheet(i); toast(i, 'Renamed'); }
function pickNet(i, ip) { const n = NETWORK_NOW.find((x) => x.ip === ip); sheet(i, 'name', { pick: n, newName: '', newWait: n.priv ? 5 : 1, newNotify: false }); }
function watchIt(i) {
  const v = PHONES[i].v; const n = v.pick; const name = (v.newName || '').trim();
  if (!name) { toast(i, 'Give it a name first'); return; }
  const id = 'd' + Date.now();
  DEVICES.push({ id, name, kind: n.priv ? 'phone' : 'device', mac: n.mac, priv: !!n.priv, ip: n.ip || '—', host: n.host || null, wait: v.newWait ?? 1, notify: !!v.newNotify, from: NOW, spans: n.typed ? [] : [[NOW, null]] });
  if (!n.typed) n.watched = id;
  PHONES[i].v = { screen: 'dev', dev: id }; PHONES[i].stack = [{ screen: 'list' }]; renderAll(); toast(i, `Watching ${name}`);
}
const MAC_RE = /^([0-9a-f]{2}:){5}[0-9a-f]{2}$/i;
function typedMac(i) {
  const mac = (document.getElementById('mac' + i)?.value || '').trim().toLowerCase().replace(/-/g, ':');
  if (!MAC_RE.test(mac)) { PHONES[i].v.macErr = true; PHONES[i].v.mac = mac; renderAll(); return; }
  const priv = /^.[26ae]/.test(mac);
  sheet(i, 'name', { pick: { typed: true, mac, priv }, macErr: false, mac, newName: '', newWait: priv ? 5 : 1, newNotify: false });
}
function macForm(i, v) {
  return `<div class="card pad" style="display:flex;flex-direction:column;gap:10px">
    <div class="field"><label for="mac${i}">Wi-Fi address (MAC)</label>
      <input class="input mono" id="mac${i}" value="${esc(v.mac || '')}" placeholder="aa:bb:cc:dd:ee:ff" autocapitalize="off" spellcheck="false" oninput="PHONES[${i}].v.mac=this.value"></div>
    ${v.macErr ? '<div class="micro badt">That isn\'t a MAC. It is six pairs of 0-9 and a-f, like aa:bb:cc:00:00:20.</div>' : ''}
    <div class="hint">For a phone that's asleep or away: its Wi-Fi settings for this network show the address it uses here (on a Pixel, the network's details, under Privacy).</div>
    <button class="btn primary" onclick="typedMac(${i})">Next</button></div>`;
}
// The "On the network now" rows, shared; layout is the direction's.
function netRow(i, n) {
  const watched = n.watched && byId(n.watched);
  const dis = n.fixed || watched;
  const title = n.fixed ? n.fixed : watched ? watched.name : n.host || n.ip;
  const sub = [n.host && !n.fixed && !watched ? n.ip : n.fixed || watched ? n.ip : 'no hostname'].join('');
  return `<button class="row" ${dis ? 'disabled' : `onclick="pickNet(${i},'${n.ip}')"`} style="${dis ? 'opacity:.55' : ''}">
    <span class="main"><span class="t ${!n.host && !n.fixed && !watched ? 'mono' : ''}" style="${!n.host && !n.fixed && !watched ? 'font-size:var(--fs-secondary)' : ''}">${esc(title)}</span>
    <span class="s mono">${esc(sub)}${n.host && (n.fixed || watched) ? ' · ' + esc(n.host) : ''}</span></span>
    ${n.priv ? '<span class="pill steel">private address</span>' : ''}
    ${watched ? '<span class="pill ok">watching</span>' : n.fixed ? '' : I.plus}</button>`;
}
function scanAgain(i) { go(i, { scanning: true }); setTimeout(() => go(i, { scanning: false }), 1400); }
const unwatchedCount = () => NETWORK_NOW.filter((n) => !n.fixed && !(n.watched && byId(n.watched))).length;

// ---------- the Edit task page ----------
function openTask(i, id) { push(i, { screen: 'task', task: id }); }
function trigText(t) {
  if (t.kind !== 'device') return 'On demand';
  const d = byId(t.dev); return `When ${d ? d.name : 'a device'} ${t.edge === 'offline' ? 'goes offline' : 'comes back online'}`;
}
function taskEditor(i, v) {
  const t = TASKS.find((x) => x.id === v.task) || TASKS[0];
  return header(i, 'Edit task', { right: `<button class="btn primary" style="min-height:36px" onclick="toast(${i},'Saved')">Save changes</button>` }) + `<div class="scroll">
    <input class="input" value="${esc(t.name)}" aria-label="Name" style="font-size:var(--fs-title)">
    <textarea class="input" aria-label="Prompt">${esc(t.prompt)}</textarea>
    <div class="card">
      <button class="tedrow" onclick="toast(${i},'The five agent cards (not part of this mock)')"><span class="k">Agent</span><span class="v">${esc(t.agent)}</span>${I.chev}</button>
      <button class="tedrow" onclick="sheet(${i},'schedule',{draft:{...TASKS.find(x=>x.id==='${t.id}')}})"><span class="k">Schedule</span><span class="v" style="color:var(--text)">${esc(trigText(t))}</span>${I.chev}</button>
      <button class="tedrow" onclick="toast(${i},'Casting and past chats (not part of this mock)')"><span class="k">Without asking</span><span class="v">Nothing, asks first</span>${I.chev}</button>
      <button class="tedrow" onclick="toast(${i},'Tool groups (not part of this mock)')"><span class="k">Tools</span><span class="v">All tools</span>${I.chev}</button>
      <button class="tedrow" onclick="toast(${i},'Push, home card, Saved to history')"><span class="k">When it finishes</span><span class="v">${esc(t.done)}</span>${I.chev}</button>
    </div>
    <div class="hint" style="padding:0 4px">${t.kind === 'device' ? 'Armed. It runs on its own each time the device changes; you can still run it from the task list.' : ''}</div>
  </div>`;
}
const KINDS = [['on_demand', 'On demand'], ['once', 'Once'], ['repeat', 'Repeats'], ['on_place', 'Place'], ['on_device', 'Device'], ['on_command', 'On command']];
SHEETS.schedule = function (i, v) {
  const dr = v.draft; const k = dr.kind === 'device' ? 'on_device' : dr.kind;
  let body = '';
  if (k === 'on_device') body = DIRECTION.trigger(i, v, dr);
  else if (k === 'on_demand') body = '<p class="hint">No schedule — run it yourself from the task list.</p>';
  else body = '<p class="hint">(This kind\'s fields are unchanged and not part of this mock. Pick Device.)</p>';
  return `<div class="shead"><h3>Schedule</h3></div>
    <div class="kinds" role="tablist">${KINDS.map(([key, l]) => `<button role="tab" aria-pressed="${k === key}" onclick="PHONES[${i}].v.draft.kind='${key === 'on_device' ? 'device' : key}';if(!PHONES[${i}].v.draft.dev)PHONES[${i}].v.draft.dev='${DEVICES[0]?.id || ''}';renderAll()">${l}${key === 'on_device' ? '<span class="new" title="new"></span>' : ''}</button>`).join('')}</div>
    ${body}
    <button class="btn primary wide" ${dr.kind === 'device' && !byId(dr.dev) ? 'disabled' : ''} onclick="saveSchedule(${i})">Done</button>`;
};
function setDraft(i, patch) { Object.assign(PHONES[i].v.draft, patch); renderAll(); }
function saveSchedule(i) { const dr = PHONES[i].v.draft; const t = TASKS.find((x) => x.id === dr.id); Object.assign(t, dr); closeSheet(i); }
function readsAs(dr) {
  const d = byId(dr.dev); if (!d) return 'Pick a device.';
  return `Runs when ${esc(d.name)} ${dr.edge === 'offline' ? 'goes offline' : 'comes back online'}.`;
}
function triggerHint(dr) {
  const d = byId(dr.dev); if (!d) return '';
  return dr.edge === 'offline'
    ? `Runs once each time it goes offline, when the box notices: its last check plus the ${d.wait} min wait, so about ${d.wait + 1} min after it leaves. A run more than 15 minutes late is skipped.`
    : 'Runs once each time it comes back, within about 30 s. A run more than 15 minutes late is skipped.';
}
function noDevicesYet(i) {
  return `<div class="card pad" style="display:flex;flex-direction:column;gap:8px"><div class="small">No watched devices yet.</div><div class="hint">Watch one on the Home network screen, then pick it here.</div></div>`;
}

// ---------- the reviewer's simulator ----------
function sendPush(title, body, meta) {
  S.pushes.unshift({ title, body, meta, at: NOW });
  PHONES.forEach((p) => {
    p.el.querySelectorAll('.push').forEach((x) => x.remove());
    const n = document.createElement('div'); n.className = 'push';
    n.innerHTML = `<span class="app">${I.brain}</span><span style="flex:1;min-width:0"><div class="pm">JBrain · now</div><div class="pt">${esc(title)}</div><div class="pb">${esc(body)}</div></span>`;
    p.el.appendChild(n); setTimeout(() => n.remove(), 4500);
  });
}
function firesFor(d, edge) { return TASKS.filter((t) => t.kind === 'device' && t.dev === d.id && t.edge === edge); }
function announce(d, edge, lastSeen) {
  const tasks = firesFor(d, edge);
  if (d.notify) {
    if (edge === 'offline') sendPush(`${d.name} went offline`, `Last seen ${clock(lastSeen)} · the box noticed at ${clock(NOW)}`);
    else sendPush(`${d.name} is back online`, `Since ${clock(NOW)}`);
  }
  tasks.forEach((t) => setTimeout(() => sendPush(t.name, edge === 'offline' ? `Your phone left the Wi-Fi at about ${clock(lastSeen)}.` : `Your phone is back on the Wi-Fi as of ${clock(NOW)}.`), d.notify ? 900 : 0));
  S.lastEvent = `${d.name} ${edge === 'offline' ? 'went offline' : 'came back online'}${d.notify ? ', pushed' : ''}${tasks.length ? `, ran “${tasks.map((t) => t.name).join('”, “')}”` : ''}.`;
}
function simOff() {
  const d = byId('pixel'); if (!d) return;
  const last = d.spans[d.spans.length - 1];
  if (last[1] !== null || S.missing !== null) { S.lastEvent = 'Its Wi-Fi is already off.'; renderAll(); return; }
  S.missing = NOW; S.lastEvent = `Jeff's Pixel stopped answering at ${clock(NOW)}. It counts as offline after its ${d.wait} min wait.`; renderAll();
}
function simSkip(m) {
  NOW += m; const d = byId('pixel');
  if (d && S.missing !== null && NOW - S.missing >= d.wait) {
    const seen = S.missing; d.spans[d.spans.length - 1][1] = seen; S.missing = null;
    const keep = NOW; NOW = seen + d.wait; announce(d, 'offline', seen); NOW = keep;
  } else S.lastEvent = `Skipped ahead to ${clock(NOW)}.`;
  renderAll();
}
function simOn() {
  const d = byId('pixel'); if (!d) return;
  if (S.missing !== null) { S.missing = null; S.lastEvent = 'It answered again inside its wait: no change, nothing sent.'; renderAll(); return; }
  const last = d.spans[d.spans.length - 1];
  if (last[1] === null) { S.lastEvent = 'Its Wi-Fi is already on.'; renderAll(); return; }
  NOW += 1; d.spans.push([NOW, null]); announce(d, 'online'); renderAll();
}
function setTheme(t) { S.theme = t; document.documentElement.dataset.theme = t; renderSim(); }
function renderSim() {
  const el = document.getElementById('sim'); if (!el) return;
  const d = byId('pixel'); const st = d ? status(d) : null;
  el.innerHTML = `<div class="stitle">Mock controls (not part of the design) · clock ${clock(NOW)}</div>
    <div class="srow"><span class="sl">Jeff's Pixel</span>
      <button onclick="simOff()">Turn Wi-Fi off</button><button onclick="simSkip(1)">Skip 1 min</button><button onclick="simSkip(5)">Skip 5 min</button><button onclick="simOn()">Turn Wi-Fi on</button>
      <span class="note">${st ? 'now: ' + esc(st.word) : 'not watched'}</span></div>
    <div class="srow"><span class="sl">State</span>
      <button aria-pressed="${!S.down && !S.empty}" onclick="S.down=false;S.empty=false;renderAll()">Working</button>
      <button aria-pressed="${S.down}" onclick="S.down=true;S.empty=false;renderAll()">Watcher not answering</button>
      <button aria-pressed="${S.empty}" onclick="S.empty=true;S.down=false;renderAll()">Nothing watched</button></div>
    <div class="srow"><span class="sl">Theme</span>${['dark', 'light'].map((t) => `<button aria-pressed="${S.theme === t}" onclick="setTheme('${t}')">${t[0].toUpperCase() + t.slice(1)}</button>`).join('')}</div>
    ${S.lastEvent ? `<div class="note">${esc(S.lastEvent)}</div>` : '<div class="note">Turn the Wi-Fi off, skip 5 min, and watch both pushes (the device switch and the two tasks), then turn it on.</div>'}`;
}
function downBanner() {
  return S.down ? `<div class="banner warn"><div><div class="bt">The box can't see the Wi-Fi right now</div><p>The device watcher stopped answering at 2:31 PM, so nothing is checked and no task fires until it's back. Restart it from Ops.</p></div></div>` : '';
}
// boot([{screen,...,cap}]) mounts one phone per start view.
function boot(starts) {
  const host = document.getElementById('phones');
  starts.forEach((s, i) => {
    const col = document.createElement('div'); col.className = 'col';
    col.innerHTML = `<div class="cap">${s.cap}</div><div class="phone"><div class="screen"></div></div>`;
    host.appendChild(col);
    const { cap, stack, ...v } = s;
    PHONES.push({ i, el: col.querySelector('.phone'), v: { sheet: null, ...v }, stack: stack || [] });
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') PHONES.forEach((p, i) => p.v.sheet && closeSheet(i)); });
  setTheme(new URLSearchParams(location.search).get('theme') || 'dark');
  renderAll();
}

// Axis labels placed where they fall on a strip over [from, to].
function tickLabel(m) { const t = ((m % DAY) + DAY) % DAY; return t === 0 ? '12 AM' : t === 720 ? 'noon' : clock(m).replace(':00', ''); }
function axisTicks(from, to, step = 360, now = true) {
  let r = '';
  for (let m = Math.ceil(from / step) * step; m <= to; m += step) {
    const x = ((m - from) / (to - from)) * 100; if (x < 5 || x > 95 || (now && x > 84)) continue;
    r += `<span style="left:${x}%">${tickLabel(m)}</span>`;
  }
  if (now && to >= NOW) r += `<span style="left:100%">now</span>`;
  return `<div class="axis abs">${r}</div>`;
}
function axisDays(from, to) {
  let r = '';
  for (let d = Math.floor(from / DAY); d * DAY < to; d++) {
    const a = Math.max(from, d * DAY), b = Math.min(to, (d + 1) * DAY); const x = (((a + b) / 2 - from) / (to - from)) * 100;
    r += `<span style="left:${x}%">${d === dayOf(NOW) ? 'Today' : DAYNAMES[d]}</span>`;
  }
  return `<div class="axis abs">${r}</div>`;
}
