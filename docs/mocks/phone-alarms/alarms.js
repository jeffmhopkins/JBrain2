// Shared model, clock and sheets for the three Alarms-screen mocks. Each direction supplies only
// render(api): the sheets, switches, countdowns and toasts behave the same in all three, so the
// owner compares layouts, not wiring.
(function () {
  const IC = {
    back: '<path d="M15 6l-6 6 6 6"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    clock: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2M5 4L2 7M19 4l3 3"/>',
    timer: '<circle cx="12" cy="13" r="8"/><path d="M12 13V9M10 2h4"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    note: '<path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
    snooze: '<path d="M4 4h6l-6 7h6M14 10h6l-6 8h6"/>',
    chat: '<path d="M4 5h16v11H9l-5 4z"/>',
    trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    play: '<path d="M7 5l12 7-12 7z"/>',
    panel: '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8M12 17v4"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
    moon: '<path d="M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>',
    wifi: '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1"/>',
    batt: '<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2"/><rect x="5" y="9" width="9" height="6" rx="1" fill="currentColor" stroke="none"/>',
  };
  const icon = (n, cls = '') => `<svg class="ic ${cls}" viewBox="0 0 24 24">${IC[n]}</svg>`;

  // The mock's clock: Tuesday 22 Dec 2026, 11:18 PM, then real seconds. The first alarm,
  // Wednesday 6:30 AM, is 7 h 12 min out.
  const BASE = new Date(2026, 11, 22, 23, 18, 0).getTime();
  const T0 = Date.now();
  const now = () => BASE + (Date.now() - T0);

  const DAY = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const DAY1 = ['S', 'M', 'T', 'W', 'T', 'F', 'S'];
  const SOUNDS = { beacon: 'Beacon', chime: 'Chime', rise: 'Rise' };

  function seed() {
    return {
      alarms: [
        { id: 1, h: 6, m: 30, days: [1, 2, 3, 4, 5], label: 'Wake up', sound: 'beacon', snooze: 10, on: true, by: 'you' },
        { id: 2, h: 7, m: 15, days: [1, 3, 5], label: "Quorra's swim bag", sound: 'chime', snooze: 5, on: true, by: 'jerv', chat: 'School mornings' },
        { id: 3, h: 15, m: 40, days: [], label: 'Pick up Tamsin', sound: 'chime', snooze: 10, on: true, by: 'jerv', chat: 'Wednesday plans' },
        { id: 4, h: 9, m: 0, days: [0, 6], label: 'Weekend', sound: 'rise', snooze: 10, on: false, by: 'you' },
        { id: 5, h: 22, m: 30, days: [0, 1, 2, 3, 4, 5, 6], label: 'Wind down', sound: 'rise', snooze: 10, on: false, by: 'you' },
      ],
      timers: [
        { id: 11, label: 'Pasta', total: 600, ends: now() + 462e3, by: 'you' },
        { id: 12, label: "Tamsin's screen time", total: 1800, ends: now() + 1450e3, by: 'jerv', chat: 'Screen time' },
      ],
      nextId: 20,
    };
  }

  const pad = (n) => String(n).padStart(2, '0');
  function t12(h, m) { return { t: `${((h + 11) % 12) + 1}:${pad(m)}`, ap: h < 12 ? 'AM' : 'PM' }; }
  const tstr = (h, m) => { const x = t12(h, m); return `${x.t} ${x.ap}`; };

  function nextAt(a, from = now()) {
    const d0 = new Date(from);
    for (let i = 0; i < 8; i++) {
      const c = new Date(d0.getFullYear(), d0.getMonth(), d0.getDate() + i, a.h, a.m, 0).getTime();
      if (c > from && (!a.days.length || a.days.includes(new Date(c).getDay()))) return c;
    }
    return null;
  }
  function fmtIn(ms) {
    const min = Math.max(1, Math.round(ms / 60e3));
    if (min < 60) return `${min} min`;
    const h = Math.floor(min / 60), m = min % 60;
    if (h < 24) return m ? `${h} h ${m} min` : `${h} h`;
    const d = Math.floor(h / 24), hh = h % 24;
    return `${d} day${d > 1 ? 's' : ''}${hh ? ` ${hh} h` : ''}`;
  }
  function dayWord(ts) {
    const d = new Date(ts), n = new Date(now());
    const diff = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(n.getFullYear(), n.getMonth(), n.getDate())) / 864e5);
    return diff === 0 ? 'Today' : diff === 1 ? 'Tomorrow' : DAY[d.getDay()];
  }
  function repeatText(a) {
    const s = [...a.days].sort().join(',');
    if (!a.days.length) { const n = nextAt(a); return `Once · ${n ? dayWord(n).toLowerCase() : ''}`; }
    if (s === '1,2,3,4,5') return 'Weekdays';
    if (s === '0,6') return 'Weekends';
    if (a.days.length === 7) return 'Every day';
    return [...a.days].sort((x, y) => ((x + 6) % 7) - ((y + 6) % 7)).map((d) => DAY[d]).join(', ');
  }
  function soonest(st) {
    let best = null;
    st.alarms.filter((a) => a.on).forEach((a) => { const n = nextAt(a); if (n && (!best || n < best.at)) best = { a, at: n }; });
    return best;
  }
  function nextLine(st) {
    const s = soonest(st);
    if (!s) return 'No alarms on';
    return `Next alarm in ${fmtIn(s.at - now())}`;
  }
  function cd(sec) {
    sec = Math.max(0, Math.ceil(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
  }
  const left = (t) => (t.ends - now()) / 1000;

  function statusBar() {
    const d = new Date(now());
    return `<div class="sbar"><span class="mono" data-clock>${t12(d.getHours(), d.getMinutes()).t}</span><span class="r">${icon('clock')}${icon('wifi')}${icon('batt')}</span></div>`;
  }

  // ---- mount -------------------------------------------------------------------------------
  function mount(phone, opts) {
    const st = seed();
    st.tab = phone.dataset.tab || null;
    st.day = phone.dataset.day ? +phone.dataset.day : null;
    const api = { st, icon, t12, tstr, nextAt, fmtIn, dayWord, repeatText, soonest, nextLine, cd, left, DAY, DAY1, SOUNDS, now, opts };
    phone.innerHTML = `${statusBar()}<div class="topbar"><button class="ibtn" aria-label="Back">${icon('back')}</button><span class="ttl">Alarms</span><span data-top></span></div><div class="body" data-body></div><div class="scrim"></div><div class="sheet"></div><div class="toast"></div>`;
    const body = phone.querySelector('[data-body]');
    const scrim = phone.querySelector('.scrim'), sheet = phone.querySelector('.sheet'), toastEl = phone.querySelector('.toast');
    let toastT;

    api.toast = (msg) => { toastEl.textContent = msg; toastEl.classList.add('show'); clearTimeout(toastT); toastT = setTimeout(() => toastEl.classList.remove('show'), 2600); };
    api.rerender = () => { opts.render(api, body, phone.querySelector('[data-top]')); tick(); };
    api.toggle = (id) => {
      const a = st.alarms.find((x) => x.id === id); a.on = !a.on; api.rerender();
      if (a.on) { const n = nextAt(a); api.toast(`${a.label || 'Alarm'} on — rings ${dayWord(n).toLowerCase()} at ${tstr(a.h, a.m)}, in ${fmtIn(n - now())}`); }
      else api.toast(`${a.label || 'Alarm'} off — it won't ring until you turn it back on`);
    };
    api.cancelTimer = (id) => { const t = st.timers.find((x) => x.id === id); st.timers = st.timers.filter((x) => x.id !== id); api.rerender(); api.toast(`${t.label} timer cancelled`); };

    function closeSheet() { scrim.classList.remove('open'); sheet.classList.remove('open'); setTimeout(() => { if (!sheet.classList.contains('open')) scrim.style.display = 'none'; }, 200); }
    function openSheet(html, wire) {
      sheet.innerHTML = html; scrim.style.display = 'block';
      requestAnimationFrame(() => { scrim.classList.add('open'); sheet.classList.add('open'); });
      sheet.querySelector('.grab').onclick = closeSheet;
      sheet.querySelectorAll('[data-close]').forEach((b) => (b.onclick = closeSheet));
      wire(sheet);
    }
    scrim.onclick = closeSheet;

    api.editAlarm = (id, preset) => {
      const src = id ? st.alarms.find((x) => x.id === id) : null;
      const d = src ? { ...src, days: [...src.days] } : { h: 7, m: 0, days: [], label: '', sound: 'beacon', snooze: 10, on: true, by: 'you', ...(preset || {}) };
      let arm = false, playing = null;
      const draw = () => {
        const x = t12(d.h, d.m);
        const pre = d.days.length === 0 ? 'once' : d.days.length === 7 ? 'all' : [...d.days].sort().join(',') === '1,2,3,4,5' ? 'wk' : '';
        const n = nextAt(d);
        return `<div class="grab"></div><div class="shead"><span class="t">${src ? 'Edit alarm' : 'New alarm'}</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
        <div class="sbody">
          <div class="tpick">
            <div class="tcol"><button class="ibtn" data-h="1">${icon('plus')}</button><span class="v">${x.t.split(':')[0]}</span><button class="ibtn" data-h="-1"><svg class="ic" viewBox="0 0 24 24"><path d="M5 12h14"/></svg></button></div>
            <span class="colon">:</span>
            <div class="tcol"><button class="ibtn" data-mm="5">${icon('plus')}</button><span class="v">${x.t.split(':')[1]}</span><button class="ibtn" data-mm="-5"><svg class="ic" viewBox="0 0 24 24"><path d="M5 12h14"/></svg></button></div>
            <div class="ampm"><button class="${x.ap === 'AM' ? 'on' : ''}" data-ap="AM">AM</button><button class="${x.ap === 'PM' ? 'on' : ''}" data-ap="PM">PM</button></div>
          </div>
          <div class="note" style="padding-top:0">Rings ${n ? `${dayWord(n).toLowerCase()} — in ${fmtIn(n - now())}` : ''}</div>
          <div class="field"><span class="lab">Repeat</span>
            <div class="seg"><button data-pre="once" class="${pre === 'once' ? 'on' : ''}">Once</button><button data-pre="wk" class="${pre === 'wk' ? 'on' : ''}">Weekdays</button><button data-pre="all" class="${pre === 'all' ? 'on' : ''}">Every day</button></div>
            <div class="days">${[1, 2, 3, 4, 5, 6, 0].map((i) => `<button data-day="${i}" class="${d.days.includes(i) ? 'on' : ''}" aria-label="${DAY[i]}">${DAY1[i]}</button>`).join('')}</div>
          </div>
          <div class="field"><span class="lab">Label</span><input class="input" data-label placeholder="Alarm" value="${d.label.replace(/"/g, '&quot;')}"></div>
          <div class="field"><span class="lab">Sound</span>
            <div class="seg">${Object.keys(SOUNDS).map((k) => `<button data-sound="${k}" class="${d.sound === k ? 'on' : ''}">${SOUNDS[k]}</button>`).join('')}</div>
            <div class="xs dim3" style="text-align:center">${playing ? `Playing ${SOUNDS[playing]} for a few seconds…` : 'Tap a sound to hear it'}</div>
          </div>
          <div class="field"><div class="row"><span class="lab grow">Snooze</span>
            <div class="stepper"><button class="ibtn" data-sn="-1"><svg class="ic" viewBox="0 0 24 24"><path d="M5 12h14"/></svg></button><span class="v">${d.snooze} min</span><button class="ibtn" data-sn="1">${icon('plus')}</button></div></div>
            <div class="xs dim3">1 to 30 minutes. It rings for 10 minutes before it counts as missed.</div></div>
          ${src && src.by === 'jerv' ? `<div class="byline">${icon('chat')}<span class="ell">jerv set this in “${src.chat}”</span><button class="linkbtn" data-chat>Open chat</button></div>` : ''}
        </div>
        <div class="sfoot">${src ? `<button class="btn ${arm ? 'armed' : 'danger'}" data-del style="flex:${arm ? 1.6 : 0.8}">${icon('trash')}${arm ? 'Tap again to delete' : 'Delete'}</button>` : '<button class="btn ghost" data-close>Cancel</button>'}<button class="btn primary" data-save>${src ? 'Save' : 'Set alarm'}</button></div>`;
      };
      const wire = (sh) => {
        const redraw = () => { const lbl = sh.querySelector('[data-label]'); if (lbl) d.label = lbl.value; sh.innerHTML = draw(); wireAll(sh); };
        const wireAll = (s) => {
          s.querySelector('.grab').onclick = closeSheet; s.querySelectorAll('[data-close]').forEach((b) => (b.onclick = closeSheet));
          s.querySelectorAll('[data-h]').forEach((b) => (b.onclick = () => { const ap = d.h >= 12; let h12 = d.h % 12; h12 = (h12 + +b.dataset.h + 12) % 12; d.h = h12 + (ap ? 12 : 0); redraw(); }));
          s.querySelectorAll('[data-mm]').forEach((b) => (b.onclick = () => { d.m = (d.m + +b.dataset.mm + 60) % 60; redraw(); }));
          s.querySelectorAll('[data-ap]').forEach((b) => (b.onclick = () => { const pm = b.dataset.ap === 'PM'; d.h = (d.h % 12) + (pm ? 12 : 0); redraw(); }));
          s.querySelectorAll('[data-pre]').forEach((b) => (b.onclick = () => { d.days = { once: [], wk: [1, 2, 3, 4, 5], all: [0, 1, 2, 3, 4, 5, 6] }[b.dataset.pre]; redraw(); }));
          s.querySelectorAll('[data-day]').forEach((b) => (b.onclick = () => { const i = +b.dataset.day; d.days = d.days.includes(i) ? d.days.filter((x) => x !== i) : [...d.days, i]; redraw(); }));
          s.querySelectorAll('[data-sound]').forEach((b) => (b.onclick = () => { d.sound = b.dataset.sound; playing = d.sound; redraw(); setTimeout(() => { if (playing === d.sound) { playing = null; if (sheet.classList.contains('open')) redraw(); } }, 2500); }));
          s.querySelectorAll('[data-sn]').forEach((b) => (b.onclick = () => { d.snooze = Math.min(30, Math.max(1, d.snooze + +b.dataset.sn)); redraw(); }));
          const ch = s.querySelector('[data-chat]'); if (ch) ch.onclick = () => { closeSheet(); api.toast(`Opens “${src.chat}” in Full Brain`); };
          const del = s.querySelector('[data-del]'); if (del) del.onclick = () => { if (!arm) { arm = true; redraw(); setTimeout(() => { if (arm) { arm = false; if (sheet.classList.contains('open')) redraw(); } }, 3000); return; } st.alarms = st.alarms.filter((a) => a.id !== src.id); closeSheet(); api.rerender(); api.toast(`${src.label || 'Alarm'} deleted`); };
          s.querySelector('[data-save]').onclick = () => {
            const lbl = s.querySelector('[data-label]'); d.label = lbl.value.trim();
            if (src) Object.assign(src, d, { on: true }); else st.alarms.push({ ...d, id: st.nextId++ });
            closeSheet(); api.rerender(); const n = nextAt(d); api.toast(`Alarm set for ${tstr(d.h, d.m)} — rings in ${fmtIn(n - now())}`);
          };
        };
        wireAll(sh);
      };
      openSheet(draw(), wire);
    };

    api.addTimer = () => {
      const d = { min: 10, label: '' };
      const draw = () => `<div class="grab"></div><div class="shead"><span class="t">New timer</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
        <div class="sbody">
          <div class="tpick"><div class="tcol"><span class="v" style="width:auto;font-size:56px">${cd(d.min * 60)}</span></div></div>
          <div class="presets">${[1, 5, 10, 15, 30, 45, 60].map((m) => `<button data-p="${m}" class="${d.min === m ? 'on' : ''}">${m === 60 ? '1 h' : `${m} min`}</button>`).join('')}</div>
          <div class="field"><div class="row"><span class="lab grow">Or set minutes</span><div class="stepper"><button class="ibtn" data-st="-1"><svg class="ic" viewBox="0 0 24 24"><path d="M5 12h14"/></svg></button><span class="v">${d.min} min</span><button class="ibtn" data-st="1">${icon('plus')}</button></div></div></div>
          <div class="field"><span class="lab">Label</span><input class="input" data-label placeholder="Timer" value="${d.label}"></div>
          <div class="xs dim3">Rings like an alarm when it ends: full screen, through Do Not Disturb, for 10 minutes.</div>
        </div>
        <div class="sfoot"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" data-start>Start</button></div>`;
      const wire = (s) => {
        const redraw = () => { d.label = s.querySelector('[data-label]').value; s.innerHTML = draw(); wire(s); s.querySelector('.grab').onclick = closeSheet; s.querySelectorAll('[data-close]').forEach((b) => (b.onclick = closeSheet)); };
        s.querySelectorAll('[data-p]').forEach((b) => (b.onclick = () => { d.min = +b.dataset.p; redraw(); }));
        s.querySelectorAll('[data-st]').forEach((b) => (b.onclick = () => { d.min = Math.min(720, Math.max(1, d.min + +b.dataset.st)); redraw(); }));
        s.querySelector('[data-start]').onclick = () => {
          const label = s.querySelector('[data-label]').value.trim() || `${d.min} min timer`;
          st.timers.unshift({ id: st.nextId++, label, total: d.min * 60, ends: now() + d.min * 60e3, by: 'you' });
          closeSheet(); api.rerender(); api.toast(`${label} — started, ends at ${(() => { const e = new Date(now() + d.min * 60e3); return tstr(e.getHours(), e.getMinutes()); })()}`);
        };
      };
      openSheet(draw(), wire);
    };

    function tick() {
      const d = new Date(now());
      phone.querySelectorAll('[data-clock]').forEach((e) => (e.textContent = t12(d.getHours(), d.getMinutes()).t));
      phone.querySelectorAll('[data-next]').forEach((e) => (e.textContent = nextLine(st)));
      phone.querySelectorAll('[data-in]').forEach((e) => { const a = st.alarms.find((x) => x.id === +e.dataset.in); if (a) e.textContent = fmtIn(nextAt(a) - now()); });
      phone.querySelectorAll('[data-left]').forEach((e) => { const t = st.timers.find((x) => x.id === +e.dataset.left); if (t) e.textContent = cd(left(t)); });
      phone.querySelectorAll('[data-frac]').forEach((e) => { const t = st.timers.find((x) => x.id === +e.dataset.frac); if (!t) return; const f = Math.max(0, left(t) / t.total); if (e.tagName === 'circle') e.style.strokeDashoffset = String(e.dataset.len * (1 - f)); else e.style.width = `${f * 100}%`; });
      if (opts.onTick) opts.onTick(api, phone);
    }
    api.rerender();
    setInterval(tick, 1000);
    if (opts.open === 'alarm') setTimeout(() => api.editAlarm(null), 50);
    if (opts.open === 'edit') setTimeout(() => api.editAlarm(2), 50);
    if (opts.open === 'timer') setTimeout(() => api.addTimer(), 50);
    return api;
  }

  // Wires every [data-mock] phone on the page with the direction's render function.
  function boot(render, onTick) {
    document.querySelectorAll('[data-mock]').forEach((p) => mount(p, { render, onTick, open: p.dataset.open }));
  }
  window.AlarmMock = { boot, icon };
})();
