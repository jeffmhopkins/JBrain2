"""Builds library.html: the box-wide widget library (the owner's ask, 2026-12-27). Three ways to
browse it, the card Dave shows when saving one, and a widget's page. Every control live; made-up
data. Reuses gen_interactive's map and gen_watch_layouts' phone chrome."""

from pathlib import Path

import gen_interactive as gi
import gen_watch_layouts as gw

HERE = Path(__file__).parent
MAP = gi.map_svg()

LIB = [
    ("Where's the ISS", "The space station's spot on a world map, with day and night.", "Space", "1 address · world map file", "used in 2 chats"),
    ("Airspace sweep", "Planes within 30 nm of a point, from ADS-B.", "Flights", "1 address · radius input", "used in 1 chat"),
    ("Launch countdown", "Time to the next launch from a pad, with weather.", "Space", "2 addresses · pad choice", "not in a chat now"),
    ("Buoy waves", "Wave height and period at a NOAA buoy.", "Weather", "1 address · buoy input", "used in 1 chat"),
    ("Moon phase", "Tonight's moon, rise and set.", "Sky", "no addresses", "not in a chat now"),
    ("Pollen today", "Tree, grass and weed pollen for home.", "Weather", "1 address", "used in 1 chat"),
]


def top(title: str, sub: str = "") -> str:
    return f'<div class="ptop"><span class="back">‹</span><span class="ttl">{title}</span><span class="sub">{sub}</span></div>'


def search(ph: str = "Search widgets") -> str:
    return f'<div class="srch"><span>⌕</span><input class="js-q" placeholder="{ph}"></div>'


def chips() -> str:
    cats = ["All", "Space", "Flights", "Weather", "Sky"]
    return '<div class="chips">' + "".join(
        f'<button class="chip js-cat{" on" if c=="All" else ""}" data-c="{c}">{c}</button>' for c in cats) + "</div>"


def lib_a() -> str:
    cards = "".join(
        f'<div class="card ga js-item" data-c="{c}" data-n="{n.lower()}"><div class="ga-img">{MAP}</div>'
        f'<div class="ga-b"><b>{n}</b><span>{d}</span><i>{u}</i></div></div>'
        for n, d, c, s, u in LIB)
    return top("Widget library", "6 saved") + '<div class="body">' + search() + chips() + f'<div class="grid">{cards}</div></div>'


def lib_b() -> str:
    rows = "".join(
        f'<div class="lb js-item" data-c="{c}" data-n="{n.lower()}"><div class="thumb">{MAP}</div><div class="wb-m">'
        f'<div class="wb-t"><b>{n}</b><span class="tag">{c}</span></div><div class="wb-c">{d}</div>'
        f'<div class="wb-l">{s} · {u}</div></div><button class="rbtn sm go js-add" data-n="{n}">Add</button></div>'
        for n, d, c, s, u in LIB)
    return top("Widget library", "6 saved") + '<div class="body">' + search() + chips() + f'<div class="card">{rows}</div></div>'


def lib_c() -> str:
    rows = "".join(
        f'<div class="lb js-item" data-c="{c}" data-n="{n.lower()}"><div class="thumb">{MAP}</div><div class="wb-m">'
        f'<div class="wb-t"><b>{n}</b></div><div class="wb-c">{d}</div></div>'
        f'<button class="rbtn sm go js-add" data-n="{n}">Add</button></div>'
        for n, d, c, s, u in LIB[:4])
    return (
        top("Flight chat", "Research")
        + '<div class="body chatbg"><div class="bub me">What widgets do we have for launches?</div></div>'
        '<div class="sheet"><div class="grab"></div><div class="sh-h"><b>Add a widget to this chat</b><span>from the box library</span></div>'
        + search("Find one") + f'<div class="card flat">{rows}</div>'
        '<p class="fn">Dave can also find one: "use the ISS widget here".</p></div>'
    )


def save_card() -> str:
    return (
        top("ISS Position Tracking Widget", "Research")
        + '<div class="body"><div class="bub me">Save this widget to the box so other chats can use it.</div>'
        f'<div class="card sv"><div class="sv-h"><span class="lib">▦</span><b>Save to the widget library</b></div>'
        f'<div class="ga-img">{MAP}</div>'
        '<label class="fl">Name<input value="Where\'s the ISS"></label>'
        '<label class="fl">Description<textarea>The space station\'s spot on a world map, with the day and night line, its height and speed.</textarea></label>'
        '<p class="gname" style="margin:12px 0 6px">What goes with it</p>'
        '<div class="pk"><span class="ok">✓</span><span>Its code</span><i>5.7 kB</i></div>'
        '<div class="pk"><span class="ok">✓</span><span>Fetches api.wheretheiss.at</span><i>allowed once already</i></div>'
        '<div class="pk"><span class="ok">✓</span><span>world-land.txt, a public map</span><i>11 kB</i></div>'
        '<div class="pk warn"><span>!</span><span>Its pad holds home-location.json</span><i>left out</i></div>'
        '<div class="pk"><span class="ok">✓</span><span>Controls: none</span><i></i></div>'
        '<p class="fn" style="margin:8px 0">A copy goes in the library. This chat keeps its own widget and watch.</p>'
        '<div class="wa-b"><button class="rbtn go js-save">Save to library</button><button class="rbtn js-cancel2">Not now</button></div></div></div>'
    )


def detail() -> str:
    return (
        top("Where's the ISS", "Library")
        + f'<div class="body"><div class="card" style="overflow:hidden"><div class="ga-img">{MAP}</div></div>'
        '<p class="dsc">The space station\'s spot on a world map, with the day and night line, its height and speed.</p>'
        '<div class="card kv"><div><span>Saved</span><b>Dec 27 from "ISS Position Tracking Widget"</b></div>'
        '<div><span>Fetches</span><b>api.wheretheiss.at</b></div><div><span>Files</span><b>world-land.txt (11 kB)</b></div>'
        '<div><span>Inputs</span><b>none</b></div><div><span>In chats</span><b>ISS Position Tracking · Space night</b></div></div>'
        '<div class="wa-b"><button class="rbtn go js-add" data-n="Where\'s the ISS">Add to a chat…</button><button class="rbtn danger js-stop">Remove</button></div>'
        '<p class="fn">Removing it from the library leaves the copies already in chats.</p></div>'
    )


SCREENS = [
    ("la", "Library A", "A picture grid: each saved widget's latest picture, name and a line. Search and topic chips.", lib_a),
    ("lb", "Library B", "A list with Add on each row: denser, more words, what it fetches and where it's used.", lib_b),
    ("lc", "Library C", "No page of its own: a sheet inside a chat, opened from the Tasks tab or by asking Dave.", lib_c),
    ("sv", "Saving one", "What Dave shows when you ask to save a widget: name, description, and what goes with it. Private pad files stay out.", save_card),
    ("dt", "A widget's page", "Tap a widget in the library: its picture, what it fetches, its files, which chats use it.", detail),
]

EXTRA = """
.srch{display:flex;align-items:center;gap:10px;border:1px solid var(--border);border-radius:14px;padding:0 14px;height:44px;margin:12px 0 10px;color:var(--text-3)}
.srch input{flex:1;background:none;border:0;color:var(--text);font-size:15px;outline:none}
.chips{display:flex;gap:8px;overflow:auto;margin-bottom:12px}
.chip{border:1px solid var(--border);background:var(--surface);color:var(--text-2);border-radius:999px;padding:6px 14px;font-size:13.5px;cursor:pointer;white-space:nowrap}
.chip.on{background:var(--steel-tint);color:var(--text);border-color:var(--steel)}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.ga{overflow:hidden;cursor:pointer}.ga-img{line-height:0}.ga-img svg{width:100%;height:auto}
.ga-b{padding:8px 10px 10px;display:flex;flex-direction:column;gap:3px}.ga-b b{font-size:14px}.ga-b span{font-size:12px;color:var(--text-2);line-height:1.3}
.ga-b i{font-style:normal;font-size:11.5px;color:var(--text-3)}
.lb{display:flex;align-items:center;gap:12px;padding:12px;border-top:1px solid var(--border);cursor:pointer}.lb:first-child{border-top:0}
.tag{margin-left:auto;font-size:11.5px;color:var(--steel-text);background:var(--steel-tint);border-radius:999px;padding:2px 8px}
.sheet{position:absolute;left:0;right:0;bottom:0;top:180px;background:var(--surface);border-top:1px solid var(--border);border-radius:20px 20px 0 0;padding:8px 14px;box-shadow:0 -10px 40px rgba(0,0,0,.5)}
.grab{width:40px;height:4px;border-radius:2px;background:var(--border);margin:4px auto 10px}
.sh-h{display:flex;flex-direction:column;gap:2px}.sh-h span{font-size:12.5px;color:var(--text-3)}
.card.flat{background:var(--bg)}
.sv{padding:12px 14px}.sv-h{display:flex;align-items:center;gap:8px;margin-bottom:10px}.lib{color:var(--steel-text)}
.fl{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--text-3);margin-top:10px}
.fl input,.fl textarea{background:var(--bg);border:1px solid var(--border);border-radius:10px;color:var(--text);font:inherit;font-size:14px;padding:8px 10px}
.fl textarea{height:56px;resize:none}
.pk{display:flex;align-items:center;gap:10px;font-size:13.5px;padding:6px 0;border-top:1px solid var(--border)}
.pk .ok{color:var(--ok-text)}.pk i{margin-left:auto;font-style:normal;font-size:12px;color:var(--text-3)}
.pk.warn{color:var(--warn-text)}.pk.warn span:first-child{font-weight:700;width:12px;text-align:center}
.dsc{font-size:14.5px;color:var(--text-2);margin:12px 2px}
.kv{padding:4px 12px;display:block!important}.kv>div{display:flex;gap:12px;padding:9px 0;border-top:1px solid var(--border);font-size:13.5px}.kv>div:first-child{border-top:0}
.kv span{width:70px;color:var(--text-3);flex:none}.kv b{font-weight:500}
"""

JS = r"""
{
const $$=(r,s)=>[...r.querySelectorAll(s)];
const pick=document.querySelector('.pick'),cap=document.querySelector('.cap2');
function show(id){for(const b of $$(pick,'button'))b.classList.toggle('on',b.dataset.id===id);
for(const p of $$(document,'.phone'))p.hidden=p.id!==id;cap.textContent=pick.querySelector(`[data-id="${id}"]`).dataset.cap;}
pick.addEventListener('click',e=>{const b=e.target.closest('button');if(b)show(b.dataset.id)});show('la');
function toast(ph,t){const d=document.createElement('div');d.className='toast2';d.textContent=t;ph.appendChild(d);setTimeout(()=>d.remove(),1900)}
for(const ph of $$(document,'.phone')){
 let cat='All',q='';
 const filt=()=>{for(const it of $$(ph,'.js-item')){it.style.display=((cat==='All'||it.dataset.c===cat)&&it.dataset.n.includes(q))?'':'none'}};
 ph.addEventListener('input',e=>{if(e.target.matches('.js-q')){q=e.target.value.toLowerCase();filt()}});
 ph.addEventListener('click',e=>{const b=e.target.closest('button');
  if(b){e.stopPropagation();
   if(b.matches('.js-cat')){cat=b.dataset.c;for(const c of $$(ph,'.js-cat'))c.classList.toggle('on',c===b);filt();return}
   if(b.matches('.js-add')){toast(ph,'Adds "'+b.dataset.n+'" to the chat, with its card');return}
   if(b.matches('.js-save')){toast(ph,'Saved to the library');return}
   if(b.matches('.js-cancel2')){toast(ph,'Nothing saved');return}
   if(b.matches('.js-stop')){if(b.dataset.a){toast(ph,'Removed from the library')}else{b.dataset.a=1;b.textContent='Tap again'}return}
   return}
  const it=e.target.closest('.js-item');if(it)toast(ph,'Opens the widget\'s page');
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
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Widget library</title>'
        '<meta name="claude:search" content="Clickable phone mock-ups of a box-wide widget library: a picture grid, a list, an in-chat picker sheet, the save card and a widget page. Dark app styling.">'
        f"<style>{tokens}{gen.CSS}{gen.EXTRA}{gi.EXTRA}{gw.EXTRA}{EXTRA}</style></head><body>"
        '<h1>Widget library</h1><p class="sub0">Pick a screen, then tap around: search and topic chips filter. Made-up data.</p>'
        f'<div class="pick">{picks}</div><p class="cap2"></p>{phones}<script>{JS}</script></body></html>'
    )


(HERE / "library.html").write_text(page())
