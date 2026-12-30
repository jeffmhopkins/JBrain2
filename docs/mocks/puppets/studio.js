// Shared mock code for the puppet studio pages: the phone frame, icons, a live puppet loop that
// idles and lip-syncs to narr.wav while it plays, and a bottom sheet.
const Studio = (() => {
  const P = {
    back:'<path d="M15 5l-7 7 7 7"/>', plus:'<path d="M12 5v14M5 12h14"/>', more:'<circle cx="12" cy="5" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="12" cy="19" r="1.2"/>',
    play:'<path d="M8 5l11 7-11 7z"/>', pause:'<path d="M8 5v14M16 5v14"/>', spark:'<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>',
    lock:'<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>', edit:'<path d="M4 20h4L19 9l-4-4L4 16z"/>', test:'<path d="M9 18V6l10 6z"/><path d="M4 6v12"/>',
    copy:'<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 00-1-1H5a1 1 0 00-1 1v10a1 1 0 001 1h3"/>', trash:'<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
    text:'<path d="M5 6h14M12 6v13"/>', film:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4"/>', check:'<path d="M5 12l5 5L20 7"/>',
    x:'<path d="M6 6l12 12M18 6L6 18"/>', voice:'<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>', image:'<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
    wifi:'<path d="M2 9a15 15 0 0120 0M5 12.5a10 10 0 0114 0M8.5 16a5 5 0 017 0"/><circle cx="12" cy="19" r="1"/>', bat:'<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2"/>',
    send:'<path d="M4 12l16-8-6 16-2-7z"/>', puppet:'<rect x="5" y="4" width="14" height="11" rx="3"/><path d="M9 9h.01M15 9h.01M9.5 12q2.5 1.5 5 0M12 15v3M8 20h8"/>',
  };
  const icon = (n) => `<svg class="ic" viewBox="0 0 24 24">${P[n] || ''}</svg>`;
  const audio = new Audio('narr.wav');
  let playing = false; const listeners = [];
  audio.onended = () => { playing = false; listeners.forEach((f) => f()); };
  const toggle = () => { if (playing) { audio.pause(); playing = false; } else { audio.currentTime = 0; audio.play().catch(() => {}); playing = true; } listeners.forEach((f) => f()); };
  // A still render (screenshots) pins the clock with ?t=; otherwise the puppets idle and talk live.
  const pinned = new URLSearchParams(location.search).get('t');
  const now = () => pinned !== null ? +pinned : playing ? audio.currentTime : 30 + performance.now() / 1000;
  const live = [];
  function stage(el, getChar, o = {}) { live.push({ el, getChar, o }); paint(live[live.length-1]); }
  function paint(L) {
    const { el, getChar, o } = L, c = getChar(); if (!c) return;
    const t = o.talk === false ? 30 + performance.now() / 1000 : now();
    const w = o.w || 640, h = o.h || 540, bg = o.bg === false ? '' : `<defs><linearGradient id="g${o.id||'s'}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${c.bg[0]}"/><stop offset="1" stop-color="${c.bg[1]}"/></linearGradient></defs><rect width="${w}" height="${h}" fill="url(#g${o.id||'s'})"/>`;
    el.innerHTML = `<svg viewBox="0 0 ${w} ${h}">${o.under ? o.under(t) : ''}${bg}${o.scene ? o.scene(t) : ''}${puppetOf(c, t, o.cx || w/2, o.cy || h*0.54, o.sc || 0.7)}${o.over ? o.over(t) : ''}</svg>`;
    if (o.onFrame) o.onFrame(t, cueAt(t));
  }
  let last = 0;
  function loop(ts) { if (pinned === null && ts - last > 33) { last = ts; live.forEach(paint); } requestAnimationFrame(loop); }
  requestAnimationFrame(loop);
  function frame(phone, title, opts = {}) {
    phone.innerHTML = `<div class="sbar"><span>10:01</span><span class="r">${icon('wifi')}${icon('bat')}</span></div>
      <div class="topbar">${opts.back === false ? '<span style="width:8px"></span>' : `<button class="ibtn" aria-label="Back">${icon('back')}</button>`}<span class="ttl">${title}</span>${opts.right || ''}</div>
      <div class="body"></div>${opts.dock ? `<div class="dock">${opts.dock}</div>` : ''}
      <div class="scrim"></div><div class="sheet"><div class="grab"></div><div class="shead"><span class="t"></span><button class="ibtn" data-close>${icon('x')}</button></div><div class="sbody"></div><div class="sfoot"></div></div>`;
    const sheet = phone.querySelector('.sheet'), scrim = phone.querySelector('.scrim');
    const api = {
      body: phone.querySelector('.body'),
      open(t, body, foot) { sheet.querySelector('.t').textContent = t; sheet.querySelector('.sbody').innerHTML = body; const f = sheet.querySelector('.sfoot'); f.innerHTML = foot || ''; f.style.display = foot ? '' : 'none';
        scrim.style.display = 'block'; requestAnimationFrame(() => { scrim.classList.add('open'); sheet.classList.add('open'); }); return sheet; },
      close() { scrim.classList.remove('open'); sheet.classList.remove('open'); setTimeout(() => (scrim.style.display = 'none'), 180); },
    };
    scrim.onclick = api.close; sheet.querySelector('[data-close]').onclick = api.close;
    return api;
  }
  return { icon, stage, frame, toggle, onPlay: (f) => listeners.push(f), isPlaying: () => playing, now };
})();
