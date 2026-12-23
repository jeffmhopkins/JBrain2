// Shared state machine for the three ring-screen mocks: ringing -> stopped | snoozed | missed |
// chat. Each direction supplies only controls(api) (the Stop/Snooze area) and a layout class,
// so the three differ in how you stop an alarm, not in what happens after.
(function () {
  const I = {
    clock: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2M5 4L2 7M19 4l3 3"/>',
    timer: '<circle cx="12" cy="13" r="8"/><path d="M12 13V9M10 2h4"/>',
    snooze: '<path d="M4 4h6l-6 7h6M14 10h6l-6 8h6"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    chat: '<path d="M4 5h16v11H9l-5 4z"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    finger: '<path d="M12 11v4M8 9a4 4 0 0 1 8 0v6a4 4 0 0 1-1 2.5M6 12v-3a6 6 0 0 1 12 0v4M10 13v3a2 2 0 0 0 1 1.7"/>',
    arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    wifi: '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1"/>',
    batt: '<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2"/><rect x="5" y="9" width="9" height="6" rx="1" fill="currentColor" stroke="none"/>',
    bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
  };
  const icon = (n, c = '') => `<svg class="ic ${c}" viewBox="0 0 24 24">${I[n]}</svg>`;
  const pad = (n) => String(n).padStart(2, '0');
  const RING = 600; // seconds before it goes quiet as missed (owner, 2026-12-22)

  function mount(phone, dir) {
    const kind = phone.dataset.kind || 'alarm';
    const chat = phone.dataset.chat || '';
    const label = phone.dataset.label || (kind === 'timer' ? 'Pasta' : 'Wake up');
    const BASE = new Date(2026, 11, 23, 6, 30, 0).getTime();
    let t0 = Date.now(), skew = 0, state = phone.dataset.state || 'ringing', snoozeUntil = 0, snoozes = 0;
    if (state === 'missed') skew = RING * 1000;
    const clockNow = () => BASE + (Date.now() - t0) + skew;
    const elapsed = () => Math.floor((Date.now() - t0 + skew) / 1000);
    const hm = (ts) => { const d = new Date(ts); return { t: `${((d.getHours() + 11) % 12) + 1}:${pad(d.getMinutes())}`, ap: d.getHours() < 12 ? 'AM' : 'PM' }; };
    const mmss = (s) => `${Math.floor(s / 60)}:${pad(s % 60)}`;
    const dateStr = (ts) => new Date(ts).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' });

    const api = { icon, kind, chat, label, stop: () => go('stopped'), snooze: () => go('snoozed'), openChat: () => go('chat'), phone };

    function sbar() { const n = hm(clockNow()); return `<div class="sbar"><span class="mono" data-rclock>${n.t}</span><span class="r">${icon('wifi')}${icon('batt')}</span></div>`; }

    function ringingView() {
      const n = hm(clockNow());
      const head = kind === 'timer'
        ? `<div class="r-kind">${icon('timer')}Timer · 10 min</div><div class="r-time"><span class="mono" data-over>+0:00</span></div><div class="r-sub">Time's up</div>`
        : `<div class="r-kind">${icon('clock')}Alarm${snoozes ? ` · snoozed ${snoozes}×` : ''}</div><div class="r-time"><span data-rbig>${n.t}</span><small>${n.ap}</small></div><div class="r-sub">${dateStr(clockNow())}</div>`;
      return `<div class="ring ${dir.cls}">${sbar()}
        <div class="r-top">${head}<div class="r-label">${label}</div>
          ${chat ? `<button class="r-chat" data-chat>${icon('chat')}Set by jerv · Open chat</button>` : ''}</div>
        <div class="r-ctl">${dir.controls(api)}</div>
        <div class="r-meter"><div class="r-bar"><i data-ringbar></i></div><span data-ringtxt></span></div>
      </div>`;
    }

    function lockView() {
      const n = hm(clockNow());
      let card = '';
      if (state === 'stopped') card = `<div class="n-card"><div class="n-h">${icon('clock')}<span>JBrain · Alarms</span><span class="grow"></span><span>now</span></div><b>${label} stopped</b><div class="n-m">${kind === 'timer' ? 'Timer done.' : 'Next: Thursday 6:30 AM.'} Your box was told${chat ? `, and “${chat}” shows it` : ''}.</div></div>`;
      if (state === 'snoozed') card = `<div class="n-card"><div class="n-h">${icon('snooze')}<span>JBrain · Alarms</span><span class="grow"></span><span>now</span></div><b>${label} · snoozed</b><div class="n-m">Rings again at ${hm(snoozeUntil).t} ${hm(snoozeUntil).ap} · <span class="mono" data-snz></span></div><div class="n-a"><button data-dismiss>Stop it</button></div></div>`;
      if (state === 'missed') card = `<div class="n-card"><div class="n-h">${icon('bell')}<span>JBrain · Alarms</span><span class="grow"></span><span>6:30</span></div><b>Missed alarm · ${label}</b><div class="n-m">Rang from 6:30 to 6:40 AM and nobody stopped it. Tap to open Alarms.</div></div>`;
      if (state === 'chat') card = `<div class="n-card unlock"><div class="n-h">${icon('lock')}<span>Unlock to continue</span></div><b>Opening “${chat}”</b><div class="n-m">${label} stopped. The chat opens in JBrain once you unlock.</div><div class="fp">${icon('finger')}</div></div>`;
      return `<div class="lock">${sbar()}<div class="l-clock">${n.t}</div><div class="l-date">${dateStr(clockNow())}</div><div class="l-cards">${card}</div><div class="l-foot">${icon('lock')}</div></div>`;
    }

    function go(s) {
      if (s === 'snoozed') { snoozes++; snoozeUntil = clockNow() + 10 * 60e3; }
      if (s === 'ringing') { t0 = Date.now(); skew = 0; }
      state = s; draw();
    }
    function draw() {
      phone.innerHTML = state === 'ringing' ? ringingView() : lockView();
      const c = phone.querySelector('[data-chat]'); if (c) c.onclick = api.openChat;
      const d = phone.querySelector('[data-dismiss]'); if (d) d.onclick = () => go('stopped');
      if (state === 'ringing' && dir.wire) dir.wire(api);
      tick();
    }
    function tick() {
      const e = elapsed();
      if (state === 'ringing' && e >= RING) { state = 'missed'; draw(); return; }
      if (state === 'snoozed' && clockNow() >= snoozeUntil) { go('ringing'); return; }
      const n = hm(clockNow());
      phone.querySelectorAll('[data-rclock],[data-rbig]').forEach((x) => (x.textContent = n.t));
      const o = phone.querySelector('[data-over]'); if (o) o.textContent = `+${mmss(e)}`;
      const b = phone.querySelector('[data-ringbar]'); if (b) b.style.width = `${(e / RING) * 100}%`;
      const rt = phone.querySelector('[data-ringtxt]'); if (rt) rt.textContent = `Ringing ${mmss(e)} · goes quiet at 10:00`;
      const sz = phone.querySelector('[data-snz]'); if (sz) sz.textContent = mmss(Math.max(0, Math.ceil((snoozeUntil - clockNow()) / 1000)));
    }
    draw();
    setInterval(tick, 1000);
    return {
      skip: () => { if (state === 'snoozed') { snoozeUntil = clockNow(); tick(); return; } skew += RING * 1000 - (Date.now() - t0 + skew); tick(); },
      again: () => { snoozes = 0; go('ringing'); },
    };
  }

  function boot(dir) {
    document.querySelectorAll('[data-ring]').forEach((p) => {
      const ctl = mount(p, dir);
      const demo = p.parentElement.querySelector('.demo');
      if (demo) {
        demo.innerHTML = '<button data-skip>Skip ahead (10 min, or the snooze)</button><button data-again>Ring again</button>';
        demo.querySelector('[data-skip]').onclick = ctl.skip;
        demo.querySelector('[data-again]').onclick = ctl.again;
      }
    });
  }
  window.RingMock = { boot, icon };
})();
