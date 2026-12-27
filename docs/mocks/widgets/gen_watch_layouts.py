"""Builds watch-layouts.html: the owner's asks after the first real watch (2026-12-27), every
control live. Three takes on the Tasks tab's watch rows, the floating watch bubble (the cast
button's kin), and the chats list's watch pill. Self-contained; made-up data."""

from pathlib import Path

import gen_interactive as gi

HERE = Path(__file__).parent
MAP = gi.map_svg()

STATES = [
    # key, title, condition, line, tone, left_pct, left_words
    ("run", "Where's the ISS", "Push when it crosses into the northern hemisphere",
     "Every 5 min · checked 9:20 AM · nothing pushed yet", "ok", 62, "1h 15m left"),
    ("pushed", "Airspace sweep", "Push when a plane is inside 10 nm of SLC-4E",
     "Pushed 9:12 AM: N100DZ 4.1 nm from the pad", "amb", 35, "2h 40m left"),
    ("paused", "Launch countdown", "Push at T-10 minutes",
     "Paused at 9:05 AM · tap the eye to resume", "grey", 80, "paused"),
    ("fail", "Buoy 46025 waves", "Push when waves top 8 ft",
     "Failing: the feed answered 503 three times · last good 8:40 AM", "bad", 50, "4h left"),
]


def ring(pct: int, tone: str, size: int = 40, icon: str = "eye") -> str:
    r = size / 2 - 3
    c = 2 * 3.14159 * r
    off = c * (1 - pct / 100)
    glyph = {"eye": "&#9673;", "bang": "!", "pause": "&#10074;&#10074;"}[icon]
    return (
        f'<span class="ring {tone}" style="width:{size}px;height:{size}px">'
        f'<svg viewBox="0 0 {size} {size}"><circle cx="{size/2}" cy="{size/2}" r="{r}" class="trk"/>'
        f'<circle cx="{size/2}" cy="{size/2}" r="{r}" class="arc" stroke-dasharray="{c:.1f}" '
        f'stroke-dashoffset="{off:.1f}" transform="rotate(-90 {size/2} {size/2})"/></svg>'
        f'<b>{glyph}</b></span>'
    )


def icon_for(k: str) -> str:
    return {"paused": "pause", "fail": "bang"}.get(k, "eye")


def head() -> str:
    return (
        '<div class="ptop"><span class="back">‹</span><span class="ttl">ISS Position Tracking…</span><span class="sub">Research</span></div>'
        '<div class="tabs4"><span>Artifacts</span><span>Settings</span><span>Sub agents</span>'
        '<span class="on">Tasks <i>4</i></span></div><div class="body">'
    )


def tail() -> str:
    return (
        '<div class="ghdr"><p class="gname">Widgets not watched</p><span class="gcount">1</span></div>'
        f'<div class="card"><div class="wrow"><div class="thumb">{MAP}</div><div class="wmain"><div class="wt">Moon phase</div>'
        '<div class="ws">Data as of 8:12 AM</div></div><div class="wside"><button class="rbtn sm go js-run">↻ Run</button></div></div></div>'
        '<p class="fn">Tap a watch to jump to where you set it up in the chat.</p></div>'
    )


def rows_a() -> str:
    """A: the in-chat watch card, shrunk. The owner said it reads clearer than the row."""
    out = '<div class="ghdr"><p class="gname">Watching</p><span class="gcount">4</span></div>'
    for k, t, cond, line, tone, pct, left in STATES:
        pause = "Resume" if k == "paused" else "Pause"
        out += (
            f'<div class="card wa js-jump {k}" data-t="{t}"><div class="wa-h"><span class="ldot {tone}"></span><b>{t}</b>'
            f'<span class="pill {tone}">{"Every 5 min" if k != "paused" else "Paused"}</span></div>'
            f'<div class="wa-c">{cond}</div><div class="wa-l {tone}">{line}</div>'
            f'<div class="wa-bar"><i class="{tone}" style="width:{pct}%"></i></div>'
            f'<div class="wa-bl"><span>Started 8:35 AM</span><span>{left if k!="paused" else "ends 10:35 AM"}</span></div>'
            f'<div class="wa-b"><button class="rbtn js-pause">{pause}</button><button class="rbtn danger js-stop">Stop</button></div></div>'
        )
    return head() + out + tail()


def rows_b() -> str:
    """B: one line each, a ring for time left, the condition under the title; actions behind ⋯."""
    out = '<div class="ghdr"><p class="gname">Watching</p><span class="gcount">4</span></div><div class="card">'
    for k, t, cond, line, tone, pct, left in STATES:
        out += (
            f'<div class="wb js-jump {k}" data-t="{t}">{ring(pct, tone, 42, icon_for(k))}'
            f'<div class="wb-m"><div class="wb-t"><b>{t}</b><span class="wb-left {tone}">{left}</span></div>'
            f'<div class="wb-c">{cond}</div><div class="wb-l {tone}">{line}</div></div>'
            '<button class="more js-more" aria-label="More">⋯</button>'
            '<div class="menu" hidden><button class="js-pause">Pause</button><button class="js-stop danger">Stop</button></div></div>'
        )
    return head() + out + "</div>" + tail()


def rows_c() -> str:
    """C: the picture leads. Each watch shows its widget's latest picture, so a glance answers
    'what does it see now', and the watch's words sit on a strip under it."""
    out = '<div class="ghdr"><p class="gname">Watching</p><span class="gcount">4</span></div>'
    for k, t, cond, line, tone, pct, left in STATES:
        pause = "Resume" if k == "paused" else "Pause"
        out += (
            f'<div class="card wc js-jump {k}" data-t="{t}"><div class="wc-img">{MAP}'
            f'<span class="wc-tag {tone}">{"Paused" if k=="paused" else ("Failing" if k=="fail" else ("Pushed 9:12" if k=="pushed" else "Live"))}</span></div>'
            f'<div class="wc-s"><div class="wc-t"><b>{t}</b><span class="wb-left {tone}">{left}</span></div>'
            f'<div class="wb-c">{cond}</div><div class="wc-bar"><i class="{tone}" style="width:{pct}%"></i></div>'
            f'<div class="wa-b sm"><button class="rbtn sm js-pause">{pause}</button><button class="rbtn sm danger js-stop">Stop</button></div></div></div>'
        )
    return head() + out + tail()


def chat_bg() -> str:
    return (
        '<div class="ptop"><span class="back">‹</span><span class="ttl">ISS Position Tracking Widget</span></div>'
        '<div class="body chatbg"><div class="bub me">Watch this widget every 5 minutes for the next 2 hours…</div>'
        f'<div class="card" style="padding:10px"><div class="wc-img">{MAP}</div></div>'
        '<div class="bub">Watching every 5 min until 10:35 AM. I\'ll push when it crosses north.</div></div>'
    )


def bubble(variant: str) -> str:
    one = variant == "one"
    if variant == "one":
        btn = f'<button class="wfloat js-float ok">{ring(62, "ok", 50)}</button>'
    elif variant == "fired":
        btn = f'<button class="wfloat js-float amb fired">{ring(35, "amb", 50)}<span class="wbadge amb">1</span></button>'
    else:
        btn = f'<button class="wfloat js-float bad">{ring(50, "bad", 50, "bang")}<span class="wbadge">3</span></button>'
    rows = [s for s in STATES if one is False] or [STATES[0]]
    if variant == "fired":
        rows = [STATES[1], STATES[0]]
    panel = '<div class="wpanel" hidden>'
    for k, t, cond, line, tone, pct, left in rows:
        pause = "Resume" if k == "paused" else "Pause"
        panel += (
            f'<div class="wp {k}"><div class="wp-img">{MAP}</div><div class="wp-m"><div class="wb-t"><b>{t}</b>'
            f'<span class="wb-left {tone}">{left}</span></div><div class="wb-l {tone}">{line}</div>'
            f'<div class="wa-b sm"><button class="rbtn sm js-pause">{pause}</button><button class="rbtn sm danger js-stop">Stop</button>'
            f'<button class="rbtn sm go js-jump" data-t="{t}">Go to chat</button></div></div></div>'
        )
    panel += "</div>"
    return chat_bg() + btn + panel


def chats() -> str:
    rows = [
        ("Untitled chat", "", "", True),
        ("8:50 AM Joke Notification", '<span class="cpill amb">&#9719; 0:28</span>', "", False),
        ("ISS Position Tracking Widget", f'<span class="cpill ok">{ring(62,"ok",16)} 1:15</span>', "4 turns", False),
        ("N100dz Flight Tracking", f'<span class="cpill amb">{ring(35,"amb",16)} pushed</span>', "12 turns", False),
        ("Surf report", f'<span class="cpill bad">{ring(50,"bad",16,"bang")} failing</span>', "3 turns", False),
        ("Launch day", f'<span class="cpill grey">{ring(80,"grey",16,"pause")} paused</span>', "6 turns", False),
        ("Email overview", '<span class="cpill sched">scheduled</span>', "1 turn", False),
    ]
    out = (
        '<div class="ptop"><span class="back">‹</span><span class="ttl">Chats</span><span class="sub">tap one, or start fresh</span></div>'
        '<div class="tabs3"><span class="on">Today <i>7</i></span><span>Older</span><span>Archived</span></div><div class="body"><div class="card">'
    )
    for t, pill, turns, hot in rows:
        out += (
            f'<div class="crow{" hot" if hot else ""} js-jump" data-t="{t}"><span class="ldot {"ok" if hot else "grey"}"></span>'
            f'<span class="ct">{t}</span>{pill}<span class="cturns">{turns}</span><span class="chev">›</span></div>'
        )
    return out + '</div><p class="fn">A chat with a running watch shows a ring for the time it has left. Two watches show "2".</p></div>'


SCREENS = [
    ("ra", "Rows A", "Card per watch, like the in-chat watch card: what it watches, its last news, a labeled time bar, Pause and Stop side by side.", rows_a),
    ("rb", "Rows B", "One line per watch: a ring for time left, the condition, the last news. Pause and Stop behind ⋯.", rows_b),
    ("rc", "Rows C", "Picture first: each watch shows its widget's latest picture with a status tag, then its words and buttons.", rows_c),
    ("f1", "Bubble", "A floating watch button like the cast one: a ring that empties as the watch runs down. Tap it.", lambda: bubble("one")),
    ("f2", "Bubble fired", "After a push it turns amber with a badge until you look. Tap it.", lambda: bubble("fired")),
    ("f3", "Bubble, 3 + failing", "Several watches share one button with a count; red when any is failing. Tap it.", lambda: bubble("many")),
    ("cl", "Chats list", "The chats list gets a watch pill where the timer pill sits: time left, pushed, failing or paused.", chats),
]

EXTRA = """
.ptop{display:flex;align-items:center;gap:10px;padding:14px 14px 8px;flex:none}
.tabs4,.tabs3{display:grid;grid-template-columns:1.15fr 1fr 1.15fr .9fr;margin:4px 12px 4px;border:1px solid var(--border);border-radius:14px;overflow:hidden;flex:none}
.tabs3{grid-template-columns:1fr 1fr 1fr}
.tabs4 span,.tabs3 span{height:42px;display:flex;align-items:center;justify-content:center;gap:4px;font-size:13.5px;color:var(--text-2);white-space:nowrap}
.tabs4 span+span,.tabs3 span+span{border-left:1px solid var(--border)}
.tabs4 span.on,.tabs3 span.on{background:var(--steel-tint);color:var(--text);font-weight:600}
.tabs4 i,.tabs3 i{font-style:normal;font-size:11px;color:var(--steel-text)}
.thumb{width:64px;height:44px;border-radius:8px;overflow:hidden;flex:none;line-height:0}.thumb svg{width:100%;height:100%}
.ldot.ok{background:var(--ok)}.ldot.amb{background:var(--amber)}.ldot.bad{background:var(--danger)}
.pill{margin-left:auto;font-size:12px;padding:3px 9px;border-radius:999px;background:var(--green-tint);color:var(--ok-text)}
.pill.grey{background:var(--surface-2);color:var(--text-3)}.pill.bad{background:var(--danger-tint);color:var(--danger-text)}.pill.amb{background:var(--amber-tint);color:var(--warn-text)}
.ok{--tone:var(--ok)}.amb{--tone:var(--amber)}.bad{--tone:var(--danger)}.grey{--tone:var(--text-3)}
.wa{padding:12px 14px;margin-bottom:10px;cursor:pointer}
.wa-h{display:flex;align-items:center;gap:8px;font-size:15px}
.wa-c{font-size:13.5px;color:var(--text-2);margin:6px 0 2px}
.wa-l{font-size:13px;color:var(--text-3)}.wa-l.amb,.wb-l.amb{color:var(--warn-text)}.wa-l.bad,.wb-l.bad{color:var(--danger-text)}
.wa-bar,.wc-bar{height:4px;border-radius:2px;background:var(--surface-2);margin:10px 0 4px;overflow:hidden}
.wa-bar i,.wc-bar i{display:block;height:100%;background:var(--tone)}
.wa-bl{display:flex;justify-content:space-between;font-size:11.5px;color:var(--text-3)}
.wa-b{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px}.wa-b.sm{grid-template-columns:auto auto auto;white-space:nowrap;justify-content:start;margin-top:8px}
.wb{display:flex;align-items:center;gap:12px;padding:12px;border-top:1px solid var(--border);position:relative;cursor:pointer}
.wb:first-child{border-top:0}
.wb-m{flex:1;min-width:0}.wb-t{display:flex;align-items:baseline;gap:8px}.wb-t b{font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wb-left{margin-left:auto;font-size:12px;color:var(--tone);white-space:nowrap;font-variant-numeric:tabular-nums}
.wb-c{font-size:13px;color:var(--text-2);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wb-l{font-size:12.5px;color:var(--text-3);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.more{background:none;border:0;color:var(--text-2);font-size:20px;width:36px;height:36px;border-radius:10px;cursor:pointer}
.menu{position:absolute;right:10px;top:46px;z-index:5;background:var(--surface-2);border:1px solid var(--border);border-radius:12px;padding:4px;display:flex;flex-direction:column;box-shadow:var(--shadow-card)}
.menu[hidden]{display:none}
.menu button{background:none;border:0;color:var(--text);text-align:left;padding:9px 16px;font-size:14px;cursor:pointer}.menu .danger{color:var(--danger-text)}
.ring{position:relative;display:inline-flex;align-items:center;justify-content:center;flex:none}
.ring svg{position:absolute;inset:0;width:100%;height:100%}
.ring .trk{fill:none;stroke:var(--surface-2);stroke-width:3}.ring .arc{fill:none;stroke:var(--tone);stroke-width:3;stroke-linecap:round}
.ring b{font-size:.42em;color:var(--tone);font-weight:700;position:relative}
.ring[style*="16px"] b{font-size:8px}.ring[style*="42px"] b,.ring[style*="50px"] b{font-size:16px}
.wc{overflow:hidden;margin-bottom:10px;cursor:pointer}
.wc-img{position:relative;line-height:0}.wc-img svg{width:100%;height:auto}
.wc.paused .wc-img{filter:grayscale(.8) brightness(.7)}.wc.fail .wc-img{filter:grayscale(.5) brightness(.6)}
.wc-tag{position:absolute;left:10px;top:10px;font-size:12px;line-height:1;padding:5px 9px;border-radius:999px;background:rgba(0,0,0,.6);color:var(--tone);border:1px solid var(--tone)}
.wc-s{padding:10px 12px 12px}.wc-t{display:flex;align-items:baseline;gap:8px}.wc-t b{font-size:15px}
.chatbg{opacity:.55}
.bub{background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:10px 12px;margin:10px 0;font-size:14px}
.bub.me{margin-left:40px;background:var(--steel-tint)}
.phone{position:relative}
.wfloat{position:absolute;top:58px;right:14px;width:56px;height:56px;border-radius:50%;background:var(--surface);border:1px solid var(--border);
 box-shadow:0 0 0 3px var(--surface-2),0 6px 18px rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;cursor:pointer;z-index:6;padding:0}
.wfloat.fired{animation:pulse 1.6s ease-in-out infinite}
@keyframes pulse{50%{box-shadow:0 0 0 7px var(--amber-tint),0 6px 18px rgba(0,0,0,.5)}}
.wbadge{position:absolute;top:-4px;right:-4px;min-width:20px;height:20px;border-radius:10px;background:var(--danger);color:#fff;font-size:12px;font-weight:700;display:flex;align-items:center;justify-content:center;padding:0 5px}
.wbadge.amb{background:var(--amber);color:#111}
.wpanel{position:absolute;top:122px;right:12px;left:12px;z-index:7;background:var(--surface);border:1px solid var(--border);border-radius:16px;box-shadow:0 12px 40px rgba(0,0,0,.6);padding:6px;max-height:600px;overflow:auto}
.wp{display:flex;gap:10px;padding:10px;border-top:1px solid var(--border)}.wp:first-child{border-top:0}
.wp-img{width:96px;flex:none;border-radius:8px;overflow:hidden;line-height:0}.wp-img svg{width:100%;height:auto}
.wp.paused .wp-img{filter:grayscale(.8) brightness(.7)}
.wp-m{flex:1;min-width:0}
.crow{display:flex;align-items:center;gap:12px;padding:14px;border-top:1px solid var(--border);cursor:pointer;font-size:15px}
.crow:first-child{border-top:0}.crow.hot{background:var(--surface-2)}
.ct{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cpill{display:inline-flex;align-items:center;gap:5px;font-size:12.5px;padding:3px 9px 3px 5px;border-radius:999px;border:1px solid var(--tone);color:var(--tone);font-variant-numeric:tabular-nums;white-space:nowrap}
.cpill.amb{color:var(--warn-text)}.cpill.sched{border:0;background:var(--steel-tint);color:var(--steel-text);padding:3px 10px}
.cturns{font-size:12.5px;color:var(--text-3);min-width:44px;text-align:right}.chev{color:var(--text-3)}
"""

JS = r"""
{
const $$=(r,s)=>[...r.querySelectorAll(s)];
const pick=document.querySelector('.pick'),cap=document.querySelector('.cap2');
function show(id){for(const b of $$(pick,'button'))b.classList.toggle('on',b.dataset.id===id);
for(const p of $$(document,'.phone'))p.hidden=p.id!==id;cap.textContent=pick.querySelector(`[data-id="${id}"]`).dataset.cap;}
pick.addEventListener('click',e=>{const b=e.target.closest('button');if(b)show(b.dataset.id)});show('ra');
function toast(ph,t){const d=document.createElement('div');d.className='toast2';d.textContent=t;ph.appendChild(d);setTimeout(()=>d.remove(),1900)}
for(const ph of $$(document,'.phone')){
 ph.addEventListener('click',e=>{
  const b=e.target.closest('button');
  if(b){e.stopPropagation();
   if(b.matches('.js-more')){const m=b.nextElementSibling;m.hidden=!m.hidden;return}
   if(b.matches('.js-float')){const p=ph.querySelector('.wpanel');p.hidden=!p.hidden;b.classList.remove('fired');const bd=b.querySelector('.wbadge.amb');if(bd)bd.remove();return}
   if(b.matches('.js-pause')){const on=b.textContent==='Pause';b.textContent=on?'Resume':'Pause';toast(ph,on?'Watch paused':'Watch resumed');const m=b.closest('.menu');if(m)m.hidden=true;return}
   if(b.matches('.js-stop')){if(b.dataset.a){const r=b.closest('.wa,.wb,.wc,.wp');if(r)r.remove();toast(ph,'Watch stopped')}else{b.dataset.a=1;b.textContent='Tap again';setTimeout(()=>{if(b.isConnected){delete b.dataset.a;b.textContent='Stop'}},2500)}return}
   if(b.matches('.js-run')){toast(ph,'Ran the widget · no Dave turn');return}
   if(b.matches('.js-jump')){toast(ph,'Opens "'+b.dataset.t+'" at the message where the watch was set');return}
   return}
  const j=e.target.closest('.js-jump');if(j)toast(ph,'Opens the chat at "'+j.dataset.t+'"'+"'s watch card");
 });
}
}
"""


def page() -> str:
    import gen

    tokens = (HERE / "tokens.css").read_text()
    picks = "".join(f'<button data-id="{i}" data-cap="{c}">{label}</button>' for i, label, c, _ in SCREENS)
    phones = "".join(f'<div class="phone" id="{i}" hidden>{fn()}</div>' for i, _l, _c, fn in SCREENS)
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Watch layouts</title>'
        '<meta name="claude:search" content="Clickable phone mock-ups for watches on widgets: three Tasks tab row layouts, a floating round watch button with a time-left ring, and a watch pill in the chats list. Dark app styling.">'
        f"<style>{tokens}{gen.CSS}{gen.EXTRA}{gi.EXTRA}{EXTRA}</style></head><body>"
        '<h1>Watch layouts</h1><p class="sub0">Pick a screen, then tap around. Four sample watches: running, pushed, paused, failing. Made-up data.</p>'
        f'<div class="pick">{picks}</div><p class="cap2"></p>{phones}<script>{JS}</script></body></html>'
    )


(HERE / "watch-layouts.html").write_text(page())
