// Shared builders for the power-button assistant mocks. Each page lists its frames as HTML.
const P = {
  icons: {
    mic: '<path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    up: '<path d="M12 19V5M5 12l7-7 7 7"/>',
    img: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
    expand: '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
    bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10 21a2 2 0 0 0 4 0"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    back: '<path d="M15 18l-6-6 6-6"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    pen: '<path d="M4 20l4-1 11-11-3-3L5 16z"/>',
    crop: '<path d="M6 2v14a2 2 0 0 0 2 2h14M18 22V8a2 2 0 0 0-2-2H2"/>',
    circle: '<circle cx="12" cy="12" r="8" stroke-dasharray="3 3"/>',
    undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    note: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    star: '<path d="M12 3l2.6 5.6 6 .7-4.4 4.1 1.2 6L12 16.5 6.6 19.4l1.2-6L3.4 9.3l6-.7z"/>',
    reply: '<path d="M10 9V5l-7 7 7 7v-4c5 0 8 1.5 11 5-1-5-4-10-11-11z"/>',
    trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  },
  icon(n) { return `<svg class="ic" viewBox="0 0 24 24">${P.icons[n]}</svg>`; },
  sbar(light) { return `<div class="sbar" style="color:${light ? '#1f1f23' : 'var(--text)'}"><span>1:42</span><span>5G ▮▮▮ 82%</span></div>`; },
  mail() {
    return `<div class="mail">
      <div class="mh">${P.icon('back')}<span class="grow"></span>${P.icon('trash')}${P.icon('star')}${P.icon('menu')}</div>
      <div class="subj">Winter concert this Thursday</div>
      <div class="from"><div class="av">L</div><div class="grow"><div style="font-weight:600">Lincoln Elementary Music</div><div style="font-size:13px;color:#777">to parents · 9:14 AM</div></div>${P.icon('reply')}</div>
      <div class="txt"><p>Hi families! Our 3rd grade winter concert is almost here.</p></div>
      <div class="poster"><div class="t">WINTER CONCERT</div><div class="d">Thu, Jan 8 · 6:30 PM</div><div class="p">School gym · doors open 6:00</div></div>
      <div class="txt"><p>Students should arrive by <b>6:00 PM</b> in the music room, wearing a <b>white top and black pants or skirt</b>. No hats please.</p>
      <p>Siblings are welcome. The PTA will sell cocoa and cookies after the show, cash only.</p>
      <p>Thank you for sharing your kids with us!<br>Ms. Alvarez</p></div>
      <div class="bar">${P.icon('reply')}${P.icon('star')}${P.icon('trash')}</div>
    </div>`;
  },
  // A thumbnail of the mail screen, w px wide; crop scales into the poster only.
  shot(w, opts = {}) {
    if (opts.crop) {
      const s = w / 372, h = 136 * s;
      return `<div class="shot" style="width:${w}px;height:${h}px">${P.mail().replace('<div class="mail">', `<div class="mail" style="transform:scale(${s}) translate(-20px,-${P.posterY}px)">`)}</div>`;
    }
    const s = w / 412, h = 915 * s;
    const ring = opts.ring ? `<div class="ring" style="left:${12 * s}px;top:${236 * s}px;width:${388 * s}px;height:${138 * s}px;border-width:${Math.max(2, 3 * s)}px"></div>` : '';
    return `<div class="shot" style="width:${w}px;height:${h}px">${P.mail().replace('<div class="mail">', `<div class="mail" style="transform:scale(${s})">`)}${ring}</div>`;
  },
  posterY: 236,
  meter() { return `<span class="meter">${[5, 9, 13, 8, 11, 6, 4].map((h) => `<i style="height:${h}px"></i>`).join('')}</span>`; },
  boot(frames) {
    document.querySelector('.frames').innerHTML = frames.map((f) =>
      `<div><p class="cap">${f.cap}</p><div class="phone" data-theme="${f.theme || 'dark'}">${f.html}</div></div>`).join('');
  },
};
