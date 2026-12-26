"""Builds interactive.html: the controls layouts (A inline, B folded, C sheet) on the chosen card
B, and the Tasks layouts (A section, B tab, C running-now card), every control live. One phone
shows at a time, picked at the top, so it works on a phone. Self-contained: tokens and chrome are
inlined. Every detail is made up."""

from pathlib import Path

import gen  # the static mock's CSS, map and chat chrome (importing it rebuilds mock.html)

HERE = Path(__file__).parent

PLANES = [
    # tail, x, y, heading, colour, nm, alt ft
    ("N100DZ", 192, 112, 249, "#ff6b6b", 12.0, 7200),
    ("XSN82", 232, 52, 341, "#7fb2ff", 20.8, 15700),
    ("N615AJ", 282, 92, 142, "#7fb2ff", 23.3, 7650),
    ("UAL39", 300, 64, 313, "#7fb2ff", 24.4, 28325),
    ("N4637G", 296, 196, 99, "#e3b05a", 27.6, 4000),
    ("N5353H", 330, 150, 60, "#e3b05a", 41.0, 1900),
]


def map_svg() -> str:
    coast = "M120,0 C128,40 112,70 122,100 C134,130 150,150 144,180 C138,205 160,222 196,232 C240,244 300,238 362,250"
    planes = "".join(
        f'<g class="pl" data-nm="{nm}" data-alt="{alt}" data-zone="{1 if t == "N100DZ" else 0}">'
        f'<g transform="translate({x},{y}) rotate({h})"><path d="{gen.PLANE}" fill="{c}"/></g>'
        f'<text x="{x + 12}" y="{y + 4}" fill="{c}" font-size="11" font-family="system-ui" font-weight="600">{t}</text></g>'
        for t, x, y, h, c, nm, alt in PLANES
    )
    return (
        '<svg viewBox="0 0 362 250" xmlns="http://www.w3.org/2000/svg">'
        '<rect width="362" height="250" fill="#0d1620"/>'
        f'<path d="{coast} L362,0 Z" fill="#16202a"/><path d="{coast}" fill="none" stroke="#6f8aa6" stroke-width="1.4"/>'
        '<path d="M150,150 L104,170 L96,206 L132,214 Z" fill="rgba(220,80,80,.22)" stroke="#d65a5a"/>'
        '<circle class="ring" cx="150" cy="150" r="120" fill="rgba(127,167,201,.06)" stroke="#7fa7c9" stroke-dasharray="4 4"/>'
        '<text class="ringt" x="150" y="24" fill="#7fa7c9" font-size="10" text-anchor="middle" font-family="system-ui">30 nm</text>'
        '<circle cx="150" cy="150" r="4" fill="#f0c040"/>'
        '<text x="158" y="146" fill="#f0c040" font-size="10" font-family="system-ui" font-weight="600">SLC-4E</text>'
        f"{planes}"
        '<rect width="362" height="20" fill="rgba(0,0,0,.5)"/>'
        '<text class="mt" x="8" y="14" fill="#dfe3e8" font-size="10.5" font-family="system-ui" font-weight="600">Vandenberg airspace · 3:23 PM</text>'
        "</svg>"
    )


def card(extra: str = "", chip: str = '<button class="chipov js-refresh">↻ <span class="js-time">3:23 PM</span></button>') -> str:
    return f'<div class="rcard"><div class="rimg">{map_svg()}{chip}</div>{extra}</div>'


def controls() -> str:
    return (
        '<div class="ctl">'
        '<div class="crow"><span class="clab">Radius</span><span class="step">'
        '<button class="js-minus" aria-label="Smaller radius">−</button><span class="v js-rad">30 nm</span>'
        '<button class="js-plus" aria-label="Larger radius">＋</button></span></div>'
        '<div class="crow"><span class="clab">Show</span><span class="segs js-show">'
        '<button class="on" data-v="all">All</button><button data-v="low">Low only</button><button data-v="zone">In zone</button></span></div>'
        '<div class="crow"><span class="clab">Labels</span><button class="sw on js-sw" aria-label="Labels"></button></div>'
        '<div class="cbtns"><button class="rbtn go js-refresh">↻ Refresh</button><button class="rbtn ask js-ask">Ask Dave</button></div>'
        "</div>"
    )


def status() -> str:
    return '<p class="wline js-status">Tap anything. In 30 nm: <b class="js-count">5</b> · closest <b>N100DZ 12.0 nm</b></p>'


def ask_sheet() -> str:
    return (
        '<div class="scrim js-askscrim" hidden></div><div class="sheet js-asksheet" hidden><div class="grab"></div>'
        '<div class="fht">Send this to Dave?</div>'
        '<p class="fb">Written when the widget was saved, filled with your settings:</p>'
        '<div class="urls js-askmsg"></div>'
        '<div class="btnrow"><button class="rbtn js-askno">Cancel</button><button class="rbtn go js-askyes">Send</button></div></div>'
    )


def chat(inner: str, sheet: str = "") -> str:
    return (
        f'{gen.chat_top()}<div class="chat"><div class="msg">Add a radius control and a button to ask you about the closest one</div>'
        f'<div class="reply">Added: a radius, what to show, labels on or off, and an Ask Dave button.</div>{inner}</div>'
        f"{gen.omni()}{sheet}{ask_sheet()}"
    )


def ctl_a() -> str:
    return chat(card(controls()) + status())


def ctl_b() -> str:
    return chat(
        card('<button class="drawer js-drawer"><span>Controls · <span class="js-sum">30 nm · All</span></span><span class="chev2">⌄</span></button>'
             f'<div class="js-drawerbody" hidden>{controls()}</div>')
        + status()
    )


def ctl_c() -> str:
    chip = (
        '<button class="chipov js-refresh">↻ <span class="js-time">3:23 PM</span></button>'
        '<button class="chipov left js-open">⚙ Controls</button>'
    )
    sheet = (
        '<div class="scrim js-scrim" hidden></div><div class="sheet js-sheet" hidden><div class="grab"></div>'
        f'<div class="fht">Airspace sweep</div>{controls()}</div>'
    )
    return chat(card(chip=chip) + status(), sheet)


WATCHES = [
    ("Airspace sweep", "N100dz Flight Tracking SpaceX…", "Every 2 min · until 6:15 PM", "1 push · 1 wake today", "amb", 62, ""),
    ("Creek gauge", "Storm prep", "Every 15 min · until Mon 9 AM", "waterdata.usgs.gov answered 404", "rose", 20, "rose"),
]


def wrows(detail: bool = True, expandable: bool = False) -> str:
    out = ""
    for name, chatn, line, stat, tone, pct, dot in WATCHES:
        more = f'<div class="stats"><span class="ust {tone}">{stat}</span></div><div class="wbar"><i style="width:{pct}%"></i></div>'
        body = more if detail else f'<div class="js-more" hidden>{more}<div class="btnrow" style="padding:8px 0 0"><button class="rbtn sm danger js-stop">Stop</button></div></div>'
        stop = '<button class="rbtn sm danger js-stop">Stop</button>' if detail else ""
        out += (
            f'<div class="wrow js-wrow{" js-exp" if expandable else ""}"><div class="wmain">'
            f'<div class="wt"><span class="ldot {dot}"></span>{name}</div><div class="ws">{chatn}</div>'
            f'<div class="ws js-line" data-line="{line}">{line}</div>{body}</div>'
            f'<div class="wside"><button class="sw on js-pause" aria-label="Pause {name}"></button>{stop}</div></div>'
        )
    return out


UPCOMING = (
    '<div class="card"><div class="urow"><div class="date soon"><span class="d1">Today</span><span class="d2">6:00</span></div>'
    '<div class="um"><span class="ut">Check the launch result</span><span class="us">N100dz Flight Tracking SpaceX…</span></div></div>'
    '<div class="urow"><div class="date"><span class="d1">Sun</span><span class="d2">9:00</span></div>'
    '<div class="um"><span class="ut">Swim sign-ups open</span><span class="us">Tamsin swim</span></div></div></div>'
)
DAILY = (
    '<div class="card"><div class="thead"><span class="tdot"></span><div class="tmain"><span class="tname">Morning brief</span>'
    '<span class="twhen">7:00 AM <span class="ag jerv">jerv</span></span></div><span class="sw on"></span></div></div>'
)


def top(chips: str) -> str:
    return f'<div class="rbar"><span class="ib">‹</span><span class="rtitle">Tasks</span><span class="ib">＋</span></div><div class="chips js-chips">{chips}</div>'


def tasks_a() -> str:
    return (
        top('<button class="tchip on" data-f="all">All</button><button class="tchip" data-f="watch">Watching <span class="n">2</span></button>'
            '<button class="tchip up" data-f="up">Upcoming <span class="n">2</span></button><button class="tchip" data-f="daily">Daily</button>')
        + '<div class="body"><section data-g="watch"><div class="ghdr"><p class="gname">Watching</p><span class="gcount">2 of 10</span></div>'
        f'<div class="card">{wrows()}</div></section>'
        f'<section data-g="up"><div class="ghdr"><p class="gname">Upcoming</p></div>{UPCOMING}</section>'
        f'<section data-g="daily"><div class="ghdr"><p class="gname">Daily</p></div>{DAILY}</section></div>'
    )


def tasks_b() -> str:
    return (
        top('<span class="tchip on">All</span><span class="tchip">Daily</span>')
        + '<div class="seg js-tabs"><button data-t="st">Standing</button><button data-t="up">Upcoming</button><button class="on" data-t="wa">Watching 2</button></div>'
        f'<div class="body"><div data-p="st" hidden><div style="height:12px"></div>{DAILY}</div>'
        f'<div data-p="up" hidden><div style="height:12px"></div>{UPCOMING}</div>'
        f'<div data-p="wa"><div class="card" style="margin-top:12px">{wrows()}</div>'
        '<p class="fn" style="padding:4px">Paused and ended watches stay here for a day.</p>'
        '<div class="card"><div class="wrow"><div class="wmain"><div class="wt"><span class="ldot grey"></span>Tide card refresh</div>'
        '<div class="ws">Beach Sunday · ended 11:00 AM · 0 pushes</div></div><button class="rbtn sm ghost js-again">Again</button></div></div></div></div>'
    )


def tasks_c() -> str:
    return (
        top('<span class="tchip on">All</span><span class="tchip up">Upcoming <span class="n">2</span></span><span class="tchip">Daily</span>')
        + '<div class="body"><div class="card run">'
        '<div class="uhead"><span class="ldot"></span><span class="uchat">Running now · <span class="js-nrun">2</span> watches</span><span class="gright">tap a row</span></div>'
        f'{wrows(detail=False, expandable=True)}</div>'
        f'<div class="ghdr"><p class="gname">Upcoming</p></div>{UPCOMING}<div class="ghdr"><p class="gname">Daily</p></div>{DAILY}</div>'
    )


SCREENS = [
    ("ctl-a", "Controls A", "Inline: inputs and buttons always under the card.", ctl_a),
    ("ctl-b", "Controls B", "Folded: a Controls row opens them; it names the current values.", ctl_b),
    ("ctl-c", "Controls C", "Sheet: a Controls chip on the picture opens a bottom sheet.", ctl_c),
    ("tasks-a", "Tasks A", "A Watching section above Upcoming; the chips filter.", tasks_a),
    ("tasks-b", "Tasks B", "Watching as its own tab.", tasks_b),
    ("tasks-c", "Tasks C", "One Running now card; tap a row for detail.", tasks_c),
]

EXTRA = """
html,body{background:#05070a}
body{width:auto;padding:12px 10px 40px;font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--text)}
button{font:inherit;color:inherit;cursor:pointer}
button:focus-visible{outline:2px solid var(--steel);outline-offset:2px}
h1{font-size:20px;margin:4px 4px 2px;color:#e6e7e9}
.sub0{color:#8a8e96;font-size:13px;margin:0 4px 12px}
.pick{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin:0 auto 6px;max-width:390px}
.pick button{min-height:44px;border-radius:12px;border:1px solid #26282c;background:#17181b;color:#9a9da3;font-size:14px;font-weight:500}
.pick button.on{background:rgba(127,167,201,.13);border-color:#7fa7c9;color:#a9c7e0;font-weight:600}
.cap2{max-width:390px;margin:8px auto 10px;color:#8a8e96;font-size:13px;min-height:36px}
.phone{margin:0 auto;width:100%;max-width:390px}
.phone[hidden]{display:none}
.chipov{border:1px solid rgba(255,255,255,.14);cursor:pointer;min-height:44px}
.chipov.left{right:auto;left:10px}
.chipov.spin{opacity:.6}
.step button,.segs button{border:0;background:transparent;min-width:44px;height:44px}
.step,.segs{height:44px}
.step span{height:44px}
.segs button+button{border-left:1px solid var(--border)}
.segs button.on{background:var(--steel-tint);color:var(--steel-text);font-weight:600}
.segs button{padding:0 11px;font-size:13px;color:var(--text-2)}
.sw{border:1px solid var(--border);padding:0}
.drawer{width:100%;background:transparent;border:0;border-top:1px solid var(--border)}
.drawer.open .chev2{transform:rotate(180deg)}
.chev2{display:inline-block;transition:transform .15s}
.sheet{z-index:3}.scrim{z-index:2}
.sheet .ctl{border-top:0;padding:8px 0 0}
.wline{padding:0 4px;margin:0}
.wside{display:flex;flex-direction:column;align-items:flex-end;gap:8px}
.js-exp{cursor:pointer}
.seg button{border:0;background:transparent;height:44px;color:var(--text-2)}
.seg button+button{border-left:1px solid var(--border)}
.seg button.on{background:var(--steel-tint);color:var(--steel-text);font-weight:600}
.tchip{cursor:pointer}
.toast2{position:absolute;left:50%;bottom:96px;transform:translateX(-50%);background:var(--surface-2);border:1px solid var(--border);border-radius:999px;padding:9px 14px;font-size:13px;white-space:nowrap;z-index:4;box-shadow:var(--shadow-card)}
.pl{transition:opacity .2s}.pl.off{opacity:.08}
.nolabels .pl text{display:none}
.card.run{margin-top:14px;border-color:color-mix(in srgb,var(--steel) 45%,var(--border))}
.wrow.paused .wt{color:var(--text-3)}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
"""

JS = r"""
{
const $$=(r,s)=>[...r.querySelectorAll(s)];
const pick=document.querySelector('.pick'), cap=document.querySelector('.cap2');
function show(id){
  for(const b of $$(pick,'button')) b.classList.toggle('on',b.dataset.id===id);
  for(const p of $$(document,'.phone')) p.hidden=p.id!==id;
  cap.textContent=pick.querySelector(`[data-id="${id}"]`).dataset.cap;
  try{localStorage.setItem('widgets-mock',id)}catch(e){}
}
pick.addEventListener('click',e=>{const b=e.target.closest('button');if(b)show(b.dataset.id)});
let start='ctl-a';try{start=localStorage.getItem('widgets-mock')||start}catch(e){}
show(document.getElementById(start)?start:'ctl-a');

function toast(phone,text){
  const t=document.createElement('div');t.className='toast2';t.textContent=text;phone.appendChild(t);
  setTimeout(()=>t.remove(),1800);
}
let clock=23;
function stamp(){clock+=1;return `3:${String(clock).padStart(2,'0')} PM`}

for(const ph of $$(document,'.phone[id^="ctl"]')){
  const st={r:30,show:'all',labels:true};
  const svg=ph.querySelector('svg');
  function draw(){
    const ring=svg.querySelector('.ring'), rt=svg.querySelector('.ringt');
    ring.setAttribute('r',st.r*4); rt.textContent=st.r+' nm'; rt.setAttribute('y',150-st.r*4+12);
    let n=0;
    for(const p of $$(svg,'.pl')){
      const inside=+p.dataset.nm<=st.r, low=+p.dataset.alt<8000, zone=p.dataset.zone==='1';
      const keep=inside&&(st.show==='all'||(st.show==='low'&&low)||(st.show==='zone'&&zone));
      p.classList.toggle('off',!keep); if(keep)n++;
    }
    svg.classList.toggle('nolabels',!st.labels);
    for(const e of $$(ph,'.js-rad')) e.textContent=st.r+' nm';
    for(const e of $$(ph,'.js-count')) e.textContent=n;
    const names={all:'All',low:'Low only',zone:'In zone'};
    for(const e of $$(ph,'.js-sum')) e.textContent=`${st.r} nm · ${names[st.show]}`;
    for(const g of $$(ph,'.js-show')) for(const b of $$(g,'button')) b.classList.toggle('on',b.dataset.v===st.show);
    for(const s of $$(ph,'.js-sw')) s.classList.toggle('on',st.labels);
  }
  function refresh(){
    const t=stamp();
    for(const c of $$(ph,'.chipov.js-refresh')) c.classList.add('spin');
    setTimeout(()=>{
      for(const c of $$(ph,'.chipov.js-refresh')) c.classList.remove('spin');
      for(const e of $$(ph,'.js-time')) e.textContent=t;
      svg.querySelector('.mt').textContent='Vandenberg airspace · '+t;
      toast(ph,'Ran the widget · no Dave turn');
    },450);
  }
  ph.addEventListener('click',e=>{
    const b=e.target.closest('button'); if(!b) return;
    if(b.matches('.js-minus')){st.r=Math.max(10,st.r-5);draw();}
    else if(b.matches('.js-plus')){st.r=Math.min(60,st.r+5);draw();}
    else if(b.closest('.js-show')){st.show=b.dataset.v;draw();}
    else if(b.matches('.js-sw')){st.labels=!st.labels;draw();}
    else if(b.matches('.js-refresh')) refresh();
    else if(b.matches('.js-drawer')){const body=ph.querySelector('.js-drawerbody');body.hidden=!body.hidden;b.classList.toggle('open',!body.hidden);}
    else if(b.matches('.js-open')){ph.querySelector('.js-sheet').hidden=false;ph.querySelector('.js-scrim').hidden=false;}
    else if(b.matches('.js-ask')){
      ph.querySelector('.js-askmsg').textContent=`Tell me about the closest plane inside ${st.r} nm of SLC-4E, showing ${st.show==='all'?'everything':st.show==='low'?'low traffic only':'the danger area only'}.`;
      ph.querySelector('.js-asksheet').hidden=false;ph.querySelector('.js-askscrim').hidden=false;
    }
    else if(b.matches('.js-askno')){ph.querySelector('.js-asksheet').hidden=true;ph.querySelector('.js-askscrim').hidden=true;}
    else if(b.matches('.js-askyes')){ph.querySelector('.js-asksheet').hidden=true;ph.querySelector('.js-askscrim').hidden=true;toast(ph,'Sent to Dave as your message');}
  });
  for(const s of $$(ph,'.js-scrim')) s.addEventListener('click',()=>{ph.querySelector('.js-sheet').hidden=true;s.hidden=true;});
  for(const s of $$(ph,'.js-askscrim')) s.addEventListener('click',()=>{ph.querySelector('.js-asksheet').hidden=true;s.hidden=true;});
  draw();
}

for(const ph of $$(document,'.phone[id^="tasks"]')){
  ph.addEventListener('click',e=>{
    const b=e.target.closest('button');
    const row=e.target.closest('.js-wrow');
    if(b&&b.matches('.js-pause')){
      b.classList.toggle('on'); const on=b.classList.contains('on');
      row.classList.toggle('paused',!on);
      const line=row.querySelector('.js-line'); line.textContent=on?line.dataset.line:'Paused · tap the switch to resume';
      const dot=row.querySelector('.ldot'); dot.classList.toggle('grey',!on);
      const n=ph.querySelector('.js-nrun'); if(n) n.textContent=$$(ph,'.js-pause.on').length;
      toast(ph,on?'Watch resumed':'Watch paused');
    } else if(b&&b.matches('.js-stop')){
      if(b.dataset.armed){row.remove();toast(ph,'Watch stopped');const n=ph.querySelector('.js-nrun');if(n)n.textContent=$$(ph,'.js-pause.on').length;}
      else{b.dataset.armed='1';b.textContent='Tap again to stop';setTimeout(()=>{if(b.isConnected){delete b.dataset.armed;b.textContent='Stop'}},2500);}
    } else if(b&&b.matches('.js-again')){toast(ph,'Dave will ask before starting it again');}
    else if(b&&b.closest('.js-chips')&&b.dataset.f){
      for(const c of $$(ph,'.js-chips button')) c.classList.toggle('on',c===b);
      for(const s of $$(ph,'section[data-g]')) s.hidden=!(b.dataset.f==='all'||s.dataset.g===b.dataset.f);
    } else if(b&&b.closest('.js-tabs')){
      for(const c of $$(ph,'.js-tabs button')) c.classList.toggle('on',c===b);
      for(const p of $$(ph,'[data-p]')) p.hidden=p.dataset.p!==b.dataset.t;
    } else if(!b&&row&&row.matches('.js-exp')){
      const m=row.querySelector('.js-more'); if(m) m.hidden=!m.hidden;
    }
  });
}
}
"""


def page() -> str:
    tokens = (HERE / "tokens.css").read_text()
    picks = "".join(f'<button data-id="{i}" data-cap="{c}">{label}</button>' for i, label, c, _ in SCREENS)
    phones = "".join(f'<div class="phone" id="{i}" hidden>{fn()}</div>' for i, _l, _c, fn in SCREENS)
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Widget controls and Tasks</title>'
        '<meta name="claude:search" content="A clickable phone mock-up of controls on a chat widget card and of a Watching list on a Tasks page. '
        'Switch between three layouts of each, then press the stepper, choices, switches, refresh and ask buttons, pause or stop watches. '
        'Dark app styling with an airspace map card.">'
        f"<style>{tokens}{gen.CSS}{gen.EXTRA}{EXTRA}</style></head><body>"
        '<h1>Widget controls and Tasks</h1><p class="sub0">Pick a layout, then tap around. Made-up data.</p>'
        f'<div class="pick">{picks}</div><p class="cap2"></p>{phones}<script>{JS}</script></body></html>'
    )


(HERE / "interactive.html").write_text(page())
