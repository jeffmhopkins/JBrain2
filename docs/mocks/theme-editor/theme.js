// Shared model, color math, picker sheet and app sample for the three theme-editor mocks.
// Each direction supplies only render(api, body): presets, the picker and live re-theming
// behave the same in all three, so the owner compares layouts, not wiring.
(function () {
  const IC = {
    back: '<path d="M15 6l-6 6 6 6"/>',
    chev: '<path d="M9 6l6 6-6 6"/>',
    check: '<path d="M5 12l5 5 9-10"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
    reset: '<path d="M4 4v6h6"/><path d="M4.5 15a8 8 0 1 0 1.9-8.3L4 10"/>',
    warn: '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.01"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
    moon: '<path d="M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>',
    wifi: '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1"/>',
    batt: '<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2"/><rect x="5" y="9" width="9" height="6" rx="1" fill="currentColor" stroke="none"/>',
    share: '<circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.2 10.9l7.6-3.8M8.2 13.1l7.6 3.8"/>',
    trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    dice: '<rect x="4" y="4" width="16" height="16" rx="3"/><circle cx="9" cy="9" r="1.2" fill="currentColor"/><circle cx="15" cy="15" r="1.2" fill="currentColor"/><circle cx="15" cy="9" r="1.2" fill="currentColor"/><circle cx="9" cy="15" r="1.2" fill="currentColor"/>',
    chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  };
  const icon = (n, cls = '') => `<svg class="ic ${cls}" viewBox="0 0 24 24">${IC[n]}</svg>`;

  // The twelve colors a person can set. Everything else (tints, deepened words in light,
  // the scrim, syntax colors) is derived from these, so a custom theme can't half-apply.
  const TOKENS = [
    { k: 'bg', label: 'Background', group: 'Surfaces', what: 'Behind everything' },
    { k: 'surface', label: 'Cards', group: 'Surfaces', what: 'Cards, sheets, the composer' },
    { k: 'surface-2', label: 'Raised', group: 'Surfaces', what: 'Inputs, chips, pressed rows' },
    { k: 'border', label: 'Lines', group: 'Surfaces', what: 'Card edges and dividers' },
    { k: 'text', label: 'Text', group: 'Text', what: 'Body and titles' },
    { k: 'text-2', label: 'Secondary text', group: 'Text', what: 'Values, captions' },
    { k: 'text-3', label: 'Faint text', group: 'Text', what: 'Section labels, hints' },
    { k: 'steel', label: 'Accent', group: 'Accents', what: 'Links, selected, primary buttons' },
    { k: 'green', label: 'Good', group: 'Accents', what: 'Switches on, success' },
    { k: 'amber', label: 'Warning', group: 'Accents', what: 'Waiting, stale' },
    { k: 'rose', label: 'Danger', group: 'Accents', what: 'Delete, errors' },
    { k: 'violet', label: 'jerv', group: 'Accents', what: "jerv's chips and marks" },
  ];
  const ACC = { steel: '#7fa7c9', green: '#8fbc9a', amber: '#c9a36a', rose: '#cf8a8f', violet: '#a493c9' };
  const DARK = { bg: '#0e0f11', surface: '#17181b', 'surface-2': '#1e2024', border: '#26282c', text: '#e6e7e9', 'text-2': '#9a9da3', 'text-3': '#5c5f66', ...ACC };
  const PRESETS = [
    { id: 'dark', name: 'Dark', builtin: true, c: { ...DARK } },
    { id: 'dark-plus', name: 'Dark+', builtin: true, c: { ...DARK, border: '#464a52' } },
    { id: 'light', name: 'Light', builtin: true, c: { bg: '#f7f7f5', surface: '#ffffff', 'surface-2': '#f0f0ee', border: '#e2e2df', text: '#1a1b1e', 'text-2': '#5c5f66', 'text-3': '#9a9da3', ...ACC } },
    { id: 'black', name: 'Black', builtin: true, c: { ...DARK, bg: '#000000', surface: '#0b0b0c', 'surface-2': '#151618', border: '#2a2c30' } },
    { id: 'midnight', name: 'Midnight', builtin: true, c: { bg: '#0b1018', surface: '#121a26', 'surface-2': '#18222f', border: '#26334a', text: '#e3e8f0', 'text-2': '#93a0b4', 'text-3': '#56637a', steel: '#7fb0e0', green: '#86c4a2', amber: '#d2a865', rose: '#d78893', violet: '#a99ad8' } },
    { id: 'paper', name: 'Paper', builtin: true, c: { bg: '#f4efe6', surface: '#fbf8f2', 'surface-2': '#ece5d8', border: '#ddd3c2', text: '#2a241c', 'text-2': '#6b6152', 'text-3': '#a3988a', steel: '#6f93b3', green: '#7fa889', amber: '#c0934f', rose: '#c27a7f', violet: '#957fb8' } },
  ];

  // ---------- color math ----------
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  function hexRgb(h) { h = h.replace('#', ''); if (h.length === 3) h = h.split('').map((x) => x + x).join(''); const n = parseInt(h, 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  const rgbHex = (r, g, b) => '#' + [r, g, b].map((v) => Math.round(clamp(v, 0, 255)).toString(16).padStart(2, '0')).join('');
  function lum(h) { return hexRgb(h).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0); }
  function contrast(a, b) { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }
  function mix(a, b, t) { const A = hexRgb(a), B = hexRgb(b); return rgbHex(...A.map((v, i) => v * t + B[i] * (1 - t))); }
  const rgba = (h, a) => { const [r, g, b] = hexRgb(h); return `rgba(${r}, ${g}, ${b}, ${a})`; };
  function hsv2hex(h, s, v) { const f = (n) => { const k = (n + h / 60) % 6; return v - v * s * Math.max(0, Math.min(k, 4 - k, 1)); }; return rgbHex(f(5) * 255, f(3) * 255, f(1) * 255); }
  function hex2hsv(hex) { const [r, g, b] = hexRgb(hex).map((x) => x / 255); const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn; let h = 0; if (d) { h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4; h *= 60; if (h < 0) h += 360; } return [h, mx ? d / mx : 0, mx]; }
  function hsl2hex(h, s, l) { s /= 100; l /= 100; const a = s * Math.min(l, 1 - l); const f = (n) => { const k = (n + h / 30) % 12; return l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)); }; return rgbHex(f(0) * 255, f(8) * 255, f(4) * 255); }
  const isLight = (c) => lum(c.bg) > 0.4;

  // Everything the app derives from the twelve, set inline on a phone or a preview.
  function vars(c) {
    const light = isLight(c);
    const v = { 'color-scheme': light ? 'light' : 'dark' };
    TOKENS.forEach((t) => (v['--' + t.k] = c[t.k]));
    ['steel', 'green', 'amber', 'rose', 'violet'].forEach((a) => {
      v[`--${a}-tint`] = rgba(c[a], 0.13);
      v[`--${a === 'green' ? 'ok' : a === 'amber' ? 'warn' : a === 'rose' ? 'danger' : a}-text`] = light ? mix(c[a], c.text, 0.52) : c[a];
    });
    v['--accent'] = c.steel; v['--accent-tint'] = v['--steel-tint']; v['--danger-tint'] = v['--rose-tint'];
    v['--scrim'] = rgba(c.bg, 0.6);
    v['--surface-composer'] = light ? c.surface : mix(c.surface, c.bg, 0.6);
    v['--shadow-card'] = light ? '0 1px 2px rgba(0,0,0,.06)' : 'none';
    return v;
  }
  const styleOf = (c) => Object.entries(vars(c)).map(([k, x]) => `${k}:${x}`).join(';');
  function applyTo(el, c) { Object.entries(vars(c)).forEach(([k, x]) => el.style.setProperty(k, x)); }

  // Readability checks shown beside the colors (WCAG AA: 4.5 for words, 3 for faint/large).
  function checks(c) {
    return [
      { label: 'Text on background', r: contrast(c.text, c.bg), min: 4.5 },
      { label: 'Secondary text on cards', r: contrast(c['text-2'], c.surface), min: 4.5 },
      { label: 'Faint text on cards', r: contrast(c['text-3'], c.surface), min: 2.2 },
      { label: 'Accent on cards', r: contrast(c.steel, c.surface), min: 3 },
      { label: 'Lines against cards', r: contrast(c.border, c.surface), min: 1.15 },
    ];
  }
  const failing = (c) => checks(c).filter((x) => x.r < x.min);

  // A small, real slice of the app: a stream note, a jerv answer, buttons, chips and a switch.
  function sample(c, opts = {}) {
    const mini = opts.mini;
    return `<div class="smp${mini ? ' mini' : ''}${opts.bg ? ' haspic' : ''}" style="${styleOf(c)}">${opts.bg ? bgLayer(c, opts.bg, 0) : ''}
      <div class="smp-card" data-tok="surface">
        <div class="smp-head"><span class="smp-lab" data-tok="text-3">TODAY · 8:07 AM</span><span class="chip violet" data-tok="violet">jerv</span></div>
        <div class="smp-body" data-tok="text">Swim bag is packed. Remind me about the permission slip Thursday.</div>
        <div class="smp-meta" data-tok="text-2">Kitchen · 2 entities</div>
        ${mini ? '' : `<div class="smp-row"><span class="chip ok" data-tok="green">Saved</span><span class="chip amber" data-tok="amber">Waiting</span><span class="chip rose" data-tok="rose">Failed</span></div>`}
      </div>
      ${mini ? '' : `<div class="smp-card smp-set" data-tok="border">
        <div class="smp-line"><span data-tok="text">Notify when jerv answers</span><span class="sw on" data-tok="green"></span></div>
        <div class="smp-line"><span data-tok="text">Theme</span><span class="smp-val" data-tok="text-2">Dark+</span></div>
        <div class="smp-btns"><span class="btn primary" data-tok="steel">Open chat</span><span class="btn ghost" data-tok="surface-2">Later</span><span class="btn danger" data-tok="rose">Delete</span></div>
      </div>`}
    </div>`;
  }


  // ---------- background pictures ----------
  // A theme can carry a set of pictures. Each new conversation takes the next one and keeps
  // it for good; the darkness is the theme's own background color laid over the picture.
  const CONVOS = ['Research', 'Swim bag plans', 'Wednesday pickup', 'Garden lights', 'Box update'];
  const GEN_POOL = { aurora: [1, 2, 3, 4, 5, 6].map((n) => `img/aurora-${n}.jpg`), dusk: [1, 2, 3, 4].map((n) => `img/dusk-${n}.jpg`), other: ['img/blobs.jpg', 'img/forest.jpg'] };
  function overlay(c, dim) { const [r, g, b] = hexRgb(c.bg); return `rgba(${r},${g},${b},${dim / 100})`; }
  function bgLayer(c, bg, i = 0) {
    if (!bg || !bg.set.length) return '';
    const src = bg.set[i % bg.set.length];
    return `<div class="bgpic" style="background-image:url(${src})"></div><div class="bgdim" style="background:${overlay(c, bg.dim)}"></div>`;
  }
  // The chat screen as it would look: title, an answer, your words, the glass omnibox.
  function chatShot(c, bg, i = 0, opts = {}) {
    const title = opts.title || CONVOS[i % CONVOS.length];
    return `<div class="chs${opts.mini ? ' mini' : ''}" style="${styleOf(c)}">${bgLayer(c, bg, i)}
      <div class="chs-top">${title}</div>
      <div class="chs-msgs">
        <div class="chs-me">Can you pack the swim bag list for Thursday?</div>
        <div class="chs-bot">Towel, goggles, the green cap, and the permission slip. I set a reminder for 7:15.</div>
      </div>
      <div class="chs-omni"><div class="chs-tabs"><span>Entry</span><span class="on">Research</span><span>Brain</span></div><div class="chs-in">Ask the web, or work a problem…</div></div>
    </div>`;
  }

  // ---------- phone + state ----------
  const statusBar = () => `<div class="sbar"><span>8:07</span><span class="r">${icon('wifi')}${icon('batt')}</span></div>`;
  function seed() {
    return {
      presets: PRESETS.map((p) => ({ ...p, c: { ...p.c } })).concat([
        { id: 'mine-2', name: 'Northern lights', c: { ...DARK, steel: '#7fc9c0', border: '#2a3036' }, bg: { set: [1, 2, 3, 4, 5, 6].map((n) => `img/aurora-${n}.jpg`), dim: 55, nightly: true, count: 6, idea: 'Northern lights over a dark ridge, wide sky' } },
        { id: 'mine-1', name: 'Kitchen at night', c: { ...DARK, bg: '#100d0b', surface: '#1a1613', 'surface-2': '#231e1a', border: '#3a322b', text: '#ece4da', 'text-2': '#a89a8b', 'text-3': '#6a5f55', steel: '#d0a070' } },
      ]),
      activeId: 'dark-plus',
      darkId: 'dark-plus',
      lightId: 'light',
      mode: 'fixed', // fixed | system
      draft: null, // { baseId, c } while editing an unsaved change
      sel: 'steel',
      nextId: 2,
    };
  }

  function mount(phone, render) {
    const st = seed();
    if (phone.dataset.active) st.activeId = phone.dataset.active;
    if (phone.dataset.mode) st.mode = phone.dataset.mode;
    phone.innerHTML = `${statusBar()}<div class="topbar"><button class="ibtn" aria-label="Back">${icon('back')}</button><span class="ttl" data-ttl>Theme</span><span data-top></span></div><div class="body" data-body></div><div class="scrim"></div><div class="sheet"></div><div class="toast"></div>`;
    const body = phone.querySelector('[data-body]');
    const scrim = phone.querySelector('.scrim'), sheet = phone.querySelector('.sheet'), toastEl = phone.querySelector('.toast');
    const api = { st, icon, TOKENS, phone, sample, styleOf, checks, failing, contrast, mix, hsl2hex, hex2hsv, hsv2hex, isLight, lum };
    api.preset = (id) => st.presets.find((p) => p.id === id);
    api.active = () => api.preset(st.activeId);
    api.colors = () => (st.draft ? st.draft.c : api.active().c);
    api.dirty = () => !!st.draft;
    api.setColor = (k, hex) => {
      if (!st.draft) st.draft = { baseId: st.activeId, c: { ...api.active().c } };
      st.draft.c[k] = hex;
      if (!api.active().builtin) { api.active().c = { ...st.draft.c }; st.draft = null; }
      api.paint();
    };
    api.setColors = (c) => { if (!st.draft) st.draft = { baseId: st.activeId, c: { ...api.active().c } }; Object.assign(st.draft.c, c); if (!api.active().builtin) { api.active().c = { ...st.draft.c }; st.draft = null; } api.paint(); };
    api.pick = (id) => { st.activeId = id; st.draft = null; api.rerender(); };
    api.saveAs = (name) => {
      const id = 'mine-' + st.nextId++;
      st.presets.push({ id, name: name || `${api.active().name} (mine)`, c: { ...api.colors() }, bg: api.bg() ? { ...api.bg(), set: [...api.bg().set] } : undefined });
      st.activeId = id; st.draft = null; toast(`Saved as “${api.active().name}”. It’s yours to change.`); api.rerender();
    };
    api.discard = () => { st.draft = null; api.rerender(); toast('Back to ' + api.active().name + '.'); };
    api.resetColor = (k) => { const base = PRESETS.find((p) => p.id === (st.draft ? st.draft.baseId : st.activeId)); if (base) api.setColor(k, base.c[k]); };
    api.remove = (id) => { st.presets = st.presets.filter((p) => p.id !== id); if (st.activeId === id) st.activeId = 'dark-plus'; closeSheet(); toast('Deleted.'); api.rerender(); };
    api.paint = () => { applyTo(phone, api.colors()); if (render.paint) render.paint(api, body); else api.rerender(true); };
    api.rerender = (keepScroll) => { const y = body.scrollTop; render(api, body, phone.querySelector('[data-top]')); applyTo(phone, api.colors()); if (keepScroll) body.scrollTop = y; };

    function openSheet(title, html, foot, wire) {
      sheet.innerHTML = `<div class="grab"></div><div class="shead"><span class="t">${title}</span><button class="ibtn" data-x aria-label="Close">${icon('x')}</button></div><div class="sbody">${html}</div>${foot ? `<div class="sfoot">${foot}</div>` : ''}`;
      scrim.style.display = 'block';
      requestAnimationFrame(() => { scrim.classList.add('open'); sheet.classList.add('open'); });
      sheet.querySelector('[data-x]').onclick = closeSheet;
      sheet.querySelector('.grab').onclick = closeSheet;
      scrim.onclick = closeSheet;
      if (wire) wire(sheet);
    }
    function closeSheet() { scrim.classList.remove('open'); sheet.classList.remove('open'); setTimeout(() => (scrim.style.display = 'none'), 180); }
    let tt;
    function toast(msg) { toastEl.textContent = msg; toastEl.classList.add('show'); clearTimeout(tt); tt = setTimeout(() => toastEl.classList.remove('show'), 2400); }
    api.openSheet = openSheet; api.closeSheet = closeSheet; api.toast = toast;

    // The color picker: a shade square + hue strip + hex field + this theme's own colors
    // as quick picks. Changes apply live; Reset puts back the preset's value.
    api.picker = (k, opts = {}) => {
      const t = TOKENS.find((x) => x.k === k);
      let [h, s, v] = hex2hsv(api.colors()[k]);
      const html = `<div class="pk">
        <div class="pk-sq" data-sq><i data-dot></i></div>
        <div class="pk-hue" data-hue><i data-hdot></i></div>
        <div class="row"><span class="pk-sw" data-now></span><input class="input mono pk-hex" data-hex maxlength="7" spellcheck="false"><button class="btn ghost" data-reset>${icon('reset')}Reset</button></div>
        <div class="lab">From this theme</div>
        <div class="pk-quick">${TOKENS.map((x) => `<button class="pk-q" data-q="${x.k}" title="${x.label}" style="background:${api.colors()[x.k]}"></button>`).join('')}</div>
        <div class="pk-chk" data-chk></div>
      </div>`;
      openSheet(t.label, html, `<button class="btn primary block" data-done>Done</button>`, (sh) => {
        const sq = sh.querySelector('[data-sq]'), hue = sh.querySelector('[data-hue]'), hex = sh.querySelector('[data-hex]');
        const upd = (fromHex) => {
          const col = hsv2hex(h, s, v);
          sq.style.background = `linear-gradient(to top, #000, transparent), linear-gradient(to right, #fff, hsl(${h} 100% 50%))`;
          sh.querySelector('[data-dot]').style.cssText = `left:${s * 100}%;top:${(1 - v) * 100}%;background:${col}`;
          sh.querySelector('[data-hdot]').style.left = `${(h / 360) * 100}%`;
          sh.querySelector('[data-now]').style.background = col;
          if (!fromHex) hex.value = col;
          api.setColor(k, col);
          const rel = checks(api.colors()).filter((c) => c.label.toLowerCase().includes(t.label.toLowerCase().split(' ')[0]) || (k === 'bg' && c.label.includes('background')) || (k === 'surface' && c.label.includes('cards')));
          sh.querySelector('[data-chk]').innerHTML = rel.map((c) => `<div class="ck ${c.r < c.min ? 'bad' : ''}">${c.r < c.min ? icon('warn') : icon('check')}<span class="grow">${c.label}</span><span class="mono">${c.r.toFixed(1)}:1</span></div>`).join('');
        };
        const drag = (el, fn) => { const go = (e) => { const r = el.getBoundingClientRect(); fn(clamp((e.clientX - r.left) / r.width, 0, 1), clamp((e.clientY - r.top) / r.height, 0, 1)); upd(); }; el.onpointerdown = (e) => { el.setPointerCapture(e.pointerId); go(e); el.onpointermove = go; }; el.onpointerup = () => (el.onpointermove = null); };
        drag(sq, (x, y) => { s = x; v = 1 - y; });
        drag(hue, (x) => { h = x * 359.9; });
        hex.oninput = () => { if (/^#[0-9a-f]{6}$/i.test(hex.value)) { [h, s, v] = hex2hsv(hex.value); upd(true); } };
        sh.querySelectorAll('[data-q]').forEach((b) => (b.onclick = () => { [h, s, v] = hex2hsv(api.colors()[b.dataset.q]); upd(); }));
        sh.querySelector('[data-reset]').onclick = () => { api.resetColor(k); [h, s, v] = hex2hsv(api.colors()[k]); upd(); };
        sh.querySelector('[data-done]').onclick = () => { closeSheet(); api.rerender(true); };
        upd();
      });
    };


    api.bg = () => (st.draft ? st.draft.bg : api.active().bg);
    api.setBg = (bg) => {
      if (api.active().builtin) { if (!st.draft) st.draft = { baseId: st.activeId, c: { ...api.active().c } }; st.draft.bg = bg; }
      else api.active().bg = bg;
      api.rerender(true);
    };
    api.bgRow = () => {
      const bg = api.bg();
      const th = bg && bg.set.length ? bg.set.slice(0, 3).map((x) => `<i style="background-image:url(${x.startsWith('gen:') ? '' : x})"></i>`).join('') : '<span class="none"></span>';
      return `<div class="bgrow" data-bgrow><span class="thumbs">${th}</span><div class="grow"><div class="nm">Background picture</div><div class="wh">${bg && bg.set.length ? `${bg.set.length} picture${bg.set.length > 1 ? 's, a new one each conversation' : ''} · ${bg.dim}% dark` : 'None · plain background color'}</div></div>${icon('chev')}</div>`;
    };
    api.wireBgRow = (root) => { const r = root.querySelector('[data-bgrow]'); if (r) r.onclick = () => api.bgSheet(); };
    api.chatShot = (i, opts) => chatShot(api.colors(), api.bg(), i, opts);
    api.bgLayer = (i) => bgLayer(api.colors(), api.bg(), i);
    // The Background sheet: the set, darkness, add a photo, generate more.
    api.bgSheet = () => {
      const draw = (sh) => {
        const bg = api.bg() || { set: [], dim: 55 };
        sh.querySelector('.sbody').innerHTML = `
          <div class="bg-prev">${chatShot(api.colors(), bg.set.length ? bg : null, 0, { mini: true })}</div>
          <div class="field"><div class="row"><span class="lab grow">Darkness</span><span class="mono sm dim" data-dv>${bg.dim}%</span></div>
            <input type="range" class="rng" min="20" max="90" step="5" value="${bg.dim}" data-dim>
            <div class="row xs dim3"><span class="grow">More picture</span><span>More readable</span></div></div>
          <div class="row"><span class="lab grow">Pictures · ${bg.set.length}</span>${bg.set.length > 1 ? '<span class="xs dim">A new one for each conversation</span>' : ''}</div>
          <div class="bg-grid">${bg.set.map((src, i) => `<div class="bg-t" style="background-image:url(${src})">${src.startsWith('gen:') ? '<span class="bg-wait"><i></i></span>' : `<button class="bg-x" data-rm="${i}" aria-label="Remove">${icon('x')}</button>`}</div>`).join('')}
            <button class="bg-add" data-photo>${icon('plus')}<span>Photo</span></button>
            <button class="bg-add" data-gen>${icon('dice')}<span>Generate</span></button></div>
          <div class="card night">
            <div class="row"><div class="grow"><div class="sm">New pictures every night</div><div class="xs dim">${bg.nightly ? `A workflow at 2 AM. Last night: ${bg.set.length} made at 2:06 AM.` : 'A fresh set from the idea, made at 2 AM'}</div></div><span class="swhit" data-night><span class="sw ${bg.nightly ? 'on' : ''}"></span></span></div>
            ${bg.nightly ? `<div class="night-idea"><span class="xs dim3">Idea</span><span class="sm grow ell">${bg.idea || 'Add an idea to generate from'}</span><button class="linkbtn" data-editidea>Edit</button></div>
            <div class="row"><span class="sm dim grow">Pictures each night</span><div class="seg mini">${[4, 6, 10].map((x) => `<button data-nc="${x}" class="${(bg.count || 6) === x ? 'on' : ''}">${x}</button>`).join('')}</div></div>
            <p class="xs dim3" style="margin:0">Chats you've already opened keep their pictures. If a night's run fails, today's set stays.</p>` : ''}
          </div>
          ${bg.set.length ? `<button class="linkbtn" data-none style="color:var(--danger-text)">Remove the background</button>` : ''}`;
        sh.querySelector('.sbody').querySelectorAll('.bg-t').forEach((el, i) => { const src = bg.set[i]; if (src.startsWith('gen:')) el.style.backgroundImage = ''; });
        const dim = sh.querySelector('[data-dim]');
        dim.oninput = () => { bg.dim = +dim.value; sh.querySelector('[data-dv]').textContent = bg.dim + '%'; sh.querySelector('.bgdim') && (sh.querySelector('.bgdim').style.background = overlay(api.colors(), bg.dim)); };
        dim.onchange = () => { api.setBg({ ...bg }); };
        sh.querySelectorAll('[data-rm]').forEach((b) => (b.onclick = () => { bg.set.splice(+b.dataset.rm, 1); api.setBg({ ...bg, set: [...bg.set] }); draw(sh); }));
        sh.querySelector('[data-photo]').onclick = () => { bg.set.push('img/forest.jpg'); api.setBg({ ...bg, set: [...bg.set] }); draw(sh); toast('Added a photo from your gallery.'); };
        sh.querySelector('[data-gen]').onclick = () => api.genSheet();
        sh.querySelector('[data-night]').onclick = () => { bg.nightly = !bg.nightly; if (!bg.idea) bg.idea = 'Northern lights over a dark ridge, wide sky'; api.setBg({ ...bg }); draw(sh); };
        sh.querySelectorAll('[data-nc]').forEach((b) => (b.onclick = () => { bg.count = +b.dataset.nc; api.setBg({ ...bg }); draw(sh); }));
        const ei = sh.querySelector('[data-editidea]'); if (ei) ei.onclick = () => api.genSheet();
        const none = sh.querySelector('[data-none]'); if (none) none.onclick = () => { api.setBg(null); closeSheet(); };
      };
      openSheet('Background', '', `<button class="btn primary block" data-done>Done</button>`, (sh) => { draw(sh); sh.querySelector('[data-done]').onclick = closeSheet; api._bgDraw = () => draw(sh); });
    };
    // Generate: one idea, a count. Runs on the box in the background; pictures land in the
    // set as they finish, and chatting keeps working meanwhile.
    api.genSheet = () => {
      const bg = api.bg() || { set: [], dim: 55 };
      let n = 4;
      openSheet('Generate backgrounds', `
        <div class="field"><span class="lab">Idea</span><textarea class="input" rows="2" data-idea style="padding:10px 12px;resize:none">${bg.idea || 'Northern lights over a dark ridge, wide sky'}</textarea></div>
        <div class="row" style="gap:6px;flex-wrap:wrap">${['Northern lights', 'Mountains at dusk', 'Soft color', 'Misty forest'].map((x) => `<span class="chip" data-sug="${x}" style="cursor:pointer">${x}</span>`).join('')}</div>
        <div class="field"><span class="lab">How many</span><div class="seg">${[1, 4, 10].map((x) => `<button data-n="${x}" class="${x === n ? 'on' : ''}">${x}</button>`).join('')}</div></div>
        <div class="row"><span class="sm grow">Also make a new set every night</span><span class="swhit" data-gn><span class="sw ${bg.nightly ? 'on' : ''}"></span></span></div>
        <p class="sm dim" style="margin:0">Made at this phone's screen size, 1080 × 2410, each a different take on the idea, with the busy parts kept away from the omnibox and the chat text. They're made on the box in the background, about 20 seconds each, and show up here as they finish.</p>`,
        `<button class="btn ghost" data-c>Cancel</button><button class="btn primary" data-go>Generate</button>`, (sh) => {
          sh.querySelectorAll('[data-n]').forEach((b) => (b.onclick = () => { n = +b.dataset.n; sh.querySelectorAll('[data-n]').forEach((x) => x.classList.toggle('on', x === b)); }));
          sh.querySelectorAll('[data-sug]').forEach((b) => (b.onclick = () => (sh.querySelector('[data-idea]').value = b.dataset.sug)));
          sh.querySelector('[data-c]').onclick = () => api.bgSheet();
          sh.querySelector('[data-gn]').onclick = (e) => { bg.nightly = !bg.nightly; e.currentTarget.firstChild.classList.toggle('on', bg.nightly); };
          sh.querySelector('[data-go]').onclick = () => {
            const idea = sh.querySelector('[data-idea]').value;
            const pool = /dusk|mountain/i.test(idea) ? GEN_POOL.dusk : /aurora|northern|lights/i.test(idea) ? GEN_POOL.aurora : GEN_POOL.other;
            const start = bg.set.length;
            const set = [...bg.set, ...Array.from({ length: n }, (_, i) => 'gen:' + i)];
            api.setBg({ ...bg, set, idea, count: bg.count || Math.max(n, 4) });
            toast(`Making ${n} on the box. Keep chatting; they'll appear as they finish.`);
            api.bgSheet();
            for (let i = 0; i < n; i++) setTimeout(() => { const b = api.bg(); if (!b) return; b.set[start + i] = pool[i % pool.length]; api.setBg({ ...b, set: [...b.set] }); api._bgDraw && sheet.classList.contains('open') && api._bgDraw(); }, 1400 * (i + 1));
          };
        });
    };

    api.saveSheet = () => {
      openSheet('Save as a new theme', `<div class="field"><span class="lab">Name</span><input class="input" data-name value="${api.active().name} (mine)"></div><p class="sm dim" style="margin:0">${api.active().builtin ? `${api.active().name} stays as it was. Your copy shows up with your other themes and can be changed any time.` : ''}</p>`,
        `<button class="btn ghost" data-cancel>Cancel</button><button class="btn primary" data-ok>Save</button>`, (sh) => {
          sh.querySelector('[data-cancel]').onclick = closeSheet;
          sh.querySelector('[data-ok]').onclick = () => { closeSheet(); api.saveAs(sh.querySelector('[data-name]').value.trim()); };
        });
    };

    api.rerender();
    if (phone.dataset.open && render.open) setTimeout(() => render.open(api, phone.dataset.open), 50);
    return api;
  }

  function boot(render) { document.querySelectorAll('[data-mock]').forEach((p) => mount(p, render)); }
  window.ThemeMock = { boot, icon, TOKENS, PRESETS, sample, styleOf, chatShot, bgLayer };
})();
