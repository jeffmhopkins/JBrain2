"""Builds tasks-tab.html: three layouts for the chat panel's Tasks tab (WIDGETS_PLAN.md W4), beside
Artifacts, Settings and Sub agents, every control live. One phone at a time, picked at the top.
Self-contained; reuses gen.py's chrome and gen_interactive.py's map. Every detail is made up."""

from pathlib import Path

import gen
import gen_interactive as gi

HERE = Path(__file__).parent

THUMB = gi.map_svg()


def tabs(n_art: int = 8) -> str:
    return (
        '<div class="ptop"><span class="back">‹</span><span class="ttl">N100dz Flight Tracking SpaceX…</span><span class="sub">Research</span></div>'
        '<div class="tabs4"><span>Artifacts <i>8</i></span><span>Settings</span><span>Sub agents</span>'
        '<span class="on">Tasks <i>4</i></span></div>'
    )


def watch_row(name: str, line: str, stat: str, tone: str, pct: int, dot: str = "") -> str:
    return (
        f'<div class="wrow js-wrow"><div class="wmain"><div class="wt"><span class="ldot {dot}"></span>{name}</div>'
        f'<div class="ws js-line" data-line="{line}">{line}</div>'
        f'<div class="stats"><span class="ust {tone}">{stat}</span></div><div class="wbar"><i style="width:{pct}%"></i></div></div>'
        '<div class="wside"><button class="sw on js-pause" aria-label="Pause"></button><button class="rbtn sm danger js-stop">Stop</button></div></div>'
    )


AIR = watch_row("Airspace sweep", "Every 2 min · until 6:15 PM · ran 3:47 PM", "1 push · 1 wake today", "amb", 62)
UP = (
    '<div class="urow"><div class="date soon"><span class="d1">Today</span><span class="d2">6:00</span></div>'
    '<div class="um"><span class="ut">Check the launch result</span><span class="us">One Dave turn in this chat</span></div>'
    '<button class="rbtn sm ghost js-cancel">Cancel</button></div>'
    '<div class="urow"><div class="date"><span class="d1">Sun</span><span class="d2">9:00</span></div>'
    '<div class="um"><span class="ut">Backup launch window</span><span class="us">Repeats · 2 of 3 left</span></div>'
    '<button class="rbtn sm ghost js-cancel">Cancel</button></div>'
)


def widget_row(name: str, sub: str, watched: bool) -> str:
    btn = '<button class="rbtn sm go js-run">↻ Run</button>'
    w = '' if watched else '<button class="rbtn sm ghost js-watch">Watch…</button>'
    return (
        f'<div class="wrow"><div class="thumb">{THUMB}</div><div class="wmain"><div class="wt">{name}</div>'
        f'<div class="ws js-ran">{sub}</div></div><div class="wside">{btn}{w}</div></div>'
    )


def tab_a() -> str:
    return (
        tabs()
        + '<div class="body">'
        '<div class="ghdr"><p class="gname">Watching</p><span class="gcount">1</span></div>'
        f'<div class="card">{AIR}</div>'
        '<div class="ghdr"><p class="gname">Upcoming</p><span class="gcount">2</span></div>'
        f'<div class="card">{UP}</div>'
        '<div class="ghdr"><p class="gname">Widgets</p><span class="gcount">2 of 5</span></div>'
        '<div class="card">'
        + widget_row("Airspace sweep", "Data as of 3:47 PM · watched", True)
        + widget_row("Launch countdown", "Data as of 3:12 PM", False)
        + '</div><p class="fn" style="padding:6px 4px">Everything this chat runs on its own. The Tasks page lists watches from every chat.</p></div>'
    )


def tab_b() -> str:
    def wcard(name: str, sub: str, watch: str, extra: str) -> str:
        return (
            f'<div class="card wcard"><div class="wimg">{THUMB}<button class="chipov js-run">↻ <span class="js-time">{sub}</span></button></div>'
            f'<div class="wbody"><div class="wt">{name}</div>{watch}{extra}</div></div>'
        )
    air_w = (
        '<div class="wrow js-wrow" style="padding:8px 0 0;border:0"><div class="wmain">'
        '<div class="ws js-line" data-line="Watching every 2 min · until 6:15 PM">Watching every 2 min · until 6:15 PM</div>'
        '<div class="stats"><span class="ust amb">1 push · 1 wake today</span></div></div>'
        '<div class="wside"><button class="sw on js-pause" aria-label="Pause"></button></div></div>'
    )
    cd_w = '<div class="ws" style="margin-top:6px">Not watched</div><div class="btnrow" style="padding:8px 0 0"><button class="rbtn sm ghost js-watch">Watch…</button></div>'
    return (
        tabs()
        + '<div class="body">'
        + wcard("Airspace sweep", "3:47 PM", air_w, "")
        + wcard("Launch countdown", "3:12 PM", cd_w, "")
        + '<div class="ghdr"><p class="gname">Upcoming</p><span class="gcount">2</span></div>'
        f'<div class="card">{UP}</div></div>'
    )


def tab_c() -> str:
    items = [
        ("now", "3:49", "Airspace sweep checks", "every 2 min until 6:15 PM", "live"),
        ("", "3:47", "Pushed: N100DZ 4.1 nm from the pad", "and woke Dave", "amb"),
        ("", "3:35", "Pushed: N100DZ 9.6 nm from the pad", "", "amb"),
        ("next", "6:00", "Check the launch result", "one Dave turn", "up"),
        ("next", "6:15", "Airspace watch ends", "launch + 1 hour", "grey"),
        ("next", "Sun 9:00", "Backup launch window", "repeats · 2 of 3 left", "up"),
    ]
    rows = ""
    for kind, t, title, sub, tone in items:
        dot = {"live": "ldot", "amb": "ldot amb", "up": "ldot amb", "grey": "ldot grey"}[tone]
        rows += (
            f'<div class="tl {kind}"><span class="tlt">{t}</span><span class="{dot}"></span>'
            f'<div class="um"><span class="ut">{title}</span><span class="us">{sub}</span></div></div>'
        )
    return (
        tabs()
        + '<div class="body"><div class="nowbar"><span class="ldot"></span><span><b>1 watch running</b> · next check 3:49</span>'
        '<button class="rbtn sm ghost js-pauseall">Pause all</button></div>'
        f'<div class="card tlcard">{rows}</div>'
        '<div class="ghdr"><p class="gname">Widgets</p></div>'
        '<div class="card">'
        + widget_row("Airspace sweep", "Data as of 3:47 PM · watched", True)
        + widget_row("Launch countdown", "Data as of 3:12 PM", False)
        + "</div></div>"
    )


SCREENS = [
    ("tab-a", "Tasks tab A", "Grouped: Watching, Upcoming, then this chat's widgets with Run.", tab_a),
    ("tab-b", "Tasks tab B", "By widget: each widget's picture with its watch under it, then Upcoming.", tab_b),
    ("tab-c", "Tasks tab C", "Now and next: one timeline of checks, pushes and what's coming.", tab_c),
]

EXTRA = """
.ptop{display:flex;align-items:center;gap:10px;padding:14px 14px 8px;flex:none}
.tabs4{display:grid;grid-template-columns:1.15fr 1fr 1.15fr .9fr;margin:4px 12px 4px;border:1px solid var(--border);border-radius:14px;overflow:hidden;flex:none}
.tabs4 span{height:42px;display:flex;align-items:center;justify-content:center;gap:4px;font-size:13.5px;color:var(--text-2);white-space:nowrap}
.tabs4 span+span{border-left:1px solid var(--border)}
.tabs4 span.on{background:var(--steel-tint);color:var(--text);font-weight:600}
.tabs4 i{font-style:normal;font-size:11px;color:var(--text-3)}
.tabs4 span.on i{color:var(--steel-text)}
.thumb{width:64px;height:44px;border-radius:8px;overflow:hidden;flex:none;line-height:0}
.thumb svg{width:100%;height:100%}
.wcard .wimg{position:relative;line-height:0}.wcard .wimg svg{width:100%;height:auto}
.wcard .wbody{padding:10px 12px 12px}
.tl{display:grid;grid-template-columns:62px 10px 1fr;gap:10px;align-items:center;padding:10px 12px;border-top:1px solid var(--border)}
.tl:first-child{border-top:0}
.tlt{font-size:13px;color:var(--text-3);font-variant-numeric:tabular-nums;text-align:right}
.tl.now .tlt{color:var(--ok-text);font-weight:600}
.tl.next .ut{color:var(--text-2)}
.nowbar{display:flex;align-items:center;gap:9px;margin:14px 0 10px;padding:8px 8px 8px 12px;border-radius:12px;background:var(--surface);border:1px solid var(--border);font-size:13.5px}
.nowbar span:nth-child(2){flex:1}
.urow{padding-right:10px}
"""

JS = r"""
{
const $$=(r,s)=>[...r.querySelectorAll(s)];
const pick=document.querySelector('.pick'),cap=document.querySelector('.cap2');
function show(id){for(const b of $$(pick,'button'))b.classList.toggle('on',b.dataset.id===id);
for(const p of $$(document,'.phone'))p.hidden=p.id!==id;cap.textContent=pick.querySelector(`[data-id="${id}"]`).dataset.cap;}
pick.addEventListener('click',e=>{const b=e.target.closest('button');if(b)show(b.dataset.id)});show('tab-a');
function toast(ph,t){const d=document.createElement('div');d.className='toast2';d.textContent=t;ph.appendChild(d);setTimeout(()=>d.remove(),1800)}
let m=47;const stamp=()=>`3:${String(++m).padStart(2,'0')} PM`;
for(const ph of $$(document,'.phone')){
 ph.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const row=b.closest('.wrow,.urow');
  if(b.matches('.js-pause')){b.classList.toggle('on');const on=b.classList.contains('on');const r=b.closest('.js-wrow');
   const l=r.querySelector('.js-line');l.textContent=on?l.dataset.line:'Paused · tap the switch to resume';
   const d=r.querySelector('.ldot');if(d)d.classList.toggle('grey',!on);toast(ph,on?'Watch resumed':'Watch paused');}
  else if(b.matches('.js-stop')){if(b.dataset.a){row.remove();toast(ph,'Watch stopped')}else{b.dataset.a=1;b.textContent='Tap again';setTimeout(()=>{if(b.isConnected){delete b.dataset.a;b.textContent='Stop'}},2500)}}
  else if(b.matches('.js-cancel')){if(b.dataset.a){row.remove();toast(ph,'Future task canceled')}else{b.dataset.a=1;b.textContent='Tap again';setTimeout(()=>{if(b.isConnected){delete b.dataset.a;b.textContent='Cancel'}},2500)}}
  else if(b.matches('.js-run')){const t=stamp();const r=b.closest('.wrow,.card');const s=r.querySelector('.js-ran,.js-time');
   if(s)s.textContent=s.classList.contains('js-time')?t:`Data as of ${t}`;toast(ph,'Ran the widget · no Dave turn')}
  else if(b.matches('.js-watch')){toast(ph,'Asks Dave to set a watch, with a card for you')}
  else if(b.matches('.js-pauseall')){const on=b.textContent==='Pause all';b.textContent=on?'Resume all':'Pause all';toast(ph,on?'All watches in this chat paused':'Watches resumed')}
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
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Chat Tasks tab</title>'
        '<meta name="claude:search" content="A clickable phone mock-up of a Tasks tab in a chat side panel, next to Artifacts, Settings and Sub agents. '
        'Three layouts: grouped lists, one card per widget, or a now-and-next timeline. Pause, stop, cancel and run buttons respond. Dark app styling.">'
        f"<style>{tokens}{gen.CSS}{gen.EXTRA}{gi.EXTRA}{EXTRA}</style></head><body>"
        '<h1>Chat Tasks tab</h1><p class="sub0">Pick a layout, then tap around. Made-up data.</p>'
        f'<div class="pick">{picks}</div><p class="cap2"></p>{phones}<script>{JS}</script></body></html>'
    )


(HERE / "tasks-tab.html").write_text(page())
