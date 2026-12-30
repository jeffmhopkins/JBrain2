// Shared mock engine for the voice-cloning mocks: phone frame, sheet, toast, a fake recorder
// (timer + level bars) and the voice state. Nothing records or plays for real.
(function () {
  const IC = {
    back: '<path d="M15 18l-6-6 6-6"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>', plus: '<path d="M12 5v14M5 12h14"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0014 0M12 18v3"/>',
    play: '<path d="M7 5l12 7-12 7z"/>', stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    upload: '<path d="M12 16V4M7 9l5-5 5 5M5 20h14"/>', trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
    dots: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    check: '<path d="M5 12l5 5 9-10"/>', chev: '<path d="M9 6l6 6-6 6"/>', wave: '<path d="M3 12h2M7 8v8M11 5v14M15 8v8M19 11v2"/>',
    wifi: '<path d="M2 9a15 15 0 0120 0M5 13a10 10 0 0114 0M8.5 16.5a5 5 0 017 0"/><circle cx="12" cy="20" r=".6"/>',
    batt: '<rect x="2" y="7" width="18" height="10" rx="2"/><path d="M22 11v2"/>', chip: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    spark: '<path d="M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z"/>', pencil: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  };
  const icon = (n, cls = '') => `<svg class="ic ${cls}" viewBox="0 0 24 24">${IC[n]}</svg>`;
  const SCRIPT = 'The morning was quiet, so I made coffee and read for a while. Then the phone rang, and the whole day changed.';
  const st = {
    voices: [
      { id: 'c1', name: 'Dad', secs: 14, made: 'Dec 30', text: SCRIPT },
      { id: 'c2', name: 'Grandpa (old tape)', secs: 9, made: 'Dec 30', text: 'Well now, let me tell you about the summer of sixty-eight.' },
    ],
    current: 'qwen3-clone-c1', engine: 'qwen3', chip: 'GPU',
  };
  const BUILTIN = ['Ryan', 'Aiden', 'Vivian', 'Serena', 'Uncle Fu', 'Dylan', 'Eric', 'Ono Anna', 'Sohee'];
  const fmt = (s) => `0:${String(Math.round(s)).padStart(2, '0')}`;
  const bars = (n, live) => Array.from({ length: n }, (_, i) => `<i style="height:${live ? 4 : 6 + Math.round(18 * Math.abs(Math.sin(i * 1.7)))}px"></i>`).join('');

  function boot(title, render) {
    document.querySelectorAll('[data-mock]').forEach((phone) => {
      phone.innerHTML = `<div class="sbar"><span class="mono">9:41</span><span class="r">${icon('wifi')}${icon('batt')}</span></div>
        <div class="topbar"><button class="ibtn" data-back aria-label="Back">${icon('back')}</button><span class="ttl" data-ttl>${title}</span></div>
        <div class="body" data-body></div><div class="scrim"></div><div class="sheet"></div><div class="toast"></div>`;
      const body = phone.querySelector('[data-body]'), sheet = phone.querySelector('.sheet'), scrim = phone.querySelector('.scrim');
      let timer = null;
      const api = {
        st, icon, SCRIPT, BUILTIN, fmt, bars, phone,
        toast(msg) { const t = phone.querySelector('.toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2200); },
        open(html, wire) { sheet.innerHTML = html; scrim.style.display = 'block'; requestAnimationFrame(() => { scrim.classList.add('open'); sheet.classList.add('open'); }); sheet.querySelectorAll('[data-close]').forEach((b) => (b.onclick = api.close)); wire && wire(sheet); },
        close() { api.stopRec(); sheet.classList.remove('open'); scrim.classList.remove('open'); setTimeout(() => (scrim.style.display = 'none'), 180); },
        redraw() { render(api, body); },
        title(t) { phone.querySelector('[data-ttl]').textContent = t; },
        // A fake recording: a live clock and a level meter that moves, until stopRec.
        startRec(root, onTick) {
          let s = 0; const lv = root.querySelector('[data-level]');
          timer = setInterval(() => {
            s += 0.25; onTick && onTick(s);
            if (lv) lv.querySelectorAll('i').forEach((b) => (b.style.height = `${4 + Math.round(Math.random() * 22)}px`));
          }, 250);
        },
        stopRec() { clearInterval(timer); timer = null; },
        play(btn, secs) {
          if (btn.dataset.on) return; btn.dataset.on = '1'; const was = btn.innerHTML; btn.innerHTML = icon('stop');
          btn.classList.add('playing'); setTimeout(() => { btn.innerHTML = was; btn.classList.remove('playing'); delete btn.dataset.on; }, Math.min(secs, 4) * 1000);
        },
      };
      scrim.onclick = api.close;
      phone._api = api;
      render(api, body);
      if (phone.dataset.open && window.openDemo) window.openDemo(api, phone.dataset.open);
    });
  }
  window.VC = { boot, icon };
})();
