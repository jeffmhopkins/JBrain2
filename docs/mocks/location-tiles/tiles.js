// Shared Tile pieces for the three Tile directions. All data here is made up: Tile names,
// places and times are invented, shaped like what the Tile login thread will return
// (name, last heard when / where / by what, a signal strength when near the box or phone).
(function () {
  const TI = {
    tag: '<rect x="4.5" y="4.5" width="15" height="15" rx="3.8"/><circle cx="15.3" cy="8.7" r="1.3"/>',
    box: '<rect x="3.5" y="6" width="17" height="12" rx="2.5"/><path d="M7 10h4M7 14h2"/><circle cx="16.5" cy="12" r="1.2"/>',
    phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
    cloud: '<path d="M7 18.5h10a4 4 0 00.6-7.95A5.5 5.5 0 006.6 9.2 4.7 4.7 0 007 18.5z"/>',
    bell: '<path d="M6 16V11a6 6 0 0112 0v5l1.5 2h-15L6 16z"/><path d="M10 20.5a2 2 0 004 0"/>',
    chev: '<path d="M9 6l6 6-6 6"/>',
    back: '<path d="M15 5l-7 7 7 7"/>',
    alert: '<path d="M12 4l9 16H3l9-16z"/><path d="M12 10v4M12 17.2v.1"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    minus: '<path d="M5 12h14"/>',
    route: '<circle cx="6" cy="18" r="2"/><circle cx="18" cy="6" r="2"/><path d="M8 18h6a3 3 0 000-6h-4a3 3 0 010-6h6"/>',
  };
  const ti = (n, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${TI[n]}</svg>`;

  // by: 'box' | 'phone' | 'net'. bars: 0..4, only while the box or the phone can hear it.
  const TILES = [
    { id: 'keys', name: 'Keys', place: 'Home', by: 'box', ago: '1 min ago', at: '7:45 PM', bars: 4, x: 652, y: 738, r: 10, hist: [['box', '7:45 PM', 'Home'], ['phone', '7:02 PM', 'Home'], ['phone', '5:41 PM', 'Gym']] },
    { id: 'wallet', name: 'Wallet', place: 'With you', at: '7:44 PM', by: 'phone', ago: '2 min ago', bars: 3, x: 556, y: 802, r: 12, hist: [['phone', '7:44 PM', 'Home'], ['phone', '12:30 PM', 'W Pine St'], ['phone', '8:15 AM', 'Corner Coffee']] },
    { id: 'car', name: 'Car', place: 'Driveway, Home', by: 'box', ago: '6 min ago', at: '7:40 PM', bars: 1, x: 664, y: 846, r: 18, hist: [['box', '7:40 PM', 'Home'], ['phone', '7:02 PM', 'Home'], ['phone', '5:20 PM', 'Office']] },
    { id: 'backpack', name: 'Backpack', place: 'Office', by: 'phone', ago: '2 h ago', at: '5:18 PM', bars: 0, left: true, x: 856, y: 1002, r: 22, hist: [['phone', '5:18 PM', 'Office'], ['phone', '8:31 AM', 'Office'], ['box', '7:50 AM', 'Home']] },
    { id: 'gymbag', name: 'Gym bag', place: 'Gym', by: 'net', ago: 'yesterday', at: 'Mon 6:30 PM', bars: 0, later: true, x: 996, y: 1176, r: 40, hist: [['net', 'Mon 6:30 PM', 'Gym'], ['phone', 'Mon 5:55 PM', 'Gym']] },
  ];
  const BY = { box: 'the box', phone: 'your phone', net: "Tile's network" };
  const BY_ICON = { box: 'box', phone: 'phone', net: 'cloud' };
  const BARS_WORD = ['', 'Faint', 'In range', 'Nearby', 'Right here'];
  const byId = (id) => TILES.find((t) => t.id === id);

  function bars(n) {
    if (!n) return '';
    const b = [0, 1, 2, 3].map((i) => `<rect x="${2 + i * 5}" y="${16 - i * 4}" width="3" height="${4 + i * 4}" rx="1" ${i < n ? 'fill="currentColor"' : 'fill="currentColor" opacity=".22"'}/>`).join('');
    return `<span class="bars" title="${BARS_WORD[n]}"><svg viewBox="0 0 22 22" aria-hidden="true">${b}</svg>${BARS_WORD[n]}</span>`;
  }
  function heard(t) { return `${ti(BY_ICON[t.by], 'ic xs-ic')}Heard by ${BY[t.by]} · ${t.ago}`; }
  function tileIcon(t) { return `<span class="tile-ic ${t.left ? 'left' : ''} ${t.bars ? 'near' : ''}">${ti('tag')}</span>`; }

  function row(t, st, extra = '') {
    return `<div class="trow ${st.tile === t.id ? 'sel' : ''}" data-tile="${t.id}">${tileIcon(t)}
      <div class="grow"><div class="tn">${t.name}${t.later ? ' <span class="later">later</span>' : ''}</div><div class="th">${t.left ? `<span class="warn">Left at ${t.place}</span>` : t.place}</div><div class="th dim3">${heard(t)}</div></div>
      <div class="tr2">${t.bars ? bars(t.bars) : `<span class="xs dim3">${t.at}</span>`}</div>${extra}</div>`;
  }

  function detail(t) {
    return `<div class="row" style="gap:12px">${tileIcon(t)}<div class="grow"><div style="font-size:var(--fs-title);font-weight:500">${t.name}</div><div class="sm dim">${t.left ? `<span class="warn">Left at ${t.place}</span>` : t.place}</div></div>${t.bars ? bars(t.bars) : ''}</div>
      <div class="card pad" style="padding-top:2px;padding-bottom:2px">
        ${t.hist.map(([by, at, where], i) => `<div class="lrow">${ti(BY_ICON[by])}<div class="grow"><div class="sm">${where}</div><div class="xs dim3">Heard by ${BY[by]}${by === 'net' ? ' (comes later)' : ''}</div></div><span class="sm ${i ? 'dim3' : 'dim'}">${at}</span></div>`).join('')}
      </div>
      <div class="btns"><button class="btn quiet" disabled style="opacity:.55">${ti('bell')}Ring · coming later</button><button class="btn">${ti('route')}Directions</button></div>
      ${t.left ? `<div class="note">Your phone last heard it at the Office at 5:18 PM, then you drove away. Nothing has heard it since.</div>` : ''}
      ${t.later ? `<div class="note">Tile's own network (other people's phones running the Tile app) is not wired up yet. This is what a sighting from it would look like.</div>` : ''}`;
  }

  // Map markers, drawn into the location mock's SVG in mosaic pixels.
  window.LocMock = window.LocMock || {};
  window.LocMock.extra = (o, k) => {
    const st = o.st; if (!st || !st.tiles) return '';
    let s = '';
    if (st.you) {
      const h = { x: 600, y: 760 };
      s += `<circle cx="${h.x}" cy="${h.y}" r="${20 * k}" fill="var(--steel)" opacity=".18"/><circle cx="${h.x}" cy="${h.y}" r="${7 * k}" fill="var(--steel)" stroke="var(--bg)" stroke-width="${3 * k}"/>`;
    }
    const show = st.tiles === true ? TILES : TILES.filter((t) => st.tiles.includes(t.id));
    for (const t of show) {
      const on = st.tile === t.id; const stale = t.left || t.later;
      const c = t.left ? 'var(--amber)' : t.later ? 'var(--text-3)' : 'var(--green)';
      if (on || st.halo) s += `<circle cx="${t.x}" cy="${t.y}" r="${t.r * 2.2}" fill="${c}" opacity=".12" stroke="${c}" stroke-width="${1.5 * k}" stroke-dasharray="${4 * k} ${4 * k}"/>`;
      const z = on ? 1.25 : 1;
      s += `<g transform="translate(${t.x},${t.y}) scale(${k * z})">
        <rect x="-14" y="-14" width="28" height="28" rx="8" fill="var(--surface)" stroke="${c}" stroke-width="${on ? 3 : 2}" ${stale ? 'stroke-dasharray="3 2.5"' : ''}/>
        <g transform="translate(-9,-9) scale(.75)" fill="none" stroke="var(--text)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${TI.tag}</g>
      </g>`;
      if (st.tileLabels !== false) {
        const w = t.name.length * 7.2 + 18;
        s += `<g transform="translate(${t.x + 18 * k * z},${t.y - 11 * k}) scale(${k})"><rect width="${w}" height="22" rx="11" fill="var(--surface)" stroke="var(--border)"/><text x="${w / 2}" y="15" text-anchor="middle" font-size="12" fill="var(--text)" font-family="system-ui,sans-serif">${t.name}</text></g>`;
      }
    }
    return s;
  };

  function focusTile(t) { return [t.x - 120, t.y - 120, t.x + 120, t.y + 120]; }

  // The shipped Location screen's day view below the fold (day strip, scrub, stops).
  function dayBelow(st, a) {
    return `${a.dayStrip(st)}
      <div style="font-weight:500">7:46 PM · Home</div>
      <div class="scrub"><i style="width:82%"></i><b style="left:82%"></b></div>
      <div class="xs dim3 row" style="justify-content:space-between"><span>Tue 22</span><span>6 AM</span><span>Noon</span><span>6 PM</span><span>Wed 23</span></div>
      ${a.visits(st)}`;
  }
  function header(st, a, title = 'Location') {
    return `<div class="topbar"><button class="ibtn" aria-label="Back">${ti('back')}</button><span class="ttl">${title}</span></div>`;
  }
  function zoom() {
    return `<div class="zoom"><button aria-label="Zoom in">${ti('plus')}</button><button aria-label="Zoom out">${ti('minus')}</button></div>`;
  }

  window.Tiles = { TILES, ti, row, detail, bars, heard, tileIcon, byId, focusTile, dayBelow, header, zoom, BY };
})();
