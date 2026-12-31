// Shared pieces for the Voice launcher-card mocks: voice data, the sheets every option opens
// (add a voice, describe one, sound) and small renderers. Built on ../voice-cloning/vc.js.
(function () {
  const { icon } = VC;
  const VOICES = [
    { id: 'grandpa', name: 'Grandpa storyteller', kind: 'designed', note: 'Warm, slow, a smile in it', av: 'av-amber', secs: 20 },
    { id: 'bass', name: 'Deep bass old man', kind: 'designed', note: 'Very low, unhurried', av: 'av-amber', secs: 20 },
    { id: 'gravel', name: 'Very old, gravelly', kind: 'designed', note: 'Rough, breathy, late eighties', av: 'av-amber', secs: 20 },
    { id: 'me', name: 'Me', kind: 'recorded', note: 'Recorded Dec 30', av: 'av-violet', secs: 9 },
    { id: 'sammy', name: 'Sammy', kind: 'recorded', note: 'Recorded Dec 30', av: 'av-violet', secs: 8 },
    { id: 'ryan', name: 'Ryan', kind: 'built-in', note: 'Bright, clear', av: 'av-steel' },
    { id: 'aiden', name: 'Aiden', kind: 'built-in', note: 'Easy, American', av: 'av-steel' },
    { id: 'eric', name: 'Eric', kind: 'built-in', note: 'Lively', av: 'av-steel' },
    { id: 'vivian', name: 'Vivian', kind: 'built-in', note: 'Bright, a little edge', av: 'av-steel' },
    { id: 'serena', name: 'Serena', kind: 'built-in', note: 'Soft, warm', av: 'av-steel' },
  ];
  const IDEAS = [
    'A retired sea captain in his seventies, deep and weathered, speaking slowly with a dry chuckle, as if telling a story by a fire.',
    'An old man with a low, gravelly voice, calm and patient, each word a little drawn out.',
    'A cheerful grandmother, mid-sixties, warm medium pitch, quick and kind, like reading to a grandchild.',
  ];
  const S = { cur: 'grandpa', on: true, speed: 1.25, pitch: -2, engine: 'Qwen3', chip: 'GPU' };
  const byId = (id) => VOICES.find((v) => v.id === id);
  const initials = (n) => n.split(/[ ,]+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('');
  const wave = (n, seed = 1, off) => `<div class="wave ${off ? 'off' : ''}">${Array.from({ length: n }, (_, i) => `<i style="height:${5 + Math.round(20 * Math.abs(Math.sin(i * 0.9 + seed)))}px"></i>`).join('')}</div>`;
  const kindChip = (k) => k === 'designed' ? `<span class="chip amber">${icon('spark')}Designed</span>` : k === 'recorded' ? `<span class="chip violet">${icon('mic')}Recorded</span>` : `<span class="chip">Built-in</span>`;

  function hero(api) {
    const v = byId(S.cur);
    return `<div class="card hero">
      <div class="who"><div class="avatar ${v.av}">${initials(v.name)}</div>
        <div class="grow"><div class="lab">Reading to you</div><div class="big ell">${v.name}</div><div class="sm dim ell">${v.note}</div></div>
        <button class="playbig" data-play aria-label="Hear it">${icon('play')}</button></div>
      ${wave(44, 2, !S.on)}
      <div class="row"><span class="grow">Read answers aloud</span><span class="swhit" data-toggle><span class="sw ${S.on ? 'on' : ''}"></span></span></div>
    </div>`;
  }

  function wireCommon(api, root) {
    root.querySelectorAll('[data-play]').forEach((b) => (b.onclick = (e) => { e.stopPropagation(); api.play(b, 3); api.toast(`“Here's what I found in your notes today.” · ${byId(b.dataset.play || S.cur).name}`); }));
    root.querySelectorAll('[data-toggle]').forEach((b) => (b.onclick = () => { S.on = !S.on; api.redraw(); }));
    root.querySelectorAll('[data-use]').forEach((b) => (b.onclick = () => { S.cur = b.dataset.use; api.redraw(); api.toast(`Now reading in ${byId(S.cur).name}.`); }));
    root.querySelectorAll('[data-add]').forEach((b) => (b.onclick = () => (b.dataset.add === 'describe' ? describeSheet(api) : b.dataset.add === 'menu' ? addMenu(api) : recordSheet(api, b.dataset.add))));
    root.querySelectorAll('[data-sound]').forEach((b) => (b.onclick = () => soundSheet(api)));
    root.querySelectorAll('[data-voice]').forEach((b) => (b.onclick = () => voiceSheet(api, byId(b.dataset.voice))));
  }

  function addMenu(api) {
    api.open(`<div class="grab" data-close></div><div class="shead"><span class="t">Add a voice</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
      <div class="sbody">
        <div class="card choice" data-pick="describe"><div class="avatar sm av-amber">${icon('spark')}</div><div class="grow"><div>Describe one</div><div class="sm dim">“An old man, deep and slow.” Or let it surprise you.</div></div>${icon('chev')}</div>
        <div class="card choice" data-pick="rec"><div class="avatar sm av-rose">${icon('mic')}</div><div class="grow"><div>Record someone</div><div class="sm dim">Read a short script out loud, about 20 seconds.</div></div>${icon('chev')}</div>
        <div class="card choice" data-pick="up"><div class="avatar sm av-violet">${icon('upload')}</div><div class="grow"><div>Upload a clip</div><div class="sm dim">An old video or voicemail. One speaker, no music.</div></div>${icon('chev')}</div>
      </div>`, (sh) => sh.querySelectorAll('[data-pick]').forEach((b) => (b.onclick = () => (b.dataset.pick === 'describe' ? describeSheet(api) : recordSheet(api, b.dataset.pick)))));
  }

  function describeSheet(api, text = '', made = 0) {
    api.open(`<div class="grab" data-close></div><div class="shead"><span class="t">Describe a voice</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
      <div class="sbody">
        <div class="field"><span class="lab">What should it sound like?</span><textarea class="input" data-desc placeholder="Who is talking? How old, how deep, how fast, what mood?">${text}</textarea>
          <div class="row"><button class="btn ghost grow" data-surprise>${icon('spark')}Surprise me</button><button class="btn ghost grow" data-expand ${text ? '' : 'disabled style="opacity:.4"'}>${icon('pencil')}Expand my idea</button></div></div>
        ${made ? `<div class="field"><span class="lab">Takes · each one is a different voice</span>
          ${Array.from({ length: made }, (_, i) => `<div class="card row" style="padding:8px 10px"><button class="pbtn" data-take="${i}">${icon('play')}</button>${wave(22, i + 3)}<span class="grow"></span><button class="linkbtn" data-keep="${i}">Keep</button></div>`).join('')}</div>` : ''}
      </div>
      <div class="sfoot"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" data-make ${text ? '' : 'disabled style="opacity:.4"'}>${made ? 'Make another take' : 'Make a take'}</button></div>`, (sh) => {
        const desc = sh.querySelector('[data-desc]');
        desc.oninput = () => { const on = !!desc.value.trim(); ['[data-make]', '[data-expand]'].forEach((q) => { const b = sh.querySelector(q); b.disabled = !on; b.style.opacity = on ? '' : '.4'; }); };
        sh.querySelector('[data-surprise]').onclick = () => describeSheet(api, IDEAS[Math.floor(Math.random() * IDEAS.length)], made);
        sh.querySelector('[data-expand]').onclick = () => describeSheet(api, `${desc.value.trim().replace(/\.$/, '')}, in his late seventies, with a low, warm, slightly rough voice, speaking slowly and kindly, as if reading a bedtime story.`, made);
        sh.querySelector('[data-make]').onclick = () => { if (desc.value.trim()) { api.toast('Making a take… about 10 seconds.'); describeSheet(api, desc.value, made + 1); } };
        sh.querySelectorAll('[data-take]').forEach((b) => (b.onclick = () => api.play(b, 3)));
        sh.querySelectorAll('[data-keep]').forEach((b) => (b.onclick = () => nameSheet(api, 'designed')));
      });
  }

  function recordSheet(api, mode, done) {
    api.open(`<div class="grab" data-close></div><div class="shead"><span class="t">${mode === 'up' ? 'Upload a clip' : 'Record a voice'}</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
      <div class="sbody">${mode === 'up' ? `<button class="btn ghost block" data-pick>${icon('upload')}${done ? 'grandpa-tape.m4a · 0:18' : 'Choose an audio file'}</button><span class="xs dim3">One speaker, no music. 15 to 30 seconds copies best.</span>` : `
        <div class="field"><span class="lab">Read this out loud</span><div class="script">${api.SCRIPT} I like long walks in the fall, when the air is cool and the leaves crunch under my feet.</div></div>
        <div class="big-clock" data-clock>${done ? '0:19' : '0:00'}</div><div class="level ${done ? '' : 'idle'}" data-level>${api.bars(28, !done)}</div>
        <button class="recbtn" data-rec aria-label="Record">${icon('mic')}</button><div class="sm dim" style="text-align:center" data-hint>${done ? 'Sounds good. Tap to redo it.' : 'Tap, then read at your normal pace'}</div>`}
      </div><div class="sfoot"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" data-next ${done ? '' : 'disabled style="opacity:.4"'}>Next</button></div>`, (sh) => {
        const rec = sh.querySelector('[data-rec]');
        if (rec) rec.onclick = () => { if (rec.classList.contains('on')) { api.stopRec(); return recordSheet(api, mode, true); } rec.classList.add('on'); rec.innerHTML = icon('stop'); sh.querySelector('[data-hint]').textContent = 'Tap to stop'; sh.querySelector('[data-level]').classList.remove('idle'); api.startRec(sh, (s) => (sh.querySelector('[data-clock]').textContent = api.fmt(s))); };
        const pick = sh.querySelector('[data-pick]'); if (pick) pick.onclick = () => recordSheet(api, 'up', true);
        if (done) sh.querySelector('[data-next]').onclick = () => nameSheet(api, 'recorded');
      });
  }

  function nameSheet(api, kind) {
    api.open(`<div class="grab" data-close></div><div class="shead"><span class="t">Name this voice</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
      <div class="sbody"><div class="card row" style="padding:10px"><button class="pbtn" data-p>${icon('play')}</button>${wave(26, 5)}</div>
        <div class="field"><span class="lab">Name</span><input class="input" data-name value="${kind === 'designed' ? 'Sea captain' : 'Dad'}"></div>
        <span class="xs dim3">${kind === 'recorded' ? 'The words it heard are fixed up for you. Open the voice later to check them.' : 'Saved as a voice you can pick any time.'}</span></div>
      <div class="sfoot"><button class="btn ghost" data-close>Cancel</button><button class="btn primary" data-save>Save and use it</button></div>`, (sh) => {
        sh.querySelector('[data-p]').onclick = (e) => api.play(e.currentTarget, 3);
        sh.querySelector('[data-save]').onclick = () => { const name = sh.querySelector('[data-name]').value || 'New voice'; const id = 'n' + Date.now(); VOICES.unshift({ id, name, kind, note: kind === 'designed' ? 'Designed just now' : 'Recorded just now', av: kind === 'designed' ? 'av-amber' : 'av-violet', secs: 20 }); S.cur = id; api.close(); api.redraw(); api.toast(`Saved. Now reading in ${name}.`); };
      });
  }

  const slider = (lab, val, pct, lo, hi) => `<div class="slider"><div class="row"><span class="grow">${lab}</span><span class="mono dim">${val}</span></div><div class="track"><i style="width:${pct}%"></i><b style="left:${pct}%"></b></div><div class="ends"><span>${lo}</span><span>${hi}</span></div></div>`;
  function soundSheet(api) {
    api.open(`<div class="grab" data-close></div><div class="shead"><span class="t">How it sounds</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
      <div class="sbody">${slider('Speed', S.speed.toFixed(2) + '×', 55, 'Slower', 'Faster')}${slider('Pitch', S.pitch + ' st', 33, 'Lower', 'Higher')}
        <div class="field"><span class="lab">Runs on</span><div class="seg"><button class="${S.chip === 'GPU' ? 'on' : ''}" data-chip="GPU">Graphics chip · fastest</button><button class="${S.chip === 'NPU' ? 'on' : ''}" data-chip="NPU">AI chip · quieter</button></div>
          <span class="xs dim3">The AI chip is off on this box right now. Ops → Host explains why.</span></div>
        <div class="field"><span class="lab">Engine</span><div class="seg"><button class="on">Qwen3 · all voices</button><button>Kokoro · fast, fewer</button></div></div>
      </div><div class="sfoot"><button class="btn ghost" data-close>Done</button><button class="btn primary" data-hear>${icon('play')}Hear it</button></div>`, (sh) => {
        sh.querySelector('[data-hear]').onclick = (e) => api.play(e.currentTarget, 3);
        sh.querySelectorAll('[data-chip]').forEach((b) => (b.onclick = () => { S.chip = b.dataset.chip; soundSheet(api); }));
      });
  }

  function voiceSheet(api, v, armed) {
    api.open(`<div class="grab" data-close></div><div class="shead"><span class="t">${v.name}</span><button class="ibtn" data-close aria-label="Close">${icon('x')}</button></div>
      <div class="sbody"><div class="row"><div class="avatar ${v.av}">${initials(v.name)}</div><div class="grow"><div class="sm dim">${v.note}</div><div style="margin-top:4px">${kindChip(v.kind)}</div></div><button class="playbig" data-play="${v.id}">${icon('play')}</button></div>
        ${v.kind === 'built-in' ? '' : `<div class="field"><span class="lab">Name</span><input class="input" value="${v.name}"></div>`}
        ${v.kind === 'recorded' ? `<button class="btn ghost" data-add="rec">${icon('mic')}Record more to sound closer</button>` : ''}</div>
      <div class="sfoot">${v.kind === 'built-in' ? '' : `<button class="btn ${armed ? 'armed' : 'danger'}" data-del>${icon('trash')}${armed ? 'Tap again' : 'Delete'}</button>`}<button class="btn primary" data-use="${v.id}">${S.cur === v.id ? 'In use' : 'Use this voice'}</button></div>`, (sh) => {
        wireCommon(api, sh);
        sh.querySelectorAll('[data-use]').forEach((b) => (b.onclick = () => { S.cur = v.id; api.close(); api.redraw(); api.toast(`Now reading in ${v.name}.`); }));
        const del = sh.querySelector('[data-del]'); if (del) del.onclick = () => { if (!armed) return voiceSheet(api, v, true); VOICES.splice(VOICES.indexOf(v), 1); if (S.cur === v.id) S.cur = 'grandpa'; api.close(); api.redraw(); };
      });
  }

  window.VS = { VOICES, S, byId, initials, wave, kindChip, hero, wireCommon, addMenu, describeSheet, soundSheet };
  window.openDemo = (api, what) => (what === 'describe' ? describeSheet(api, IDEAS[0], 2) : what === 'add' ? addMenu(api) : what === 'sound' ? soundSheet(api) : null);
})();
