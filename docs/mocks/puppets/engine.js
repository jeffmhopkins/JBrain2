// Puppet engine for the studio mocks: the same drawing code as the demo videos.
let DATA = window.PUPPET_DATA;
const SHAPES = {
  X:{line:true, smile:7}, A:{line:true, smile:1, pressed:true},
  B:{w:34, top:6, bot:11, teethTop:1, teethBot:1},
  C:{w:38, top:12, bot:27, teethTop:1, tongue:1},
  D:{w:42, top:17, bot:46, teethTop:1, tongue:1},
  E:{w:28, top:14, bot:27, tongue:1},
  F:{w:15, top:12, bot:14},
  G:{w:34, top:7, bot:11, teethTop:1, lipBite:1},
  H:{w:36, top:12, bot:27, teethTop:1, tongueUp:1},
};
let uid = 0;
function mouthSVG(shape, st){
  const s = SHAPES[shape] || SHAPES.X, sw = st.stroke ?? 5;
  if (s.line){
    const w = s.pressed ? 26 : 32, c = s.smile;
    const lip = st.lip ? `<path d="M${-w},0 Q0,${c+7} ${w},0" stroke="${st.lip}" stroke-width="${s.pressed?11:7}" fill="none" stroke-linecap="round"/>` : '';
    return lip + `<path d="M${-w},0 Q0,${c} ${w},0" stroke="${st.line}" stroke-width="${sw}" fill="none" stroke-linecap="round"/>`;
  }
  const w = s.w, d = `M${-w},0 C${-w*0.7},${-s.top*1.5} ${w*0.7},${-s.top*1.5} ${w},0 C${w*0.75},${s.bot*1.4} ${-w*0.75},${s.bot*1.4} ${-w},0 Z`;
  const id = 'm' + (uid++);
  let inner = `<rect x="-70" y="-70" width="140" height="160" fill="${st.inside}"/>`;
  if (s.tongue) inner += `<ellipse cx="0" cy="${s.bot*0.95}" rx="${w*0.62}" ry="${s.bot*0.45}" fill="${st.tongue}"/>`;
  if (s.tongueUp) inner += `<ellipse cx="0" cy="${-s.top*0.1}" rx="${w*0.4}" ry="${s.bot*0.42}" fill="${st.tongue}"/>`;
  if (s.teethTop && st.teeth) inner += `<rect x="${-w*0.75}" y="${-s.top-30}" width="${w*1.5}" height="${s.top*0.5+30}" rx="4" fill="${st.teeth}"/>`;
  if (s.teethBot && st.teeth) inner += `<rect x="${-w*0.7}" y="${s.bot*0.7}" width="${w*1.4}" height="60" rx="4" fill="${st.teeth}"/>`;
  if (s.lipBite) inner += `<rect x="-70" y="${s.bot*0.35}" width="140" height="60" fill="${st.lip || st.skin || st.inside}"/>`;
  const ring = st.lip ? `<path d="${d}" fill="none" stroke="${st.lip}" stroke-width="${sw+8}" stroke-linejoin="round"/>` : '';
  return `<defs><clipPath id="${id}"><path d="${d}"/></clipPath></defs>${ring}<g clip-path="url(#${id})">${inner}</g>
    <path d="${d}" fill="none" stroke="${st.line}" stroke-width="${sw}" stroke-linejoin="round"/>`;
}
function rng(seed){ let x = seed; return () => (x = (x*1103515245 + 12345) % 2147483648) / 2147483648; }
function blinkTimes(seed, dur){ const r = rng(seed); let t = 0.6 + r(), o = []; while (t < dur + 5){ o.push(t); t += 2.4 + r()*2.6; } return o; }
function eyeOpen(t, bl){ for (const b of bl){ const d = t-b; if (d >= 0 && d < 0.17) return Math.abs(d-0.085)/0.085; } return 1; }
function lookAt(t, seed){ const r = rng(seed); let tt = 0, x = 0, y = 0; while (tt < t){ x = (r()-0.5)*2; y = (r()-0.5)*0.8; tt += 1.2 + r()*2.0; } return [x, y]; }
function cueAt(t){ for (const c of DATA.cues) if (t >= c.start && t < c.end) return c.value; return 'X'; }
function envAt(t){ const i = Math.round(t*DATA.fps); let s = 0, n = 0; for (let k = i-5; k <= i; k++) if (k >= 0 && k < DATA.env.length){ s += DATA.env[k]; n++; } return n ? s/n : 0; }

// Shared eye: white, iris, pupil, two highlights, lid that closes from the top.
function eye(x, y, rx, ry, open, look, o){
  const id = 'e' + (uid++), lx = look[0]*rx*0.3, ly = look[1]*ry*0.25;
  const lidY = -ry + 2*ry*(1-open);
  return `<defs><clipPath id="${id}"><ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}"/></clipPath></defs>
   <ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" fill="${o.white||'#fff'}"/>
   <g clip-path="url(#${id})">
     <ellipse cx="${x+lx}" cy="${y+ly+ry*0.08}" rx="${rx*o.iris}" ry="${ry*o.iris*1.05}" fill="${o.irisCol}"/>
     ${o.irisCol2?`<ellipse cx="${x+lx}" cy="${y+ly+ry*0.3}" rx="${rx*o.iris*0.8}" ry="${ry*o.iris*0.55}" fill="${o.irisCol2}" opacity="0.8"/>`:''}
     <ellipse cx="${x+lx}" cy="${y+ly+ry*0.08}" rx="${rx*o.iris*0.5}" ry="${ry*o.iris*0.55}" fill="${o.pupil||'#141018'}"/>
     <ellipse cx="${x+lx-rx*o.iris*0.35}" cy="${y+ly-ry*o.iris*0.35}" rx="${rx*0.17}" ry="${ry*0.16}" fill="#fff"/>
     <circle cx="${x+lx+rx*o.iris*0.35}" cy="${y+ly+ry*o.iris*0.35}" r="${rx*0.07}" fill="#fff" opacity="0.85"/>
     <rect x="${x-rx-5}" y="${y-ry*3+lidY+ry*1}" width="${rx*2+10}" height="${ry*2}" fill="${o.lid}"/>
     ${open<0.98?`<path d="M${x-rx},${y+lidY} L${x+rx},${y+lidY}" stroke="${o.line}" stroke-width="5"/>`:''}
   </g>
   <ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" fill="none" stroke="${o.line}" stroke-width="${o.sw||6}"/>`;
}


function puppet(key, t, cx, cy, sc, force){
  const c = CAST[key], m = force || cueAt(t), e = envAt(t), open = eyeOpen(t, c.blinks), look = lookAt(t, c.seed);
  const rot = 2.5*Math.sin(t*1.05 + c.seed) + (e-0.3)*5 + look[0]*1.5;
  const lift = -e*16 + 3*Math.sin(t*2.0 + c.seed);
  return `<g transform="translate(${cx},${cy}) scale(${sc})">
    <g transform="scale(1,${1+0.01*Math.sin(t*1.8+c.seed)})">${c.body(t,e)}</g>
    <g transform="translate(0,${lift}) rotate(${rot})">${c.draw(t,m,e,open,look)}</g></g>`;
}

// Robot variants. Each draw() works around the origin, head roughly within +-230.
const glowMouth = (c) => ({line:c, inside:c.replace('rgb','rgba').replace(')',',0.15)'), tongue:c.replace('rgb','rgba').replace(')',',0.45)'), teeth:c.replace('rgb','rgba').replace(')',',0.6)'), stroke:7});
const ledMask = (id, w, h, step) => `<pattern id="${id}p" width="${step}" height="${step}" patternUnits="userSpaceOnUse"><circle cx="${step/2}" cy="${step/2}" r="${step*0.38}" fill="#fff"/></pattern>
  <mask id="${id}"><rect x="${-w}" y="${-h}" width="${2*w}" height="${2*h}" fill="url(#${id}p)"/></mask>`;

const ROBOTS = {
  cog:{ name:'Cog', style:'Tin toy robot', bg:['#fbe3d0','#e8b49a'], seed:3,
    mouth:{line:'#1c1c1c', inside:'#3a0f0f', tongue:'#e05656', teeth:'#f2f2f2', stroke:5},
    draw(t,m,e,open,look){
      const rivets = [[-170,-150],[170,-150],[-170,130],[170,130],[0,-160]].map(([x,y])=>`<circle cx="${x}" cy="${y}" r="9" fill="#8d96a3" stroke="#4a515c" stroke-width="3"/>`).join('');
      const port = (x) => `<circle cx="${x}" cy="-40" r="58" fill="#d9dee6" stroke="#4a515c" stroke-width="7"/>
        ${eye(x,-40,44,44,open,look,{irisCol:'#1e88e5',irisCol2:'#7cc4ff',iris:0.6,lid:'#aab3bf',line:'#4a515c',sw:5})}`;
      return `<defs><linearGradient id="tin" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#e9edf2"/><stop offset="1" stop-color="#9aa4b1"/></linearGradient></defs>
        <line x1="0" y1="-185" x2="0" y2="-250" stroke="#4a515c" stroke-width="8"/><circle cx="0" cy="-258" r="18" fill="#e53935" stroke="#7a1414" stroke-width="4"/>
        <rect x="-235" y="-70" width="40" height="80" rx="8" fill="#c0392b" stroke="#4a515c" stroke-width="5"/><rect x="195" y="-70" width="40" height="80" rx="8" fill="#c0392b" stroke="#4a515c" stroke-width="5"/>
        <rect x="-195" y="-185" width="390" height="345" rx="26" fill="url(#tin)" stroke="#4a515c" stroke-width="8"/>
        ${rivets}${port(-80)}${port(80)}
        <rect x="-95" y="45" width="190" height="85" rx="16" fill="#2b2f36" stroke="#4a515c" stroke-width="6"/>
        <g transform="translate(0,85) scale(1.25)">${mouthSVG(m,this.mouth)}</g>
        ${[-60,-30,0,30,60].map(x=>`<line x1="${x}" y1="50" x2="${x}" y2="58" stroke="#5b6370" stroke-width="4"/>`).join('')}
        <path d="M-170,-170 L-60,-170" stroke="#fff" stroke-width="10" stroke-linecap="round" opacity="0.6"/>`;
    },
    body(t,e){ return `<rect x="-50" y="158" width="100" height="30" fill="#5b6370"/><rect x="-160" y="185" width="320" height="160" rx="18" fill="#c0392b" stroke="#4a515c" stroke-width="7"/>
      <circle cx="-70" cy="250" r="24" fill="#ffd54f" stroke="#4a515c" stroke-width="5"/><circle cx="0" cy="250" r="24" fill="${e>0.35?'#76ff03':'#33691e'}" stroke="#4a515c" stroke-width="5"/><circle cx="70" cy="250" r="24" fill="#4fc3f7" stroke="#4a515c" stroke-width="5"/>`; } },

  orbit:{ name:'Orbit', style:'Sleek white droid', bg:['#dfe9f5','#9fb7d6'], seed:5,
    mouth:glowMouth('rgb(90,200,255)'),
    draw(t,m,e,open,look){
      const ey = (x) => `<g transform="translate(${x+look[0]*10},${-20+look[1]*6}) scale(1,${Math.max(0.12,open)})"><ellipse rx="34" ry="24" fill="#5ac8ff"/><ellipse rx="22" ry="14" fill="#c9f0ff"/></g>`;
      return `<defs><radialGradient id="shell" cx="0.35" cy="0.3" r="0.85"><stop offset="0" stop-color="#ffffff"/><stop offset="0.7" stop-color="#e3e9f1"/><stop offset="1" stop-color="#b5c2d3"/></radialGradient>
        <linearGradient id="visor" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1b2433"/><stop offset="1" stop-color="#05080f"/></linearGradient></defs>
        <path d="M0,-215 C130,-215 205,-120 205,10 C205,130 120,190 0,190 C-120,190 -205,130 -205,10 C-205,-120 -130,-215 0,-215 Z" fill="url(#shell)" stroke="#7d8da3" stroke-width="5"/>
        <path d="M-170,-40 C-170,-130 170,-130 170,-40 L165,90 C120,140 -120,140 -165,90 Z" fill="url(#visor)"/>
        ${ey(-70)}${ey(70)}
        <g transform="translate(0,72) scale(1.15)">${mouthSVG(m,this.mouth)}</g>
        <path d="M-150,-70 C-120,-110 -40,-120 20,-112" stroke="#fff" stroke-width="10" fill="none" opacity="0.18" stroke-linecap="round"/>
        <ellipse cx="0" cy="-170" rx="30" ry="8" fill="#5ac8ff" opacity="${0.4+0.5*e}"/>`;
    },
    body(t,e){ return `<ellipse cx="0" cy="270" rx="150" ry="95" fill="url(#shell)" stroke="#7d8da3" stroke-width="5"/><ellipse cx="0" cy="250" rx="40" ry="10" fill="#5ac8ff" opacity="${0.3+0.6*e}"/>`; } },

  brass:{ name:'Gizmo', style:'Steampunk brass bot', bg:['#3b2a1e','#6b4a2e'], seed:9, dark:true,
    mouth:{line:'#2a1a0c', inside:'#1a0f06', tongue:'#c46a3a', teeth:'#f5e6c4', stroke:5},
    draw(t,m,e,open,look){
      const gear = (x,y,r,a) => `<g transform="translate(${x},${y}) rotate(${a})">${[...Array(8)].map((_,i)=>`<rect x="-7" y="${-r-10}" width="14" height="16" fill="#b8862b" transform="rotate(${i*45})"/>`).join('')}<circle r="${r}" fill="#b8862b" stroke="#5c3d12" stroke-width="4"/><circle r="${r*0.35}" fill="#5c3d12"/></g>`;
      return `<defs><radialGradient id="brass" cx="0.4" cy="0.3" r="0.8"><stop offset="0" stop-color="#f3cf7a"/><stop offset="1" stop-color="#a8741f"/></radialGradient>
        <radialGradient id="dome" cx="0.4" cy="0.35" r="0.7"><stop offset="0" stop-color="#e8fbff" stop-opacity="0.7"/><stop offset="1" stop-color="#9fd8e8" stop-opacity="0.25"/></radialGradient></defs>
        ${gear(-150,-150,34,t*40)}${gear(155,-140,26,-t*55)}
        <path d="M-175,-120 C-175,-150 175,-150 175,-120 L190,150 C190,175 -190,175 -190,150 Z" fill="url(#brass)" stroke="#5c3d12" stroke-width="7"/>
        <ellipse cx="0" cy="-130" rx="120" ry="40" fill="#8a5a18" stroke="#5c3d12" stroke-width="5"/>
        <path d="M-105,-135 C-105,-260 105,-260 105,-135 Z" fill="url(#dome)" stroke="#5c3d12" stroke-width="5"/>
        <path d="M-30,-140 L-15,-200 L0,-160 L15,-205 L30,-140" stroke="#ffcf5a" stroke-width="5" fill="none" opacity="${0.5+0.5*e}"/>
        ${eye(-72,-35,40,40,open,look,{irisCol:'#ff8f00',irisCol2:'#ffd180',iris:0.62,lid:'#c9963a',line:'#3b2408',sw:5})}
        ${eye(72,-35,40,40,open,look,{irisCol:'#ff8f00',irisCol2:'#ffd180',iris:0.62,lid:'#c9963a',line:'#3b2408',sw:5})}
        <circle cx="72" cy="-35" r="56" fill="none" stroke="#5c3d12" stroke-width="10"/><path d="M118,-5 Q140,60 120,120" stroke="#5c3d12" stroke-width="4" fill="none"/>
        <circle cx="-72" cy="-35" r="52" fill="none" stroke="#8a5a18" stroke-width="7"/>
        <rect x="-90" y="50" width="180" height="80" rx="12" fill="#3b2408"/>
        <g transform="translate(0,88) scale(1.15)">${mouthSVG(m,this.mouth)}</g>
        ${[-150,150].map(x=>`<circle cx="${x}" cy="60" r="10" fill="#5c3d12"/>`).join('')}`;
    },
    body(t,e){ return `<rect x="-60" y="165" width="120" height="25" fill="#5c3d12"/><path d="M-170,345 L-150,190 L150,190 L170,345 Z" fill="url(#brass)" stroke="#5c3d12" stroke-width="7"/>
      <circle cx="0" cy="265" r="45" fill="#f5e6c4" stroke="#5c3d12" stroke-width="6"/><line x1="0" y1="265" x2="${30*Math.cos(-1.2+e*2.2)}" y2="${265+30*Math.sin(-1.2+e*2.2)}" stroke="#b71c1c" stroke-width="5" stroke-linecap="round"/>`; } },

  tank:{ name:'Hauler', style:'Industrial work bot', bg:['#2b2f36','#4b525c'], seed:13, dark:true,
    mouth:glowMouth('rgb(255,170,40)'),
    draw(t,m,e,open,look){
      const sweep = Math.sin(t*1.3)*60 + look[0]*30;
      const stripes = [...Array(9)].map((_,i)=>`<path d="M${-220+i*55},150 l30,0 l-30,30 l-30,0 Z" fill="#1c1c1c"/>`).join('');
      return `<defs><linearGradient id="yel" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffd54a"/><stop offset="1" stop-color="#e0a800"/></linearGradient>
        <clipPath id="hz"><rect x="-215" y="150" width="430" height="30"/></clipPath></defs>
        <rect x="-215" y="-175" width="430" height="355" rx="18" fill="url(#yel)" stroke="#3a2e00" stroke-width="8"/>
        <rect x="-215" y="150" width="430" height="30" fill="#ffd54a"/><g clip-path="url(#hz)">${stripes}</g>
        <rect x="-170" y="-95" width="340" height="80" rx="40" fill="#141414" stroke="#3a2e00" stroke-width="6"/>
        <g transform="scale(1,${Math.max(0.15,open)})" transform-origin="0 -55"><ellipse cx="${sweep}" cy="-55" rx="55" ry="${26}" fill="#ffaa28" opacity="0.95"/><ellipse cx="${sweep}" cy="-55" rx="28" ry="12" fill="#fff2c2"/></g>
        <rect x="-120" y="20" width="240" height="105" rx="14" fill="#141414" stroke="#3a2e00" stroke-width="6"/>
        <g transform="translate(0,70) scale(1.3)">${mouthSVG(m,this.mouth)}</g>
        ${[-100,-60,-20,20,60,100].map(x=>`<line x1="${x}" y1="25" x2="${x}" y2="120" stroke="#141414" stroke-width="5" opacity="0.6"/>`).join('')}
        <rect x="-150" y="-205" width="70" height="35" rx="6" fill="#555" stroke="#222" stroke-width="5"/><circle cx="130" cy="-195" r="16" fill="${(Math.floor(t*2)%2)?'#ff7043':'#7a2e14'}" stroke="#222" stroke-width="5"/>
        ${[[-195,-155],[195,-155],[-195,130],[195,130]].map(([x,y])=>`<circle cx="${x}" cy="${y}" r="8" fill="#8a6d00"/>`).join('')}`;
    },
    body(t,e){ return `<rect x="-190" y="195" width="380" height="150" rx="16" fill="#4b525c" stroke="#1c1c1c" stroke-width="7"/><text x="0" y="290" text-anchor="middle" font-size="54" font-weight="800" fill="#ffd54a" font-family="DejaVu Sans">H-07</text>`; } },

  led:{ name:'Blip', style:'LED dot-matrix face', bg:['#10131a','#232a3a'], seed:17, dark:true,
    mouth:{line:'#ff3d6e', inside:'#ff3d6e', tongue:'#ff9ab3', teeth:'#ffd1dd', stroke:12},
    draw(t,m,e,open,look){
      const id = 'led'+uid++;
      const ey = (x) => `<g transform="translate(${x+look[0]*14},${-45+look[1]*8}) scale(1,${Math.max(0.12,open)})"><circle r="40" fill="#ff3d6e"/></g>`;
      return `<defs>${ledMask(id,170,150,14)}<radialGradient id="ledcase" cx="0.4" cy="0.3" r="0.9"><stop offset="0" stop-color="#4a5068"/><stop offset="1" stop-color="#1e2130"/></radialGradient></defs>
        <rect x="-210" y="-190" width="420" height="360" rx="90" fill="url(#ledcase)" stroke="#0a0b10" stroke-width="7"/>
        <rect x="-175" y="-155" width="350" height="290" rx="60" fill="#06070b"/>
        <rect x="-170" y="-150" width="340" height="280" fill="url(#${id}p)" opacity="0.07" mask="url(#${id})"/>
        <g mask="url(#${id})">${ey(-75)}${ey(75)}<g transform="translate(0,60) scale(1.5)">${mouthSVG(m,this.mouth)}</g></g>
        <rect x="-60" y="-215" width="120" height="30" rx="12" fill="#2a2f42" stroke="#0a0b10" stroke-width="5"/>
        <circle cx="-215" cy="-10" r="22" fill="#2a2f42" stroke="#0a0b10" stroke-width="5"/><circle cx="215" cy="-10" r="22" fill="#2a2f42" stroke="#0a0b10" stroke-width="5"/>`;
    },
    body(t,e){ return `<rect x="-140" y="190" width="280" height="155" rx="40" fill="#2a2f42" stroke="#0a0b10" stroke-width="7"/><circle cx="0" cy="262" r="${18+e*14}" fill="#ff3d6e" opacity="0.8"/>`; } },
};
// Old man variants from one parametric head, so each differs in hair, beard, hat, glasses and clothes.
function elder(o){
  return {
    name:o.name, style:o.style, bg:o.bg, seed:o.seed, dark:o.dark,
    mouth:{line:o.ink, inside:'#4a1616', tongue:'#c9605a', teeth:'#f3ead8', stroke:5, skin:o.skin},
    draw(t,m,e,open,look){
      const S = o.skin, D = o.skinDark, I = o.ink, H = o.hair, b = e*12;
      const wr = `<path d="M-150,-95 q20,-8 40,0 M-150,-80 q20,-8 40,0 M110,-95 q20,-8 40,0" stroke="${D}" stroke-width="3" fill="none" opacity="0.7"/>
        <path d="M-118,22 q-12,14 -4,30 M118,22 q12,14 4,30" stroke="${D}" stroke-width="4" fill="none" opacity="0.8"/>
        <path d="M-100,-5 q-10,8 -22,4 M100,-5 q10,8 22,4" stroke="${D}" stroke-width="3" fill="none"/>`;
      let back = '', front = '', beard = '', hat = '';
      if (o.hairStyle === 'tufts') back += `<path d="M-160,-30 C-200,-60 -190,-120 -150,-110 C-175,-80 -150,-50 -160,-30 Z M160,-30 C200,-60 190,-120 150,-110 C175,-80 150,-50 160,-30 Z" fill="${H}" stroke="${I}" stroke-width="4"/>
        <path d="M-180,-40 C-205,-90 -180,-140 -140,-130 C-150,-100 -150,-70 -160,-20 Z M180,-40 C205,-90 180,-140 140,-130 C150,-100 150,-70 160,-20 Z" fill="${H}" stroke="${I}" stroke-width="4"/>`;
      if (o.hairStyle === 'wild') back += [...Array(11)].map((_,i)=>{ const a = -Math.PI*0.95 + i*Math.PI*0.9/10, r1 = 150, r2 = 235 + 25*Math.sin(i*2.3 + t*1.5);
        return `<path d="M${r1*Math.cos(a-0.12)},${r1*Math.sin(a-0.12)-20} Q${r2*Math.cos(a)},${r2*Math.sin(a)-20} ${r1*Math.cos(a+0.18)},${r1*Math.sin(a+0.18)-20}" fill="${H}" stroke="${I}" stroke-width="4"/>`; }).join('');
      if (o.hairStyle === 'wildsides') back += [...Array(10)].map((_,i)=>{ const side = i<5?-1:1, k = i%5, a = side<0 ? Math.PI*(0.62+k*0.09) : Math.PI*(0.38-k*0.09), r1 = 150, r2 = 225 + 22*Math.sin(i*2.1 + t*1.7);
        return `<path d="M${r1*Math.cos(a-0.12)},${-r1*Math.sin(a-0.12)+10} Q${r2*Math.cos(a)},${-r2*Math.sin(a)+10} ${r1*Math.cos(a+0.14)},${-r1*Math.sin(a+0.14)+10}" fill="${H}" stroke="${I}" stroke-width="4"/>`; }).join('');
      if (o.hairStyle === 'short') front += `<path d="M-150,-60 C-155,-185 155,-185 150,-60 C130,-110 90,-125 0,-125 C-90,-125 -130,-110 -150,-60 Z" fill="${H}" stroke="${I}" stroke-width="4"/>`;
      if (o.hairStyle === 'long') back += `<path d="M-160,-60 C-210,40 -200,140 -170,180 L-120,60 Z M160,-60 C210,40 200,140 170,180 L120,60 Z" fill="${H}" stroke="${I}" stroke-width="4"/>`;
      const head = `<ellipse cx="-160" cy="5" rx="24" ry="40" fill="${S}" stroke="${I}" stroke-width="5"/><ellipse cx="160" cy="5" rx="24" ry="40" fill="${S}" stroke="${I}" stroke-width="5"/>
        <path d="M-155,-50 C-165,-200 165,-200 155,-50 C165,90 120,195 0,198 C-120,195 -165,90 -155,-50 Z" fill="${S}" stroke="${I}" stroke-width="6"/>
        <ellipse cx="-50" cy="-150" rx="40" ry="14" fill="#fff" opacity="${o.hairStyle==='short'?0:0.22}"/>`;
      if (o.beard === 'full') beard = `<path d="M-155,0 C-165,150 -90,250 0,262 C90,250 165,150 155,0 C135,70 100,90 70,80 C40,68 -40,68 -70,80 C-100,90 -135,70 -155,0 Z" fill="${H}" stroke="${I}" stroke-width="5"/>
        ${[-110,-60,-10,40,90].map((x,i)=>`<path d="M${x},${150+i%2*20} q10,22 20,0" stroke="${I}" stroke-width="3" fill="none" opacity="0.4"/>`).join('')}`;
      if (o.beard === 'long') beard = `<path d="M-150,10 C-160,170 -70,330 0,360 C70,330 160,170 150,10 C130,70 100,90 70,80 C40,68 -40,68 -70,80 C-100,90 -130,70 -150,10 Z" fill="${H}" stroke="${I}" stroke-width="5"/>
        ${[-80,-30,20,70].map(x=>`<path d="M${x},140 q10,90 ${x>0?-10:10},170" stroke="${I}" stroke-width="3" fill="none" opacity="0.35"/>`).join('')}`;
      if (o.beard === 'stubble') beard = `<path d="M-150,30 C-150,150 -80,195 0,198 C80,195 150,150 150,30 C120,90 60,85 0,85 C-60,85 -120,90 -150,30 Z" fill="${H}" opacity="0.35"/>`;
      if (o.beard === 'goatee') beard = `<path d="M-50,135 C-45,200 -20,220 0,222 C20,220 45,200 50,135 C30,150 -30,150 -50,135 Z" fill="${H}" stroke="${I}" stroke-width="4"/>`;
      const stache = o.stache ? `<path d="M0,62 C-30,48 -80,52 -${o.stache},${85+o.stache*0.1} C-70,98 -30,90 0,80 C30,90 70,98 ${o.stache},${85+o.stache*0.1} C80,52 30,48 0,62 Z" fill="${H}" stroke="${I}" stroke-width="4"/>` : '';
      const brow = (s) => `<path d="M${s*125},${-58-b} C${s*100},${-88-b} ${s*55},${-88-b} ${s*30},${-66-b*0.7}" stroke="${H}" stroke-width="${o.bushy?20:12}" fill="none" stroke-linecap="round"/>`;
      const eyes = `${eye(-72,-18,26,25,open,look,{irisCol:o.iris,iris:0.7,lid:S,line:I,sw:4})}${eye(72,-18,26,25,open,look,{irisCol:o.iris,iris:0.7,lid:S,line:I,sw:4})}
        <path d="M-98,12 q26,12 52,0 M46,12 q26,12 52,0" stroke="${D}" stroke-width="3" fill="none"/>`;
      const glasses = o.glasses === 'round' ? `<circle cx="-72" cy="-18" r="46" fill="#fff" fill-opacity="0.12" stroke="${o.frame||'#3a3a3a'}" stroke-width="7"/><circle cx="72" cy="-18" r="46" fill="#fff" fill-opacity="0.12" stroke="${o.frame||'#3a3a3a'}" stroke-width="7"/><path d="M-26,-22 Q0,-34 26,-22" stroke="${o.frame||'#3a3a3a'}" stroke-width="6" fill="none"/>`
        : o.glasses === 'half' ? `<path d="M-118,-8 L-28,-8 L-36,26 Q-72,40 -110,26 Z M118,-8 L28,-8 L36,26 Q72,40 110,26 Z" fill="#fff" fill-opacity="0.15" stroke="${o.frame||'#3a3a3a'}" stroke-width="6"/><path d="M-28,-8 Q0,-18 28,-8" stroke="${o.frame||'#3a3a3a'}" stroke-width="5" fill="none"/>` : '';
      if (o.hat === 'captain') hat = `<path d="M-185,-95 C-180,-210 180,-210 185,-95 Z" fill="#1d2a44" stroke="${I}" stroke-width="6"/><rect x="-190" y="-110" width="380" height="34" rx="10" fill="#f2f2f2" stroke="${I}" stroke-width="5"/>
        <path d="M-160,-78 C-80,-50 80,-50 160,-78 L150,-60 C80,-34 -80,-34 -150,-60 Z" fill="#111" stroke="${I}" stroke-width="5"/><path d="M-30,-160 L0,-185 L30,-160 L0,-135 Z" fill="#e8b923" stroke="#7a5a00" stroke-width="4"/>
        <path d="M-150,-92 Q0,-80 150,-92" stroke="#e8b923" stroke-width="5" fill="none"/>`;
      if (o.hat === 'wizard') hat = `<path d="M-200,-95 C-120,-120 120,-120 200,-95 C140,-70 -140,-70 -200,-95 Z" fill="#3b2a8c" stroke="${I}" stroke-width="6"/><path d="M-120,-105 C-60,-200 10,-300 90,-${340+8*Math.sin(t*1.4)} C60,-260 110,-180 120,-105 Z" fill="#4a35b0" stroke="${I}" stroke-width="6"/>
        ${[[-40,-170],[40,-230],[10,-140],[70,-300]].map(([x,y])=>`<path d="M${x},${y-12} L${x+4},${y-3} L${x+13},${y} L${x+4},${y+3} L${x},${y+12} L${x-4},${y+3} L${x-13},${y} L${x-4},${y-3} Z" fill="#ffd54f"/>`).join('')}`;
      if (o.hat === 'straw') hat = `<ellipse cx="0" cy="-100" rx="260" ry="48" fill="#e2c275" stroke="#7a5a1e" stroke-width="6"/><path d="M-130,-105 C-125,-215 125,-215 130,-105 Z" fill="#ebcf86" stroke="#7a5a1e" stroke-width="6"/>
        <path d="M-128,-125 C-60,-110 60,-110 128,-125 L130,-105 C60,-92 -60,-92 -130,-105 Z" fill="#b23a2a"/>${[...Array(9)].map((_,i)=>`<line x1="${-220+i*55}" y1="-118" x2="${-200+i*55}" y2="-82" stroke="#b8974a" stroke-width="3"/>`).join('')}`;
      if (o.hat === 'flatcap') hat = `<path d="M-160,-80 C-170,-190 140,-200 170,-110 C200,-95 215,-75 190,-68 C120,-60 -100,-62 -160,-80 Z" fill="#6b6b5a" stroke="${I}" stroke-width="6"/><path d="M-140,-140 Q0,-175 140,-125" stroke="#55554a" stroke-width="4" fill="none"/><circle cx="0" cy="-168" r="8" fill="#55554a"/>`;
      return back + head + front + wr + eyes + glasses + beard + `<path d="M0,-5 C-22,40 -30,58 -6,64 M4,64 C20,62 28,50 20,36" stroke="${D}" stroke-width="6" fill="${S}" stroke-linecap="round"/>` +
        `<g transform="translate(0,${o.mouthY||112}) scale(0.95)">${mouthSVG(m,this.mouth)}</g>` + stache + brow(-1) + brow(1) + hat + (o.extra ? o.extra(t,e,o) : '');
    },
    body(t,e){ return `<rect x="-45" y="185" width="90" height="40" fill="${o.skin}"/>${o.clothes}`; }
  };
}
const CARDIGAN = `<path d="M-200,345 C-200,245 -120,210 0,210 C120,210 200,245 200,345 Z" fill="#7a8b5a" stroke="#3a4228" stroke-width="7"/><path d="M-45,212 L0,345 L45,212" fill="#f1ecdf" stroke="#3a4228" stroke-width="5"/><circle cx="-14" cy="270" r="7" fill="#3a4228"/><circle cx="-24" cy="310" r="7" fill="#3a4228"/>`;
const PEACOAT = `<path d="M-205,345 C-205,245 -120,210 0,210 C120,210 205,245 205,345 Z" fill="#1d2a44" stroke="#0c1222" stroke-width="7"/>${[[-60,260],[60,260],[-60,310],[60,310]].map(([x,y])=>`<circle cx="${x}" cy="${y}" r="10" fill="#e8b923"/>`).join('')}`;
const ROBE = `<path d="M-210,345 C-210,245 -120,210 0,210 C120,210 210,245 210,345 Z" fill="#4a35b0" stroke="#22175e" stroke-width="7"/>`;
const LABCOAT = `<path d="M-205,345 C-205,245 -120,210 0,210 C120,210 205,245 205,345 Z" fill="#f4f6f8" stroke="#7a8592" stroke-width="7"/><path d="M-40,212 L0,290 L40,212" fill="#b33a3a" stroke="#7a8592" stroke-width="5"/><rect x="85" y="270" width="60" height="45" rx="6" fill="none" stroke="#7a8592" stroke-width="5"/><line x1="100" y1="262" x2="100" y2="290" stroke="#1e6fd9" stroke-width="5"/>`;
const PLAID = `<path d="M-205,345 C-205,245 -120,210 0,210 C120,210 205,245 205,345 Z" fill="#b5352a" stroke="#5a1a14" stroke-width="7"/>${[-150,-90,-30,30,90,150].map(x=>`<line x1="${x}" y1="225" x2="${x}" y2="345" stroke="#5a1a14" stroke-width="7" opacity="0.5"/>`).join('')}${[[250,150],[295,185],[335,200]].map(([y,w])=>`<line x1="${-w}" y1="${y}" x2="${w}" y2="${y}" stroke="#5a1a14" stroke-width="7" opacity="0.5"/>`).join('')}<path d="M-110,345 L-110,280 L110,280 L110,345" fill="#3d5a80" stroke="#1d2c44" stroke-width="6"/>`;
const VEST = `<path d="M-205,345 C-205,245 -120,210 0,210 C120,210 205,245 205,345 Z" fill="#e9e2d2" stroke="#6b6250" stroke-width="7"/><path d="M-150,345 L-150,250 L-35,215 L0,280 L35,215 L150,250 L150,345 Z" fill="#7a3b2e" stroke="#3d1d17" stroke-width="6"/><path d="M-30,215 L0,280 L30,215" fill="none" stroke="#3a3a3a" stroke-width="5"/>`;

const ELDERS = {
  walt: elder({name:'Grandpa Walt', style:'Cardigan grandpa', bg:['#f6ead7','#e0c9a5'], seed:71, skin:'#f2c9a4', skinDark:'#c08a66', ink:'#5a3a26', hair:'#f4f4f2', iris:'#4a7ab0',
    hairStyle:'tufts', stache:95, glasses:'round', bushy:true, clothes:CARDIGAN}),
  captain: elder({name:'Cap\u2019n Abe', style:'Old sea captain', bg:['#cfe3ee','#7fa8c2'], seed:73, skin:'#e8b48e', skinDark:'#b07b58', ink:'#3e2718', hair:'#e9e9e6', iris:'#2d6f8f',
    hairStyle:'none', beard:'full', stache:85, hat:'captain', bushy:true, clothes:PEACOAT}),
  wizard: elder({name:'Old Merrow', style:'Storybook wizard', bg:['#2a1f52','#5a3f99'], seed:79, dark:true, skin:'#f0caa8', skinDark:'#bf8f6c', ink:'#3a2440', hair:'#f7f7fb', iris:'#5a4ab8',
    hairStyle:'long', beard:'long', stache:100, hat:'wizard', bushy:true, clothes:ROBE}),
  prof: elder({name:'Dr. Voss', style:'Mad-scientist professor', bg:['#e4eef0','#a9c4c9'], seed:83, skin:'#f1c7a2', skinDark:'#bd8b67', ink:'#4a3020', hair:'#f2f2f2', iris:'#6b4a2a',
    hairStyle:'wild', stache:90, bushy:true, glasses:'half', clothes:LABCOAT}),
  hank: elder({name:'Farmer Hank', style:'Weathered farmer', bg:['#f3e3b0','#d9b862'], seed:89, skin:'#e0a679', skinDark:'#a8714c', ink:'#4a2c18', hair:'#a9a9a4', iris:'#4f6b3a',
    hairStyle:'short', beard:'stubble', hat:'straw', clothes:PLAID}),
  pops: elder({name:'Pops', style:'Flat-cap granddad', bg:['#e9dfd3','#b9a58c'], seed:97, skin:'#8d5a3b', skinDark:'#5e3a24', ink:'#2e1a10', hair:'#d8d6d2', iris:'#3a2416',
    hairStyle:'short', beard:'goatee', stache:70, hat:'flatcap', glasses:'round', frame:'#b88a2c', clothes:VEST}),
};

// Sci-fi and scientist accessories, drawn over the head.
const GOGGLES = (strap, lens) => (t,e,o) => `<path d="M-160,-112 Q0,-140 160,-112" stroke="${strap}" stroke-width="16" fill="none"/>
  ${[-58,58].map(x=>`<circle cx="${x}" cy="-118" r="40" fill="#5a4a2a" stroke="#2a2212" stroke-width="6"/><circle cx="${x}" cy="-118" r="28" fill="${lens}" opacity="0.85"/><path d="M${x-14},-130 q8,-8 18,-4" stroke="#fff" stroke-width="5" fill="none" opacity="0.7"/>`).join('')}
  <rect x="-18" y="-126" width="36" height="14" rx="5" fill="#2a2212"/>`;
const LOUPE = (t,e,o) => `<path d="M-162,-80 Q0,-120 162,-80" stroke="#2b2b2b" stroke-width="14" fill="none"/>
  <path d="M60,-95 L80,-40" stroke="#2b2b2b" stroke-width="8"/><circle cx="72" cy="-18" r="40" fill="#cfefff" fill-opacity="0.25" stroke="#2b2b2b" stroke-width="10"/>
  <circle cx="72" cy="-18" r="30" fill="none" stroke="#fff" stroke-width="3" opacity="0.6"/><circle cx="-150" cy="-85" r="14" fill="#ffe082" stroke="#2b2b2b" stroke-width="4"/>`;
const HEADSET = (t,e,o) => `<path d="M-178,0 C-190,-210 190,-210 178,0" stroke="#2b2b2b" stroke-width="16" fill="none"/>
  <rect x="-200" y="-35" width="46" height="80" rx="18" fill="#3a3a3a" stroke="#111" stroke-width="5"/><rect x="154" y="-35" width="46" height="80" rx="18" fill="#3a3a3a" stroke="#111" stroke-width="5"/>
  <path d="M-170,40 C-160,120 -120,150 -70,150" stroke="#2b2b2b" stroke-width="8" fill="none"/><rect x="-80" y="138" width="30" height="22" rx="10" fill="${e>0.3?'#e53935':'#5a1a1a'}"/>`;
const MONOCLE = (t,e,o) => `<circle cx="72" cy="-18" r="40" fill="#fff" fill-opacity="0.12" stroke="#c9a227" stroke-width="7"/><path d="M110,0 Q130,90 105,170" stroke="#c9a227" stroke-width="3" fill="none"/>`;
const BOWTIE_COAT = LABCOAT.replace('<path d="M-40,212 L0,290 L40,212" fill="#b33a3a" stroke="#7a8592" stroke-width="5"/>', '<path d="M-40,222 L0,236 L40,222 L40,252 L0,238 L-40,252 Z" fill="#2e5aa8" stroke="#1a2f5a" stroke-width="4"/>');
const APRON = `<path d="M-205,345 C-205,245 -120,210 0,210 C120,210 205,245 205,345 Z" fill="#5d6b7a" stroke="#2a323b" stroke-width="7"/><path d="M-110,345 L-110,240 L110,240 L110,345" fill="#8d5a2e" stroke="#4a2c12" stroke-width="6"/><rect x="-60" y="270" width="50" height="40" rx="5" fill="none" stroke="#4a2c12" stroke-width="4"/><line x1="-45" y1="262" x2="-45" y2="290" stroke="#c0c0c0" stroke-width="6"/>`;
const SWEATER = `<path d="M-205,345 C-205,245 -120,210 0,210 C120,210 205,245 205,345 Z" fill="#3f5b7a" stroke="#1d2c3d" stroke-width="7"/><path d="M-50,212 Q0,250 50,212" stroke="#2e4560" stroke-width="12" fill="none"/>
  <rect x="70" y="260" width="90" height="36" rx="6" fill="#f3d36b" stroke="#6b5520" stroke-width="3"/><text x="115" y="286" text-anchor="middle" font-size="20" font-weight="700" fill="#3a2e00" font-family="DejaVu Sans">W4JB</text>`;
const FLIGHTSUIT = `<path d="M-205,345 C-205,245 -120,210 0,210 C120,210 205,245 205,345 Z" fill="#e8741f" stroke="#6b2f08" stroke-width="7"/><line x1="0" y1="215" x2="0" y2="345" stroke="#6b2f08" stroke-width="5"/>
  <circle cx="-110" cy="275" r="26" fill="#1d3d7a" stroke="#fff" stroke-width="4"/><path d="M-125,280 L-110,262 L-95,280" stroke="#fff" stroke-width="4" fill="none"/><rect x="60" y="255" width="80" height="18" rx="4" fill="#fff" opacity="0.85"/>`;
const SPACESUIT = `<path d="M-215,345 C-215,240 -120,205 0,205 C120,205 215,240 215,345 Z" fill="#eef2f9" stroke="#55627d" stroke-width="7"/><rect x="-60" y="250" width="120" height="60" rx="10" fill="#33415f"/>${[-30,0,30].map((x,i)=>`<circle cx="${x}" cy="280" r="9" fill="${['#ff5d73','#ffd35a','#5ff4a0'][i]}"/>`).join('')}<rect x="90" y="245" width="60" height="38" rx="4" fill="#c62828"/><rect x="90" y="245" width="26" height="20" fill="#1d3d7a"/>`;

// An elder inside a space helmet: helmet and visor behind, the head scaled to sit in it, glare in front.
function helmeted(base){
  const inner = base.draw;
  return { ...base, draw(t,m,e,open,look){
    return `<defs><radialGradient id="ehelm" cx="0.4" cy="0.3" r="0.8"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#c9d3e6"/></radialGradient><clipPath id="evis"><circle cx="0" cy="5" r="200"/></clipPath></defs>
      <circle r="250" fill="url(#ehelm)" stroke="#55627d" stroke-width="7"/><rect x="-35" y="-268" width="70" height="30" rx="10" fill="#ff8f3f" stroke="#55627d" stroke-width="5"/>
      <circle cx="0" cy="5" r="205" fill="#14203e" stroke="#55627d" stroke-width="7"/>
      <g clip-path="url(#evis)"><g transform="translate(0,25) scale(0.8)">${inner.call(this,t,m,e,open,look)}</g>
        <path d="M-170,-70 C-155,-150 -70,-185 10,-185 C-70,-160 -135,-110 -150,-30 Z" fill="#fff" opacity="0.2"/>
        <ellipse cx="120" cy="130" rx="34" ry="12" fill="#fff" opacity="0.1" transform="rotate(-40 120 130)"/></g>`; } };
}

const SCIFI = {
  voss: elder({name:'Dr. Voss', style:'Mad scientist, goggles up', bg:['#e4eef0','#a9c4c9'], seed:83, skin:'#f1c7a2', skinDark:'#bd8b67', ink:'#4a3020', hair:'#f2f2f2', iris:'#6b4a2a',
    hairStyle:'wild', stache:90, bushy:true, glasses:'half', clothes:LABCOAT, extra:GOGGLES('#5a3a1a','#7fd3ff')}),
  ray: helmeted(elder({name:'Commander Ray', style:'Veteran astronaut', bg:['#0d1b3e','#24407a'], seed:131, dark:true, skin:'#e6b08a', skinDark:'#b07b58', ink:'#3e2718', hair:'#ececec', iris:'#3b6fa0',
    hairStyle:'short', stache:90, bushy:true, clothes:SPACESUIT})),
  quill: elder({name:'Professor Quill', style:'Bald-dome inventor', bg:['#efe6f5','#c2acd6'], seed:137, skin:'#f0c4a0', skinDark:'#bb8864', ink:'#45281a', hair:'#f5f5f5', iris:'#3f7a4a',
    hairStyle:'wildsides', stache:80, bushy:true, clothes:BOWTIE_COAT, extra:MONOCLE}),
  tom: elder({name:'Tinker Tom', style:'Workbench tinkerer', bg:['#e9e4da','#b9ad97'], seed:139, skin:'#e7b791', skinDark:'#ad7c58', ink:'#3e2718', hair:'#bdbdb8', iris:'#4a6a8a',
    hairStyle:'tufts', beard:'full', stache:85, bushy:true, clothes:APRON, extra:LOUPE}),
  sparks: elder({name:'Sparks', style:'Ham radio operator', bg:['#dce8f0','#93b2c9'], seed:149, skin:'#eab993', skinDark:'#b5835f', ink:'#40291a', hair:'#c9c9c4', iris:'#5a4632',
    hairStyle:'short', stache:75, glasses:'round', clothes:SWEATER, extra:HEADSET}),
  chief: elder({name:'Chief Odell', style:'Starship engineer', bg:['#1e2a33','#3c5566'], seed:151, dark:true, skin:'#7a4a30', skinDark:'#4e2d1b', ink:'#24140b', hair:'#e9e7e2', iris:'#2e1a0e',
    hairStyle:'short', beard:'full', stache:85, bushy:true, clothes:FLIGHTSUIT, extra:GOGGLES('#2b2b2b','#ffb347')}),
};
// Screen robots, second pass: Signal's face language on every one (rounded eyes with a highlight,
// an outlined mouth with tinted teeth and tongue, scanlines, glass glare) on distinct physical cases.
const tint = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n>>16},${(n>>8)&255},${n&255},${a})`; };
const sigMouth = (c) => ({line:c, inside:tint(c,0.16), tongue:tint(c,0.5), teeth:tint(c,0.65), stroke:7});
function sigFace(c, look, open, m, e, o = {}){
  const ex = o.ex || 60, ey = o.ey || -40, w = o.ew || 56, h = o.eh || 68;
  const eye = (x) => `<g transform="translate(${x+look[0]*8},${ey+look[1]*6}) scale(1,${Math.max(0.1,open)})">
    <rect x="${-w/2}" y="${-h/2}" width="${w}" height="${h}" rx="${o.round ? w/2 : 12}" fill="${c}"/>
    <rect x="${-w/2+10}" y="${-h/2+9}" width="${w*0.26}" height="${h*0.26}" rx="4" fill="#fff" opacity="0.75"/></g>`;
  const brow = o.brows ? (x) => `<rect x="${x-30+look[0]*8}" y="${ey-h/2-26-e*14}" width="60" height="10" rx="5" fill="${c}"/>` : () => '';
  return `${eye(-ex)}${eye(ex)}${brow(-ex)}${brow(ex)}<g transform="translate(0,${o.my||62}) scale(${o.ms||1.35})">${mouthSVG(m, sigMouth(c))}</g>`;
}
function scan(x, y, w, h, n){ return [...Array(n)].map((_,i)=>`<rect x="${x}" y="${y+i*h/n}" width="${w}" height="3" fill="#000" opacity="0.28"/>`).join(''); }
function glass(x, y, w){ return `<path d="M${x},${y} Q${x+w*0.45},${y-22} ${x+w*0.95},${y} L${x+w*0.92},${y+20} Q${x+w*0.45},${y} ${x+5},${y+22} Z" fill="#fff" opacity="0.09"/>`; }

const SCREENS2 = {
  channel:{ name:'Channel', style:'Rabbit-ear wood TV', bg:['#2a1d16','#5b3b28'], seed:201, dark:true,
    draw(t,m,e,open,look){ const c = '#ffc061', sw = (t*110)%240;
      return `<defs><linearGradient id="wood" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#b07040"/><stop offset="1" stop-color="#6e3f1f"/></linearGradient>
        <radialGradient id="chs" cx="0.5" cy="0.45" r="0.7"><stop offset="0" stop-color="#3a2408"/><stop offset="1" stop-color="#120a02"/></radialGradient>
        <clipPath id="chc"><rect x="-165" y="-150" width="250" height="250" rx="80"/></clipPath></defs>
        <line x1="-10" y1="-195" x2="-120" y2="-300" stroke="#c9c9c9" stroke-width="6"/><line x1="10" y1="-195" x2="${90+6*Math.sin(t*2)}" y2="-305" stroke="#c9c9c9" stroke-width="6"/><ellipse cx="0" cy="-195" rx="38" ry="16" fill="#3a3a3a"/>
        <rect x="-215" y="-190" width="430" height="350" rx="34" fill="url(#wood)" stroke="#3a1e0c" stroke-width="8"/>
        ${[...Array(6)].map((_,i)=>`<path d="M-205,${-150+i*55} q200,${10+i*3} 410,0" stroke="#5a3016" stroke-width="3" fill="none" opacity="0.35"/>`).join('')}
        <rect x="-180" y="-165" width="280" height="280" rx="92" fill="#d9c7a0" stroke="#3a1e0c" stroke-width="5"/>
        <rect x="-165" y="-150" width="250" height="250" rx="80" fill="url(#chs)"/>
        <g clip-path="url(#chc)"><g transform="translate(-40,-15)">${sigFace(c,look,open,m,e,{ex:52,ew:50,eh:60,brows:true})}</g>${scan(-165,-150,250,250,13)}
          <rect x="-165" y="${-150+sw}" width="250" height="14" fill="${c}" opacity="0.06"/></g>${glass(-150,-130,220)}
        <circle cx="160" cy="-100" r="30" fill="#d9c7a0" stroke="#3a1e0c" stroke-width="5"/><line x1="160" y1="-100" x2="${160+22*Math.cos(t*0.6)}" y2="${-100+22*Math.sin(t*0.6)}" stroke="#3a1e0c" stroke-width="5"/>
        <circle cx="160" cy="-20" r="22" fill="#d9c7a0" stroke="#3a1e0c" stroke-width="5"/>
        ${[0,1,2,3,4].map(i=>`<rect x="132" y="${30+i*18}" width="56" height="8" rx="4" fill="#3a1e0c"/>`).join('')}`; },
    body(t,e){ return `<path d="M-150,160 L-175,330 M150,160 L175,330 M-60,160 L-70,330 M60,160 L70,330" stroke="#3a1e0c" stroke-width="14" stroke-linecap="round"/>`; } },

  boom:{ name:'Bass', style:'Boombox head', bg:['#14161f','#2d3350'], seed:203, dark:true,
    draw(t,m,e,open,look){ const c = '#6fe3ff', p = 1 + e*0.12;
      const spk = (x) => `<g transform="translate(${x},20)"><circle r="78" fill="#1b1b22" stroke="#0a0a0d" stroke-width="6"/><g transform="scale(${p})"><circle r="58" fill="#2e2e38"/><circle r="30" fill="#4a4a58"/><circle r="12" fill="#14141a"/></g>
        ${[...Array(8)].map((_,i)=>`<circle cx="${68*Math.cos(i*Math.PI/4)}" cy="${68*Math.sin(i*Math.PI/4)}" r="3" fill="#5a5a66"/>`).join('')}</g>`;
      return `<defs><linearGradient id="boomg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e9ecf2"/><stop offset="1" stop-color="#9aa1b0"/></linearGradient></defs>
        <path d="M-160,-150 C-160,-230 160,-230 160,-150" stroke="#2b2b33" stroke-width="22" fill="none" stroke-linecap="round"/>
        <rect x="-240" y="-150" width="480" height="290" rx="34" fill="url(#boomg)" stroke="#3a3f4c" stroke-width="8"/>
        ${spk(-150)}${spk(150)}
        <rect x="-72" y="-120" width="144" height="215" rx="18" fill="#06121a" stroke="#3a3f4c" stroke-width="6"/>
        <g transform="translate(0,-25) scale(0.72)">${sigFace(c,look,open,m,e,{ex:46,ew:44,eh:54,my:70,ms:1.25})}</g>${scan(-72,-120,144,215,12)}${glass(-64,-108,130)}
        ${[-200,-160,-120,120,160,200].map((x,i)=>`<rect x="${x-14}" y="-142" width="28" height="12" rx="3" fill="${i===2&&e>0.3?'#ff5252':'#5a5f6e'}"/>`).join('')}`; },
    body(t,e){ return `<rect x="-55" y="140" width="110" height="40" fill="#2b2b33"/><rect x="-160" y="175" width="320" height="165" rx="30" fill="#3a3f4c" stroke="#14161f" stroke-width="7"/>
      ${[...Array(9)].map((_,i)=>{const h=8+Math.min(70,e*70*(0.4+0.6*Math.abs(Math.sin(i*1.9+t*8)))); return `<rect x="${-118+i*28}" y="${300-h}" width="18" height="${h}" rx="3" fill="#6fe3ff" opacity="0.85"/>`;}).join('')}`; } },

  arcade:{ name:'Joy', style:'Arcade cabinet', bg:['#1a0f2e','#46206b'], seed:207, dark:true,
    draw(t,m,e,open,look){ const c = '#ff6ad5';
      const bulbs = [...Array(12)].map((_,i)=>`<circle cx="${-165+i*30}" cy="-236" r="6" fill="${((i+Math.floor(t*8))%3===0)?'#ffe066':'#6b4a12'}"/>`).join('');
      return `<defs><linearGradient id="arc" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#2b1fd1"/><stop offset="1" stop-color="#5a2fe6"/></linearGradient>
        <clipPath id="arcc"><rect x="-150" y="-140" width="300" height="245" rx="18"/></clipPath></defs>
        <path d="M-200,-260 L200,-260 L215,180 L-215,180 Z" fill="url(#arc)" stroke="#120a3a" stroke-width="8" stroke-linejoin="round"/>
        <rect x="-185" y="-245" width="370" height="62" rx="10" fill="#120a3a"/>${bulbs}
        <text x="0" y="-194" text-anchor="middle" font-size="28" font-weight="800" fill="#ffe066" font-family="DejaVu Sans" letter-spacing="6">JOY</text>
        <rect x="-170" y="-160" width="340" height="285" rx="26" fill="#120a3a"/>
        <rect x="-150" y="-140" width="300" height="245" rx="18" fill="#12041a"/>
        <g clip-path="url(#arcc)"><g transform="translate(0,-20)">${sigFace(c,look,open,m,e,{ex:62,brows:true})}</g>${scan(-150,-140,300,245,12)}</g>${glass(-140,-125,270)}
        <rect x="-200" y="130" width="400" height="50" fill="#120a3a"/>
        <circle cx="-110" cy="150" r="16" fill="#ff3b6b"/><rect x="-114" y="150" width="8" height="26" fill="#ccc"/>
        <circle cx="60" cy="152" r="13" fill="#3bd1ff"/><circle cx="100" cy="146" r="13" fill="#ffe066"/><circle cx="140" cy="152" r="13" fill="#7cff6b"/>`; },
    body(){ return `<path d="M-215,180 L-200,340 L200,340 L215,180 Z" fill="#2b1fd1" stroke="#120a3a" stroke-width="7"/><rect x="-50" y="250" width="100" height="50" rx="6" fill="#120a3a"/><rect x="-14" y="262" width="28" height="26" rx="4" fill="#ffe066" opacity="0.8"/>`; } },

  dot:{ name:'Blink', style:'Blip, rounder and cyan', bg:['#0b1420','#1c3046'], seed:211, dark:true,
    draw(t,m,e,open,look){ const c = '#3fe8ff', id = 'bk'+(uid++);
      return `<defs>${ledMask(id,170,150,13)}<radialGradient id="bkc" cx="0.4" cy="0.3" r="0.9"><stop offset="0" stop-color="#f4f7fb"/><stop offset="1" stop-color="#aab6c6"/></radialGradient></defs>
        <circle cx="-215" cy="-20" r="34" fill="#cfd7e2" stroke="#56627a" stroke-width="6"/><circle cx="215" cy="-20" r="34" fill="#cfd7e2" stroke="#56627a" stroke-width="6"/>
        <circle cx="-215" cy="-20" r="12" fill="${c}" opacity="${0.4+0.6*e}"/><circle cx="215" cy="-20" r="12" fill="${c}" opacity="${0.4+0.6*e}"/>
        <rect x="-200" y="-195" width="400" height="355" rx="120" fill="url(#bkc)" stroke="#56627a" stroke-width="7"/>
        <rect x="-165" y="-160" width="330" height="285" rx="90" fill="#050a10"/>
        <rect x="-165" y="-160" width="330" height="285" fill="url(#${id}p)" opacity="0.08" mask="url(#${id})"/>
        <g mask="url(#${id})"><g transform="translate(0,-25) scale(1.15)">${sigFace(c,look,open,m,e,{ex:62,round:true,brows:true})}</g></g>
        ${glass(-140,-140,250)}`; },
    body(t,e){ return `<rect x="-140" y="185" width="280" height="155" rx="50" fill="url(#bkc)" stroke="#56627a" stroke-width="7"/><circle cx="0" cy="262" r="${18+e*14}" fill="#3fe8ff" opacity="0.8"/>`; } },

  radio:{ name:'Dial', style:'1950s radio cabinet', bg:['#203a35','#3f6b5f'], seed:213, dark:true,
    draw(t,m,e,open,look){ const c = '#ffdd88', needle = -120 + 240*((Math.sin(t*0.35)+1)/2);
      return `<defs><linearGradient id="bake" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e05a3a"/><stop offset="1" stop-color="#9c2f1c"/></linearGradient>
        <clipPath id="rdc"><path d="M-150,100 L-150,-60 C-150,-170 150,-170 150,-60 L150,100 Z"/></clipPath></defs>
        <path d="M-210,170 L-210,-60 C-210,-250 210,-250 210,-60 L210,170 Z" fill="url(#bake)" stroke="#4a1208" stroke-width="8"/>
        <path d="M-165,110 L-165,-60 C-165,-190 165,-190 165,-60 L165,110 Z" fill="#f3e2b8" stroke="#4a1208" stroke-width="5"/>
        <path d="M-150,100 L-150,-60 C-150,-170 150,-170 150,-60 L150,100 Z" fill="#1a1004"/>
        <g clip-path="url(#rdc)"><g transform="translate(0,-25)">${sigFace(c,look,open,m,e,{ex:58,brows:true})}</g>${scan(-150,-175,300,280,14)}</g>
        <path d="M-130,-110 Q0,-175 120,-120" stroke="#fff" stroke-width="12" fill="none" opacity="0.08" stroke-linecap="round"/>
        <rect x="-150" y="122" width="300" height="34" rx="6" fill="#f3e2b8" stroke="#4a1208" stroke-width="4"/>
        ${[...Array(11)].map((_,i)=>`<line x1="${-130+i*26}" y1="128" x2="${-130+i*26}" y2="${i%2?138:144}" stroke="#4a1208" stroke-width="3"/>`).join('')}
        <line x1="${needle}" y1="124" x2="${needle}" y2="154" stroke="#d62828" stroke-width="4"/>
        <circle cx="-185" cy="140" r="16" fill="#f3e2b8" stroke="#4a1208" stroke-width="4"/><circle cx="185" cy="140" r="16" fill="#f3e2b8" stroke="#4a1208" stroke-width="4"/>`; },
    body(){ return `<rect x="-180" y="170" width="360" height="30" rx="8" fill="#4a1208"/><path d="M-160,200 L-175,335 M160,200 L175,335" stroke="#4a1208" stroke-width="14" stroke-linecap="round"/>`; } },

  rover:{ name:'Scout', style:'Phone-face rover bot', bg:['#e9e4f7','#b6a9e6'], seed:217,
    draw(t,m,e,open,look){ const c = '#b48cff';
      return `<defs><linearGradient id="rov" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#cfd3e0"/></linearGradient>
        <clipPath id="rvc"><rect x="-175" y="-140" width="350" height="250" rx="40"/></clipPath></defs>
        <rect x="-215" y="-180" width="430" height="330" rx="70" fill="url(#rov)" stroke="#4b4f63" stroke-width="7"/>
        <rect x="-175" y="-140" width="350" height="250" rx="40" fill="#120a24"/>
        <g clip-path="url(#rvc)"><g transform="translate(0,-25)">${sigFace(c,look,open,m,e,{ex:70,round:true,ew:62,eh:72,brows:true})}</g>${scan(-175,-140,350,250,12)}</g>${glass(-160,-125,300)}
        <circle cx="0" cy="-160" r="8" fill="#4b4f63"/>
        <rect x="-235" y="-60" width="22" height="90" rx="10" fill="#ffb84d" stroke="#4b4f63" stroke-width="5"/><rect x="213" y="-60" width="22" height="90" rx="10" fill="#ffb84d" stroke="#4b4f63" stroke-width="5"/>`; },
    body(t,e){ const tr = (t*80)%40;
      return `<rect x="-18" y="150" width="36" height="50" fill="#4b4f63"/><rect x="-150" y="195" width="300" height="80" rx="24" fill="url(#rov)" stroke="#4b4f63" stroke-width="7"/>
      <rect x="-190" y="270" width="380" height="70" rx="35" fill="#2e3142" stroke="#14161f" stroke-width="6"/>
      ${[...Array(10)].map((_,i)=>`<rect x="${-180+i*40+tr*0}" y="278" width="20" height="54" rx="6" fill="#4b4f63"/>`).join('')}
      <circle cx="-150" cy="305" r="24" fill="#5a5e72"/><circle cx="150" cy="305" r="24" fill="#5a5e72"/>`; } },
};
// The two generic templates the owner locked (2026-12-29): Elder, from Tinker Tom, and Rover, from
// Scout. A character is a template plus a small set of settings; the editor changes settings, and
// "Describe a change" is the generative path that turns words into settings.
function puppetOf(c, t, cx, cy, sc, force){
  if (!c.blinks) c.blinks = blinkTimes(c.seed, 900);
  const m = force || cueAt(t), e = envAt(t), open = eyeOpen(t, c.blinks), look = lookAt(t % 300, c.seed);
  const rot = 2.5*Math.sin(t*1.05 + c.seed) + (e-0.3)*5 + look[0]*1.5, lift = -e*16 + 3*Math.sin(t*2.0 + c.seed);
  return `<g transform="translate(${cx},${cy}) scale(${sc})"><g transform="scale(1,${1+0.01*Math.sin(t*1.8+c.seed)})">${c.body(t,e)}</g>
    <g transform="translate(0,${lift}) rotate(${rot})">${c.draw(t,m,e,open,look)}</g></g>`;
}

const ELDER_OPTIONS = {
  skin: ['#f2c9a4','#e7b791','#e0a679','#b57a55','#8d5a3b','#5e3a24'],
  hair: ['#f4f4f2','#bdbdb8','#8a8a84','#5a4632','#2b1a12'],
  hairStyle: ['tufts','short','wild','wildsides','long','none'],
  beard: ['full','long','stubble','goatee','none'],
  stache: [0, 70, 85, 100],
  glasses: ['none','round','half'],
  hat: ['none','captain','straw','flatcap','wizard'],
  extra: ['none','loupe','goggles','headset','monocle'],
  clothes: ['apron','cardigan','labcoat','sweater','flightsuit','peacoat'],
};
const CLOTHES = { apron: () => APRON, cardigan: () => CARDIGAN, labcoat: () => LABCOAT, sweater: () => SWEATER.replace(/\s*<rect x="70"[\s\S]*<\/text>/, ''), flightsuit: () => FLIGHTSUIT, peacoat: () => PEACOAT };
const EXTRAS = { loupe: () => LOUPE, goggles: () => GOGGLES('#5a3a1a','#7fd3ff'), headset: () => HEADSET, monocle: () => MONOCLE };
const darker = (hex, k) => { const n = parseInt(hex.slice(1),16), f = (v) => Math.round(v*(1-k)); return '#' + [n>>16,(n>>8)&255,n&255].map(v=>f(v).toString(16).padStart(2,'0')).join(''); };
function makeElder(p){
  return elder({ name:p.name, style:p.style || 'Elder template', bg:p.bg || ['#e9e4da','#b9ad97'], seed:p.seed || 139,
    skin:p.skin, skinDark:darker(p.skin, 0.25), ink:'#3e2718', hair:p.hair, iris:p.iris || '#4a6a8a',
    hairStyle:p.hairStyle, beard:p.beard === 'none' ? null : p.beard, stache:p.stache, bushy:true,
    glasses:p.glasses === 'none' ? null : p.glasses, hat:p.hat === 'none' ? null : p.hat,
    clothes:CLOTHES[p.clothes](), extra:p.extra === 'none' ? null : EXTRAS[p.extra]() });
}
const ELDER_BASE = { name:'Elder', template:'elder', skin:'#e7b791', hair:'#bdbdb8', hairStyle:'short', beard:'none', stache:0, glasses:'none', hat:'none', extra:'none', clothes:'sweater', seed:139, bg:['#e6e6e2','#b9b9b2'] };
const TOM = { ...ELDER_BASE, name:'Tinker Tom', style:'Workbench tinkerer', hairStyle:'tufts', beard:'full', stache:85, extra:'loupe', clothes:'apron', bg:['#e9e4da','#b9ad97'], locked:true };

const ROVER_OPTIONS = {
  caseCol: ['#ffffff','#c9efe0','#ffd7a8','#cfd8ff','#3a3a46','#f1e4c6'],
  face: ['#b48cff','#2fd6b0','#ffb84d','#3aa8ff','#ff6f91','#9dffb0'],
  eyes: ['round','tall','square'],
  ears: ['#ffb84d','#ff6f91','#3aa8ff','none'],
  base: ['treads','wheels','legs','hover'],
};
function makeRover(p){
  const c = p.face, ink = '#4b4f63';
  return { name:p.name, style:p.style || 'Rover template', bg:p.bg || ['#e9e4f7','#b6a9e6'], seed:p.seed || 217, dark:p.dark,
    draw(t,m,e,open,look){
      const ew = p.eyes === 'tall' ? 48 : 62, eh = p.eyes === 'tall' ? 84 : p.eyes === 'square' ? 62 : 72;
      return `<defs><linearGradient id="rv${p.seed}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${p.caseCol}"/><stop offset="1" stop-color="${darker(p.caseCol, 0.16)}"/></linearGradient>
        <clipPath id="rvc${p.seed}"><rect x="-175" y="-140" width="350" height="250" rx="40"/></clipPath></defs>
        <rect x="-215" y="-180" width="430" height="330" rx="70" fill="url(#rv${p.seed})" stroke="${ink}" stroke-width="7"/>
        <rect x="-175" y="-140" width="350" height="250" rx="40" fill="#120a24"/>
        <g clip-path="url(#rvc${p.seed})"><g transform="translate(0,-25)">${sigFace(c,look,open,m,e,{ex:70,round:p.eyes !== 'square',ew,eh,brows:true})}</g>${scan(-175,-140,350,250,12)}</g>${glass(-160,-125,300)}
        <circle cx="0" cy="-160" r="8" fill="${ink}"/>
        ${p.ears === 'none' ? '' : `<rect x="-235" y="-60" width="22" height="90" rx="10" fill="${p.ears}" stroke="${ink}" stroke-width="5"/><rect x="213" y="-60" width="22" height="90" rx="10" fill="${p.ears}" stroke="${ink}" stroke-width="5"/>`}`;
    },
    body(t,e){
      const neck = `<rect x="-18" y="150" width="36" height="50" fill="${ink}"/><rect x="-150" y="195" width="300" height="80" rx="24" fill="${p.caseCol}" stroke="${ink}" stroke-width="7"/>`;
      if (p.base === 'wheels') return neck + `<circle cx="-100" cy="300" r="36" fill="#2e3142"/><circle cx="100" cy="300" r="36" fill="#2e3142"/><circle cx="-100" cy="300" r="12" fill="${p.caseCol}"/><circle cx="100" cy="300" r="12" fill="${p.caseCol}"/>`;
      if (p.base === 'legs') return neck + `<path d="M-80,275 L-90,335 M80,275 L90,335" stroke="${ink}" stroke-width="16" stroke-linecap="round"/><ellipse cx="-95" cy="338" rx="34" ry="12" fill="${ink}"/><ellipse cx="95" cy="338" rx="34" ry="12" fill="${ink}"/>`;
      if (p.base === 'hover') return neck + `<ellipse cx="0" cy="310" rx="${70+e*30}" ry="16" fill="${c}" opacity="0.45"/>`;
      return neck + `<rect x="-190" y="270" width="380" height="70" rx="35" fill="#2e3142" stroke="#14161f" stroke-width="6"/>${[...Array(10)].map((_,i)=>`<rect x="${-180+i*40}" y="278" width="20" height="54" rx="6" fill="${ink}"/>`).join('')}`;
    } };
}
const ROVER_BASE = { name:'Rover', template:'rover', caseCol:'#ffffff', face:'#9dffb0', eyes:'round', ears:'none', base:'wheels', seed:301, bg:['#e6e9ee','#b8c0cc'] };
const SCOUT = { ...ROVER_BASE, name:'Scout', style:'Phone-face rover', caseCol:'#ffffff', face:'#b48cff', ears:'#ffb84d', base:'treads', seed:217, bg:['#e9e4f7','#b6a9e6'], locked:true };

const makeChar = (p) => p.template === 'elder' ? makeElder(p) : makeRover(p);
