// Shared model and phone chrome for the three Voices mocks. Each direction supplies only the
// Voices tab (and its sheets) through VoiceMock.boot(dir); the GrowBot screen around it, the
// household's voices, the sheet, the toast and the two-tap delete behave the same in all three,
// so the owner compares the ways of teaching a voice, not the wiring. Nothing here touches the
// network or a real microphone: the level meter is a simulated voice.
(function () {
  const IC = {
    back: '<path d="M15 6l-6 6 6 6"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    stop: '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    face: '<circle cx="12" cy="12" r="9"/><circle cx="9" cy="10" r=".6" fill="currentColor"/><circle cx="15" cy="10" r=".6" fill="currentColor"/><path d="M8.5 14.5a4.5 4.5 0 0 0 7 0"/>',
    lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    ear: '<path d="M7 9a5 5 0 0 1 10 0c0 3-3 4-3 7a3 3 0 0 1-6 0"/><path d="M10 9.5a2 2 0 0 1 4 0"/>',
    wifi: '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1"/>',
    batt: '<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2"/><rect x="5" y="9" width="9" height="6" rx="1" fill="currentColor" stroke="none"/>',
    robot: '<rect x="5" y="8" width="14" height="10" rx="3"/><path d="M12 4v4M9 13h.01M15 13h.01"/>',
    phone: '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>',
  };
  const icon = (n, cls = '') => `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true">${IC[n]}</svg>`;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

  // The household's voices live on the box, one set per person, shared by every persona.
  // Faces are per persona (each persona's Memories tab), so a voice may point at one.
  function seed() {
    return {
      people: [
        { id: 'jeff', name: 'Jeff', samples: 14, last: 'Today, 8:12 AM', since: 'Dec 3', week: 37, face: 'jeff' },
        { id: 'quorra', name: 'Quorra', samples: 4, last: 'Yesterday, 6:40 PM', since: 'Dec 20', week: 9, face: null },
      ],
      faces: [
        { id: 'jeff', label: 'Jeff', persona: 'Dave' },
        { id: 'quorra', label: 'Quorra', persona: 'Dave' },
        { id: 'tamsin', label: 'Tamsin', persona: 'Sprout' },
      ],
      heard: [
        { id: 'h1', text: 'Dave, can you do the wiggle again?', when: 'Today, 4:12 PM', guess: 'a child', secs: 2.6, voice: 'v1', persona: 'Dave' },
        { id: 'h2', text: 'Where did my blue mug go', when: 'Today, 3:58 PM', guess: 'a child', secs: 1.9, voice: 'v1', persona: 'Dave' },
        { id: 'h3', text: 'Is it dinner yet? I am so hungry', when: 'Today, 3:31 PM', guess: 'a child', secs: 2.8, voice: 'v1', persona: 'Dave' },
        { id: 'h4', text: 'Hey Dave, it is time for bed now', when: 'Yesterday, 8:05 PM', guess: 'a woman', secs: 2.2, voice: 'v2', maybe: 'quorra', persona: 'Dave' },
        { id: 'h5', text: 'Turn the lights down a bit, would you', when: 'Yesterday, 7:50 PM', guess: 'a man', secs: 2.4, voice: 'v3', persona: 'Sprout' },
      ],
      personas: [
        { name: 'Dave', where: 'on Pixel 6a · wearing Fish', wearing: true },
        { name: 'Sprout', where: 'not open · last on this phone 2 days ago', wearing: false },
      ],
      tab: 'voices',
      nextId: 1,
    };
  }

  // Five pips for how well Dave knows a voice, by samples kept.
  const pipsOf = (n) => (n >= 12 ? 5 : n >= 8 ? 4 : n >= 5 ? 3 : n >= 3 ? 2 : n >= 1 ? 1 : 0);
  const wellWord = (n) => (n >= 8 ? 'knows well' : n >= 3 ? 'getting there' : n >= 1 ? 'just started — may mix up' : 'no samples yet');
  const pips = (n) => `<span class="vm-pips${n < 5 ? ' low' : ''}" aria-hidden="true">${[1, 2, 3, 4, 5].map((i) => `<i class="${i <= pipsOf(n) ? 'on' : ''}"></i>`).join('')}</span>`;
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

  function boot(dir) {
    document.querySelectorAll('.phone[data-mock]').forEach((el, i) => mount(el, dir, i));
  }

  function mount(phone, dir, idx) {
    const st = seed();
    if (dir.seed) dir.seed(st);
    const acts = {};
    let toastT = null;
    let armT = null;
    let timers = [];

    phone.innerHTML = `
      <div class="sbar"><span>4:20</span><span class="r">${icon('wifi')}${icon('batt')}</span></div>
      <header class="top-bar"><button class="back-btn" data-a="noop" aria-label="Back">${icon('back')}<span class="screen-title">GrowBot</span></button>
        <div class="top-bar-right"><span class="vit" aria-hidden="true">${[30, 42, 18, 60, 25, 8, 12, 70, 44, 20, 16, 34].map((h) => `<i style="height:${h}%"></i>`).join('')}</span><span class="vit-n">38 t/s</span></div></header>
      <div data-tabs></div>
      <main class="screen-body gb-screen" data-body></main>
      <div data-foot></div>
      <div data-layer></div>
      <div class="gb-toast" data-toast hidden></div>`;
    const $ = (s) => phone.querySelector(s);

    const ctx = {
      st, icon, esc, pips, wellWord, plural, phone, acts,
      person: (id) => st.people.find((p) => p.id === id),
      faceOf: (id) => st.faces.find((f) => f.id === id),
      newId: () => `p${st.nextId++}`,
      render,
      later(fn, ms) { const t = setTimeout(fn, ms); timers.push(t); return t; },
      every(fn, ms) { const t = setInterval(fn, ms); timers.push(t); return t; },
      clearTimers() { timers.forEach((t) => { clearTimeout(t); clearInterval(t); }); timers = []; },
      openSheet(title, html, after) {
        ctx.clearTimers();
        $('[data-layer]').innerHTML = `<div class="sheet-scrim" data-scrim><div class="sheet" role="dialog" aria-label="${esc(title)}">
          <button class="sheet-grab" data-a="close" aria-label="Close"><span class="sheet-handle"></span></button>
          <h2 class="sheet-title">${esc(title)}</h2><div data-sheet>${html}</div></div></div>`;
        if (after) after($('[data-sheet]'));
      },
      sheetBody: () => $('[data-sheet]'),
      setSheet(html) { const b = $('[data-sheet]'); if (b) b.innerHTML = html; },
      closeSheet() { ctx.clearTimers(); $('[data-layer]').innerHTML = ''; },
      toast(msg, undo) {
        const t = $('[data-toast]');
        t.hidden = false;
        t.classList.toggle('low', !$('[data-foot]').innerHTML);
        t.innerHTML = undo ? `<span class="gb-tt">${msg}</span><button class="gb-ta" data-a="undo">Undo</button>` : msg;
        acts.undo = () => { undo(); t.hidden = true; };
        clearTimeout(toastT);
        toastT = setTimeout(() => { t.hidden = true; }, 5000);
      },
      // Two taps within 3 s, disarming on its own (the app's armed pattern).
      arm(btn, label, fn) {
        if (btn.classList.contains('armed')) { clearTimeout(armT); fn(); return; }
        phone.querySelectorAll('.armed').forEach((b) => { b.classList.remove('armed'); b.textContent = b.dataset.l; });
        btn.dataset.l = btn.textContent;
        btn.classList.add('armed');
        btn.textContent = label;
        armT = setTimeout(() => { btn.classList.remove('armed'); btn.textContent = btn.dataset.l; }, 3000);
      },
      // A simulated voice on the meter: bursts of syllables with pauses. Returns a stop function;
      // onLevel(v) gets 0..1 every frame so a direction can count seconds of speech.
      meter(el, onLevel) {
        const bars = 28;
        el.innerHTML = Array.from({ length: bars }, () => '<i></i>').join('');
        const is = [...el.children];
        let t = 0;
        const id = setInterval(() => {
          t += 1;
          const env = Math.max(0, Math.sin(t / 5.5) * 0.7 + Math.sin(t / 2.1) * 0.3);
          const v = t % 37 > 31 ? 0.04 : env;
          is.forEach((b, k) => {
            const w = Math.max(0.06, v * (0.45 + 0.55 * Math.abs(Math.sin(k * 1.7 + t * 0.9))));
            b.style.height = `${Math.round(4 + w * 30)}px`;
          });
          el.classList.toggle('live', v > 0.15);
          el.classList.toggle('quiet', v <= 0.15);
          if (onLevel) onLevel(v);
        }, 80);
        timers.push(id);
        return () => { clearInterval(id); is.forEach((b) => { b.style.height = '4px'; }); el.classList.remove('live', 'quiet'); };
      },
      // Rename and the face link are the same in all three directions.
      renameSheet(p, back) {
        ctx.openSheet(`Rename ${p.name}`, `
          <label class="gb-field">Their name<input class="input" data-rn value="${esc(p.name)}" maxlength="40"></label>
          <p class="gb-hint dim">Every persona greets them by this name. A face with the old name keeps it — rename that on the persona's Memories tab.</p>
          <div class="gb-acts two"><button class="gb-btn" data-a="rn-cancel">Cancel</button><button class="gb-btn primary" data-a="rn-save">Save</button></div>`);
        acts['rn-cancel'] = () => back();
        acts['rn-save'] = () => {
          const v = ctx.sheetBody().querySelector('[data-rn]').value.trim();
          if (!v) { ctx.sheetBody().querySelector('.gb-hint').outerHTML = '<p class="gb-err gb-msg bad">A voice needs a name — nothing was saved.</p>'; return; }
          const old = p.name;
          p.name = v;
          render();
          back();
          ctx.toast(`Renamed ${esc(old)} to ${esc(v)}.`);
        };
      },
      // The face link: chips, since it is optional and should not crowd the sheet.
      faceChoices(sel) {
        const chip = (id, label, sub) => `<button class="vm-pick${(sel || '') === id ? ' on' : ''}" data-a="face" data-v="${id}">${label}${sub ? ` <span class="gb-t2">${sub}</span>` : ''}</button>`;
        return `<p class="vm-lab">Same person as a face a persona remembers? <span class="gb-t2">optional</span></p>
          <div class="vm-pickrow" data-faces>${chip('', 'No face')}${st.faces.map((f) => chip(f.id, esc(f.label), `${esc(f.persona)}`)).join('')}</div>`;
      },
      readFace() { const r = ctx.sheetBody().querySelector('[data-faces] .on'); return r && r.dataset.v ? r.dataset.v : null; },
      faceLine(p) { const f = p.face && ctx.faceOf(p.face); return f ? `<span class="vm-face">${icon('face')}face in ${esc(f.persona)}'s memories</span>` : ''; },
      keepNote: () => `<p class="vm-keep">${icon('lock')}<span>No recording is kept — only the voiceprint, a row of numbers made from it. Voiceprints name people, so they stay on the box and every persona shares them.</span></p>`,
    };

    function tabs() {
      const t = st.tab;
      const one = (id, label, n) => `<button class="seg${t === id ? ' seg-on' : ''}" data-a="tab" data-v="${id}" role="tab" aria-selected="${t === id}">${label}${n != null ? `<span class="seg-n">${n}</span>` : ''}</button>`;
      return `<div class="seg-row gb-tabs inner" role="tablist" aria-label="GrowBot">${one('personas', 'Personas', st.personas.length)}${one('body', 'Body')}${one('phones', 'Phones')}${one('voices', 'Voices', st.people.length)}</div>`;
    }

    function otherTab() {
      if (st.tab === 'personas') {
        return `<div class="gb-list">${st.personas.map((p) => `<div class="gb-prow"><button class="gb-prow-main" data-a="noop"><span class="gb-av${p.wearing ? ' wearing' : ''}">${p.name[0]}</span><span class="gb-tx"><span class="gb-t1">${p.name}</span><span class="gb-state"><span class="gb-dot ${p.wearing ? 'violet' : ''}"></span>${p.where}</span></span></button><button class="gb-btn primary" data-a="noop">Open</button></div>`).join('')}</div>
          <p class="gb-hint dim">Tap a persona for its soul, memories and checkpoints. Open asks where it goes.</p>`;
      }
      return `<p class="gb-msg info">The ${st.tab === 'body' ? 'Body' : 'Phones'} tab is unchanged — not part of this mock. Voices is the new tab.</p>`;
    }

    function render() {
      $('[data-tabs]').innerHTML = tabs();
      const body = $('[data-body]');
      const top = body.scrollTop;
      if (st.tab === 'voices') {
        body.innerHTML = dir.body(ctx);
        $('[data-foot]').innerHTML = dir.foot ? dir.foot(ctx) : '';
      } else {
        body.innerHTML = otherTab();
        $('[data-foot]').innerHTML = st.tab === 'personas' ? '<div class="gb-foot"><button class="gb-btn primary" data-a="noop">New persona</button><button class="gb-btn" data-a="noop">Import</button></div>' : '';
      }
      body.scrollTop = top;
    }

    acts.tab = (el) => { st.tab = el.dataset.v; render(); };
    acts.close = () => ctx.closeSheet();
    acts.face = (el) => { el.parentNode.querySelectorAll('.vm-pick').forEach((b) => b.classList.toggle('on', b === el)); };
    acts.noop = () => ctx.toast('Not part of this mock.');

    phone.addEventListener('click', (e) => {
      if (e.target.matches('[data-scrim]')) { ctx.closeSheet(); return; }
      const el = e.target.closest('[data-a]');
      if (!el || !phone.contains(el) || el.disabled) return;
      const fn = acts[el.dataset.a];
      if (fn) { e.preventDefault(); fn(el, e); }
    });
    phone.addEventListener('change', (e) => {
      if (e.target.matches('[data-face]')) {
        e.target.closest('fieldset').querySelectorAll('.gb-choice').forEach((l) => l.classList.toggle('sel', l.contains(e.target)));
      }
      const el = e.target.closest('[data-c]');
      if (el && acts[el.dataset.c]) acts[el.dataset.c](el, e);
    });
    phone.addEventListener('input', (e) => {
      const el = e.target.closest('[data-i]');
      if (el && acts[el.dataset.i]) acts[el.dataset.i](el, e);
    });

    dir.init(ctx);
    render();
    if (phone.dataset.open && dir.open) dir.open(ctx, phone.dataset.open);
  }

  window.VoiceMock = { boot };
})();
