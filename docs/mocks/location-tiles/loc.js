// Shared mock code for the location redesign: sample data shaped like the agreed API
// (GET /api/locations/visits, /fixes, /sharing, /devices), outline icons, the map, and sheets.
(function () {
  const ICONS = {
    back: '<path d="M15 5l-7 7 7 7"/>',
    layers: '<path d="M12 3l9 5-9 5-9-5 9-5z"/><path d="M3 13l9 5 9-5"/>',
    locate: '<circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    pin: '<path d="M12 21s-6.5-6-6.5-11a6.5 6.5 0 0113 0c0 5-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
    phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
    cal: '<rect x="3.5" y="5" width="17" height="15" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    chev: '<path d="M9 6l6 6-6 6"/>',
    chevd: '<path d="M6 9l6 6 6-6"/>',
    pause: '<path d="M9 5v14M15 5v14"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    alert: '<path d="M12 4l9 16H3l9-16z"/><path d="M12 10v4M12 17.2v.1"/>',
    play: '<path d="M8 5l11 7-11 7V5z"/>',
    walk: '<circle cx="13" cy="4.5" r="1.8"/><path d="M10 21l2-6 3 3v3M12 15l-1-5 4 2 2 3M11 10l-3 2v3"/>',
    car: '<path d="M5 16V12l2-5h10l2 5v4M5 16h14M5 16v2.5M19 16v2.5M7.5 13.5h.1M16.5 13.5h.1"/>',
    trail: '<path d="M5 19c3 0 3-6 7-6s4 4 7 4"/><circle cx="5" cy="19" r="1.6"/><circle cx="19" cy="7" r="1.6"/><path d="M19 9v8"/>',
    heat: '<circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="6.5" opacity=".6"/><circle cx="12" cy="12" r="9.5" opacity=".3"/>',
    live: '<circle cx="12" cy="12" r="3"/><path d="M6.3 6.3a8 8 0 000 11.4M17.7 6.3a8 8 0 010 11.4"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
    wifi: '<path d="M2.5 9a14 14 0 0119 0M5.5 12.5a9.5 9.5 0 0113 0M8.5 16a5 5 0 017 0"/><circle cx="12" cy="19" r=".8"/>',
    batt: '<rect x="3" y="7.5" width="16" height="9" rx="2"/><path d="M21 11v2"/><rect x="5" y="9.5" width="9" height="5" rx=".5" fill="currentColor" stroke="none"/>',
  };
  const icon = (n, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`;

  // Saved places (geofences) and one unnamed stay, in mosaic pixels.
  const P = {
    home: { name: 'Home', x: 600, y: 760, r: 34, saved: true },
    coffee: { name: 'Corner Coffee', x: 760, y: 930, r: 18, saved: true },
    office: { name: 'Office', x: 850, y: 992, r: 30, saved: true },
    lunch: { name: 'W Pine St', addr: true, x: 905, y: 1042, r: 16 },
    gym: { name: 'Gym', x: 1000, y: 1182, r: 24, saved: true },
    grocery: { name: 'Grocery', x: 690, y: 1100, r: 22, saved: true },
  };
  const m = (h, mm) => h * 60 + mm;
  const NOW = m(19, 46);
  // A stay or a trip, as /api/locations/visits returns them (times as minutes into today).
  const VISITS = [
    { kind: 'stay', p: 'home', a: 0, b: m(7, 52) },
    { kind: 'trip', a: m(7, 52), b: m(8, 10), mode: 'car', mi: 3.1, top: 44, path: [[600, 760], [600, 880], [760, 880], [760, 930]] },
    { kind: 'stay', p: 'coffee', a: m(8, 10), b: m(8, 24) },
    { kind: 'trip', a: m(8, 24), b: m(8, 31), mode: 'walk', mi: 0.3, top: 3, path: [[760, 930], [760, 992], [850, 992]] },
    { kind: 'stay', p: 'office', a: m(8, 31), b: m(12, 5) },
    { kind: 'trip', a: m(12, 5), b: m(12, 12), mode: 'walk', mi: 0.2, top: 3, path: [[850, 992], [905, 992], [905, 1042]] },
    { kind: 'stay', p: 'lunch', a: m(12, 12), b: m(12, 51) },
    { kind: 'trip', a: m(12, 51), b: m(12, 58), mode: 'walk', mi: 0.2, top: 3, path: [[905, 1042], [905, 992], [850, 992]] },
    { kind: 'stay', p: 'office', a: m(12, 58), b: m(17, 20) },
    { kind: 'trip', a: m(17, 20), b: m(17, 41), mode: 'car', mi: 2.4, top: 38, path: [[850, 992], [850, 1150], [1000, 1150], [1000, 1182]] },
    { kind: 'stay', p: 'gym', a: m(17, 41), b: m(18, 48) },
    { kind: 'trip', a: m(18, 48), b: m(19, 2), mode: 'car', mi: 3.4, top: 61, path: [[1000, 1182], [1000, 1100], [700, 1100], [700, 880], [600, 880], [600, 760]] },
    { kind: 'stay', p: 'home', a: m(19, 2), b: NOW, now: true },
  ];
  // Seven days of dwell for the heat view: [place, hours].
  const WEEK = [['home', 96], ['office', 38], ['gym', 6], ['coffee', 3], ['grocery', 2.5], ['lunch', 2]];
  const DAYS = [['Wed', 16], ['Thu', 17], ['Fri', 18], ['Sat', 19], ['Sun', 20], ['Mon', 21], ['Tue', 22]];
  const PLACE_COLOR = { home: 'var(--steel)', office: 'var(--violet)', gym: 'var(--green)', coffee: 'var(--amber)', lunch: 'var(--rose)', grocery: 'var(--amber)' };

  function t12(min) {
    let h = Math.floor(min / 60) % 24; const mm = String(Math.round(min % 60)).padStart(2, '0');
    const ap = h >= 12 ? 'PM' : 'AM'; h = h % 12 || 12; return `${h}:${mm} ${ap}`;
  }
  function dur(min) { const h = Math.floor(min / 60), mm = Math.round(min % 60); return h ? `${h} h${mm ? ` ${mm} min` : ''}` : `${mm} min`; }
  const totalMi = VISITS.filter((v) => v.kind === 'trip').reduce((s, v) => s + v.mi, 0);

  // Where the phone was at minute t (for the replay scrubber).
  function posAt(t) {
    const v = VISITS.find((x) => t >= x.a && t <= x.b) || VISITS[VISITS.length - 1];
    if (v.kind === 'stay') return { x: P[v.p].x, y: P[v.p].y, v };
    const f = (t - v.a) / (v.b - v.a); const pts = v.path; let len = 0; const seg = [];
    for (let i = 1; i < pts.length; i++) { const d = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]); seg.push(d); len += d; }
    let want = f * len;
    for (let i = 0; i < seg.length; i++) {
      if (want <= seg[i]) { const k = want / seg[i]; return { x: pts[i][0] + (pts[i + 1][0] - pts[i][0]) * k, y: pts[i][1] + (pts[i + 1][1] - pts[i][1]) * k, v }; }
      want -= seg[i];
    }
    return { x: pts[pts.length - 1][0], y: pts[pts.length - 1][1], v };
  }

  // ---- the map ----
  function overlay(o) {
    const k = 1 / (o.scale || 1);
    const sel = o.sel != null ? VISITS[o.sel] : null;
    let s = '<defs><filter id="blur" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="14"/></filter></defs>';
    if (o.places !== false) {
      for (const [k, p] of Object.entries(P)) if (p.saved) s += `<circle cx="${p.x}" cy="${p.y}" r="${p.r + 10}" fill="none" stroke="var(--steel)" stroke-width="${1.5 * k}" stroke-dasharray="${4 * k} ${4 * k}" opacity=".7"/>`;
    }
    if (o.mode === 'heat') {
      s += '<g filter="url(#blur)">';
      for (const [k, h] of WEEK) {
        const p = P[k]; const w = Math.min(1, Math.sqrt(h / 96));
        s += `<circle cx="${p.x}" cy="${p.y}" r="${28 + 42 * w}" fill="var(--amber)" opacity="${0.25 + 0.2 * w}"/>`;
        s += `<circle cx="${p.x}" cy="${p.y}" r="${12 + 24 * w}" fill="var(--rose)" opacity="${0.35 + 0.45 * w}"/>`;
      }
      for (const v of VISITS) if (v.kind === 'trip') s += `<polyline points="${v.path.map((q) => q.join(',')).join(' ')}" fill="none" stroke="var(--amber)" stroke-width="14" opacity=".35" stroke-linejoin="round"/>`;
      s += '</g>';
    }
    if (o.mode === 'trail') {
      for (const [i, v] of VISITS.entries()) {
        if (v.kind !== 'trip') continue;
        const c = v.mode === 'walk' ? 'var(--green)' : v.top > 50 ? 'var(--amber)' : 'var(--steel)';
        const on = !sel || sel === v || (sel.kind === 'stay' && (VISITS[i - 1] === sel || VISITS[i + 1] === sel));
        s += `<polyline points="${v.path.map((q) => q.join(',')).join(' ')}" fill="none" stroke="var(--bg)" stroke-width="${8 * k}" stroke-linejoin="round" stroke-linecap="round" opacity="${on ? 0.9 : 0.3}"/>`;
        s += `<polyline points="${v.path.map((q) => q.join(',')).join(' ')}" fill="none" stroke="${c}" stroke-width="${4.5 * k}" stroke-linejoin="round" stroke-linecap="round" opacity="${on ? 1 : 0.25}"/>`;
      }
      const seen = new Set();
      for (const v of VISITS) {
        if (v.kind !== 'stay' || seen.has(v.p)) continue; seen.add(v.p);
        const p = P[v.p]; const on = sel && sel.kind === 'stay' && sel.p === v.p;
        s += `<circle cx="${p.x}" cy="${p.y}" r="${(on ? 8 : 5.5) * k}" fill="var(--bg)" stroke="${on ? 'var(--steel)' : 'var(--text)'}" stroke-width="${(on ? 3.5 : 2.5) * k}"/>`;
      }
    }
    if (o.labels !== false && o.mode !== 'live') {
      const seen = new Set();
      for (const v of VISITS) {
        if (v.kind !== 'stay' || seen.has(v.p)) continue; seen.add(v.p);
        const p = P[v.p]; const w = p.name.length * 7.2 + 18;
        s += `<g transform="translate(${p.x + 12 * k},${p.y - 28 * k}) scale(${k})"><rect width="${w}" height="22" rx="11" fill="var(--surface)" stroke="var(--border)"/><text x="${w / 2}" y="15" text-anchor="middle" font-size="12" fill="var(--text)" font-family="system-ui,sans-serif">${p.name}</text></g>`;
      }
    }
    if (o.mode === 'live' || o.scrub == null) {
      if (o.mode === 'live' || o.mode === 'trail') {
        const h = P.home;
        s += `<circle cx="${h.x}" cy="${h.y}" r="${22 * k}" fill="var(--steel)" opacity=".18"/><circle cx="${h.x}" cy="${h.y}" r="${8 * k}" fill="var(--steel)" stroke="var(--bg)" stroke-width="${3 * k}"/>`;
      }
    }
    if (o.scrub != null) {
      const q = posAt(o.scrub);
      s += `<circle cx="${q.x}" cy="${q.y}" r="${20 * k}" fill="var(--steel)" opacity=".22"/><circle cx="${q.x}" cy="${q.y}" r="${8 * k}" fill="var(--steel)" stroke="var(--bg)" stroke-width="${3 * k}"/>`;
    }
    if (window.LocMock && window.LocMock.extra) s += window.LocMock.extra(o, k);
    return s;
  }

  function mountMap(el, o) {
    const theme = el.closest('[data-theme]').dataset.theme;
    const style = o.style && o.style !== 'auto' ? o.style : theme;
    const W = el.clientWidth, H = el.clientHeight;
    let box;
    if (o.focus) { box = o.focus; } else if (o.st && o.st.box) { box = o.st.box; } else if (o.mode === 'live') { box = [P.home.x - 160, P.home.y - 160, P.home.x + 160, P.home.y + 160]; } else { box = [560, 720, 1040, 1210]; }
    const pad = 28; const s = Math.min((W - pad * 2) / (box[2] - box[0]), (H - pad * 2 - (o.bottomInset || 0)) / (box[3] - box[1]), 1.05);
    o.scale = s; el._scale = s;
    el.innerHTML = `<div class="world"><img src="../location-redesign/tiles-${style}.jpg" alt=""><svg>${overlay(o)}</svg></div><span class="attrib">© OpenStreetMap contributors</span>`;
    let tx = W / 2 - ((box[0] + box[2]) / 2) * s, ty = (H - (o.bottomInset || 0)) / 2 - ((box[1] + box[3]) / 2) * s;
    if (el._pan) { tx = el._pan[0]; ty = el._pan[1]; }
    const world = el.querySelector('.world');
    const apply = () => { world.style.transform = `translate(${tx}px,${ty}px) scale(${s})`; };
    apply();
    el.onpointerdown = (e) => {
      if (e.target.closest('.mbtn,.mtag')) return;
      const sx = e.clientX - tx, sy = e.clientY - ty; el.setPointerCapture(e.pointerId);
      el.onpointermove = (ev) => { tx = ev.clientX - sx; ty = ev.clientY - sy; el._pan = [tx, ty]; apply(); };
      el.onpointerup = () => { el.onpointermove = null; };
    };
  }

  // ---- shared pieces ----
  const SHARE_TXT = {
    on: 'Sharing', paused: 'Paused until 9:00 PM', off: 'Off',
  };
  function shareLine(st) {
    if (st.share === 'on') return 'Your phone is recording. jerv can see where you are.';
    if (st.share === 'paused') return 'Your phone stops recording until 9:00 PM, then turns back on by itself. jerv says your location is paused.';
    return 'Your phone records nothing until you turn this back on. Your past history stays.';
  }
  function pick(name, opts, cur, cls = '') {
    return `<div class="pick ${cls}" role="radiogroup">${opts.map(([v, l, ic]) => `<button data-pick="${name}" data-v="${v}" class="${String(cur) === String(v) ? 'on' : ''}">${ic ? icon(ic) : ''}${l}</button>`).join('')}</div>`;
  }
  function shareChip(st) {
    return `<button class="share-chip" data-open="share"><span class="dot ${st.share}"></span>${st.share === 'paused' ? 'Paused' : SHARE_TXT[st.share]}</button>`;
  }
  function sourceCard(st, compact) {
    return `<div class="card pad col" style="gap:4px">
      <div class="row">${icon('phone')}<div class="grow"><div style="font-weight:500">Pixel 10 Pro</div><div class="sm dim">JBrain app · ${st.share === 'on' ? 'last fix 2 min ago' : 'last fix 7:41 PM'}</div></div>
      <span class="sm dim row" style="gap:4px">${icon('batt')}81%</span></div>
      ${compact ? '' : `<div class="lrow" style="margin-top:6px"><span class="grow sm">Location in the background</span><span class="sm ok row" style="gap:4px">${icon('check')}Allowed</span></div>
      <div class="lrow"><span class="grow sm">Precise location</span><span class="sm ok row" style="gap:4px">${icon('check')}On</span></div>
      <div class="lrow"><span class="grow sm">Battery saver</span><span class="sm dim">Off</span></div>
      <div class="lrow"><span class="grow sm">Waiting to send</span><span class="sm dim">0 fixes</span></div>`}
    </div>`;
  }
  function shareBody(st) {
    return `${pick('share', [['on', 'Sharing'], ['paused', 'Paused'], ['off', 'Off']], st.share)}
      ${st.share === 'paused' ? pick('until', [['1h', 'For 1 hour'], ['9pm', 'Until 9 PM'], ['am', 'Until morning']], '9pm', 'sm') : ''}
      <div class="note">${shareLine(st)}</div>
      ${sourceCard(st)}
      <button class="btn quiet" style="justify-content:space-between">Older trackers<span class="row dim3" style="gap:4px">2 revoked${icon('chev')}</span></button>`;
  }
  function visitRow(v, i, st) {
    if (v.kind === 'trip') {
      return `<div class="visit trip" data-visit="${i}"><div class="rail"><i></i><b></b><i></i></div><div class="tx row" style="padding:6px 0 10px">${icon(v.mode)}<span class="nm grow">${v.mode === 'walk' ? 'Walk' : 'Drive'} · ${v.mi} mi · ${dur(v.b - v.a)}</span></div></div>`;
    }
    const p = P[v.p];
    return `<div class="visit ${st.sel === i ? 'sel' : ''} ${v.now ? 'now' : ''}" data-visit="${i}"><div class="rail"><i style="${i === 0 ? 'visibility:hidden' : ''}"></i><b></b><i style="${v.now ? 'visibility:hidden' : ''}"></i></div>
      <div class="tx"><div class="nm">${p.name}${p.addr ? ' <span class="xs dim3">· address</span>' : ''}</div><div class="tm">${v.a === 0 ? 'Since midnight' : t12(v.a)} – ${v.now ? 'now' : t12(v.b)}</div></div>
      <div class="tr">${dur(v.b - v.a)}</div></div>`;
  }
  function visits(st) { return `<div class="visits">${VISITS.map((v, i) => visitRow(v, i, st)).join('')}</div>`; }
  function band(onclick) {
    return `<div class="band">${VISITS.map((v) => `<i style="width:${((v.b - v.a) / (24 * 60)) * 100}%;background:${v.kind === 'stay' ? PLACE_COLOR[v.p] : 'var(--text-3)'};opacity:${v.kind === 'stay' ? 0.85 : 0.5}"></i>`).join('')}<i style="flex:1;background:transparent"></i></div>`;
  }
  function dayStrip(st) {
    return `<div class="days">${DAYS.map(([d, n]) => `<button data-pick="day" data-v="${n}" class="${st.day === n ? 'on' : ''}">${d === 'Tue' ? 'Today' : d}<b>${n}</b></button>`).join('')}<button aria-label="Pick a date">${icon('cal')}</button></div>`;
  }
  function sheet(id, title, body) {
    return `<div class="sheet" data-sheet="${id}"><div class="grab" data-close></div><div class="shead"><span class="t">${title}</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div><div class="sbody">${body}</div></div>`;
  }
  function layersBody(st) {
    return `<div class="col" style="gap:8px"><span class="lab">Map style</span>${pick('style', [['auto', 'Match the app'], ['dark', 'Dark'], ['light', 'Light']], st.style)}</div>
      <div class="card pad" style="padding-top:2px;padding-bottom:2px">
        <div class="lrow"><span class="grow">Saved places</span><button class="sw ${st.places !== false ? 'on' : ''}" data-toggle="places"></button></div>
        <div class="lrow"><span class="grow">Place names on the map</span><button class="sw ${st.labels !== false ? 'on' : ''}" data-toggle="labels"></button></div>
      </div>
      <div class="note">Tiles come from your box, the same tile service as today. No tile host sees your phone.</div>`;
  }
  function placesBody() {
    return `<div class="card pad" style="padding-top:2px;padding-bottom:2px">${Object.values(P).filter((p) => p.saved).map((p) => `<div class="lrow">${icon('pin')}<span class="grow">${p.name}</span><span class="sm dim3">${p.r * 3} m</span>${icon('chev')}</div>`).join('')}</div>
      <button class="btn">${icon('plus')}Add a place</button>
      <div class="note">A place is saved as a note, so jerv's wiki and your reminders use the same name.</div>`;
  }
  function status() {
    return `<div class="sbar"><span>7:46</span><span class="r">${icon('wifi')}${icon('batt')}</span></div>`;
  }

  function focusOf(i) {
    if (i == null) return null; const v = VISITS[i];
    if (v.kind === 'stay') { const p = P[v.p]; return [p.x - 110, p.y - 110, p.x + 110, p.y + 110]; }
    const xs = v.path.map((q) => q[0]), ys = v.path.map((q) => q[1]); return [Math.min(...xs) - 40, Math.min(...ys) - 40, Math.max(...xs) + 40, Math.max(...ys) + 40];
  }
  // ---- boot: every [data-mock] phone gets its own state ----
  function boot(render) {
    document.querySelectorAll('[data-mock]').forEach((ph) => {
      const st = Object.assign({ share: 'on', mode: 'trail', range: 'today', day: 22, sel: null, style: 'auto', tab: 'now', tray: 'low', scrub: null, span: 'day' }, JSON.parse(ph.dataset.state || '{}'));
      if (st.sel != null && !st.focus) st.focus = focusOf(st.sel);
      const draw = () => {
        const keepPan = {}; ph.querySelectorAll('.map').forEach((mp, i) => { if (mp._pan) keepPan[i] = mp._pan; });
        ph.innerHTML = status() + render(st, api);
        ph.querySelectorAll('.map').forEach((mp, i) => { if (keepPan[i] && !st._refit) mp._pan = keepPan[i]; mountMap(mp, { mode: mp.dataset.mode || st.mode, sel: st.sel, style: st.style, places: st.places, labels: st.labels, scrub: st.scrub, focus: st.focus, st, bottomInset: Number(mp.dataset.inset || 0) }); });
        st._refit = false;
        if (st.open) { ph.querySelector(`[data-sheet="${st.open}"]`)?.classList.add('open'); ph.querySelector('.scrim')?.classList.add('open'); }
      };
      ph.addEventListener('click', (e) => {
        const t = e.target.closest('[data-pick],[data-open],[data-close],[data-toggle],[data-visit],[data-tab],[data-tray],[data-tile]');
        if (!t) return;
        if (t.dataset.pick) { const k = t.dataset.pick; st[k] = isNaN(t.dataset.v) ? t.dataset.v : Number(t.dataset.v); if (k === 'mode' || k === 'span') { st.sel = null; st._refit = true; st.focus = null; } if (k === 'span') st.mode = st.span === 'day' ? 'trail' : 'heat'; }
        else if (t.dataset.open) st.open = t.dataset.open;
        else if (t.dataset.close !== undefined) st.open = null;
        else if (t.dataset.toggle) st[t.dataset.toggle] = st[t.dataset.toggle] === false;
        else if (t.dataset.tab) st.tab = t.dataset.tab;
        else if (t.dataset.tray) st.tray = t.dataset.tray;
        else if (t.dataset.tile) { if (window.LocMock.onTile) window.LocMock.onTile(st, t.dataset.tile); }
        else if (t.dataset.visit) {
          const i = Number(t.dataset.visit); st.sel = st.sel === i ? null : i; const v = VISITS[i]; st._refit = true;
          st.focus = focusOf(st.sel);
          if (st.mode !== 'trail') st.mode = 'trail';
          if (st.onVisit) st.onVisit(st, v);
          if (st.scrubOnVisit) st.scrub = v.kind === 'stay' ? Math.min(v.b, (v.a + v.b) / 2) : (v.a + v.b) / 2;
        }
        draw();
      });
      ph.addEventListener('input', (e) => { if (e.target.dataset.scrub !== undefined) { st.scrub = Number(e.target.value); const q = posAt(st.scrub); const lab = ph.querySelector('[data-scrubtime]'); if (lab) lab.textContent = `${t12(st.scrub)} · ${q.v.kind === 'stay' ? P[q.v.p].name : (q.v.mode === 'walk' ? 'Walking' : 'Driving')}`; const mp = ph.querySelector('.map'); mp._pan = null; const svg = mp.querySelector('svg'); svg.innerHTML = overlay({ scale: mp._scale, mode: st.mode, sel: st.sel, places: st.places, labels: st.labels, scrub: st.scrub }); } });
      draw();
    });
  }
  const api = { icon, pick, shareChip, shareBody, sourceCard, shareLine, visits, band, dayStrip, sheet, layersBody, placesBody, t12, dur, totalMi, VISITS, P, NOW, posAt, SHARE_TXT };
  window.LocMock = Object.assign(window.LocMock || {}, { boot, icon, api });
})();
