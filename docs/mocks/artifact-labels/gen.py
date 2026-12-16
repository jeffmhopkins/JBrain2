"""Builds the three artifact-label mocks (a, b, c) over the real tokens (tokens.css)."""

from pathlib import Path

HERE = Path(__file__).parent

CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; }
:root { --font-scale: 1; --fs-micro: 12px; }
body { background: #05070a; color: var(--text); font: 15px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; padding: 24px; width: 1330px; }
.dir { color: #c9ccd1; font-size: 20px; font-weight: 600; margin: 0 0 4px 4px; }
.dirsub { color: #8a8e96; font-size: 14px; margin: 0 0 18px 4px; max-width: 1260px; }
.row { display: flex; gap: 26px; align-items: flex-start; }
.cap { color: #8a8e96; font-size: 13px; margin: 0 0 8px 4px; width: 400px; min-height: 36px; }
.phone { position: relative; width: 400px; height: 820px; background: var(--bg); border: 1px solid #23262b; border-radius: 28px; overflow: hidden; display: flex; flex-direction: column; }
.bar { display: flex; align-items: center; gap: 10px; padding: 16px 14px 10px; }
.back { font-size: 26px; color: var(--text-2); line-height: 1; width: 22px; }
.ttl { font-size: 18px; font-weight: 600; }
.sub { color: var(--text-3); font-size: 13px; }
.grow { flex: 1; }
.ibtn { width: 32px; height: 32px; border-radius: 10px; display: grid; place-items: center; color: var(--text-2); border: 1px solid var(--border); background: var(--surface); font-size: 15px; }
.ibtn.on { background: var(--steel); color: #0e0f11; border-color: var(--steel); }
.body { padding: 4px 12px 12px; flex: 1; overflow: hidden; }
.search { display: flex; gap: 8px; align-items: center; margin: 0 0 10px; }
.field { flex: 1; height: 36px; border-radius: 12px; background: var(--surface); border: 1px solid var(--border); color: var(--text-3); display: flex; align-items: center; padding: 0 12px; gap: 8px; font-size: 14px; }
.field.typed { color: var(--text); }
.chip { height: 30px; padding: 0 12px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--text-2); display: inline-flex; align-items: center; gap: 5px; font-size: 13px; white-space: nowrap; }
.chip.on { background: var(--amber-tint); color: var(--amber); border-color: color-mix(in srgb, var(--amber) 45%, transparent); }
.chips { display: flex; gap: 6px; margin: 0 0 10px; }
.grid { display: flex; flex-wrap: wrap; gap: 6px; --h: 118px; }
.grid .end { flex-grow: 10; }
.tile { position: relative; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; background: var(--surface-2); }
.pic { width: 100%; display: block; }
.card { aspect-ratio: 1/1; display: flex; flex-direction: column; gap: 6px; padding: 10px; }
.gl { width: 32px; height: 32px; border-radius: 9px; display: grid; place-items: center; font-size: 15px; }
.gl.audio { background: var(--violet-tint); color: var(--violet); }
.gl.doc { background: var(--green-tint); color: var(--green); }
.ct { flex: 1; font-size: 12px; line-height: 1.35; color: var(--text); overflow: hidden; }
.ck { font-size: 10px; letter-spacing: .06em; text-transform: uppercase; color: var(--text-3); }
.tag { position: absolute; left: 5px; top: 5px; font-size: 10px; padding: 1px 6px; border-radius: 999px; background: var(--scrim); color: var(--text); }
.star { position: absolute; right: 5px; top: 5px; width: 22px; height: 22px; border-radius: 999px; display: grid; place-items: center; font-size: 13px; background: var(--amber); color: #0e0f11; }
.star.off { background: var(--scrim); color: var(--text-2); border: 1px solid color-mix(in srgb, var(--text) 25%, transparent); }
.cardstar { right: 5px; top: 5px; }
.name { position: absolute; left: 0; right: 0; bottom: 0; padding: 14px 8px 6px; background: linear-gradient(transparent, color-mix(in srgb, var(--bg) 86%, transparent)); font-size: 12px; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-weight: 600; }
.more { position: absolute; right: 5px; bottom: 5px; width: 24px; height: 24px; border-radius: 999px; background: var(--scrim); color: var(--text); display: grid; place-items: center; font-size: 14px; }
.editing .tile { outline: 2px dashed color-mix(in srgb, var(--steel) 50%, transparent); outline-offset: -2px; }
.sel { outline: 2px solid var(--steel) !important; }
.scrim { position: absolute; inset: 0; background: rgba(0,0,0,.55); }
.sheet { position: absolute; left: 0; right: 0; bottom: 0; background: var(--surface); border-top: 1px solid var(--border); border-radius: 18px 18px 0 0; padding: 10px 16px 22px; }
.grab { width: 38px; height: 4px; border-radius: 4px; background: var(--border); margin: 0 auto 12px; }
.sh { display: flex; gap: 12px; align-items: center; margin-bottom: 14px; }
.thumb { width: 56px; height: 56px; border-radius: 10px; flex: none; }
.sht { font-size: 16px; font-weight: 600; }
.shs { font-size: 12px; color: var(--text-3); }
.lbl { font-size: 12px; color: var(--text-2); margin: 10px 0 6px; }
.in { min-height: 40px; border-radius: 12px; background: var(--surface-2); border: 1px solid var(--border); padding: 10px 12px; font-size: 15px; color: var(--text); }
.in.area { min-height: 64px; font-size: 14px; color: var(--text-2); }
.krow { display: flex; align-items: center; gap: 10px; margin-top: 14px; padding: 10px 12px; border-radius: 12px; background: var(--amber-tint); color: var(--amber); font-size: 14px; }
.tog { margin-left: auto; width: 40px; height: 24px; border-radius: 999px; background: var(--amber); position: relative; }
.tog::after { content: ""; position: absolute; right: 3px; top: 3px; width: 18px; height: 18px; border-radius: 999px; background: #0e0f11; }
.btns { display: flex; gap: 8px; margin-top: 16px; }
.btn { flex: 1; height: 42px; border-radius: 12px; display: grid; place-items: center; font-size: 15px; border: 1px solid var(--border); color: var(--text-2); background: var(--surface-2); }
.btn.pri { background: var(--green); color: #0e0f11; border-color: var(--green); font-weight: 600; }
.lb { position: absolute; inset: 0; background: #000; display: flex; flex-direction: column; }
.lbtop { display: flex; justify-content: space-between; padding: 16px; color: #ddd; font-size: 14px; }
.lbpic { flex: 1; display: grid; place-items: center; padding: 0 8px; }
.lbfoot { padding: 12px 14px 20px; background: linear-gradient(transparent, rgba(0,0,0,.9) 30%); }
.lbrow { display: flex; gap: 10px; align-items: center; }
.lbname { flex: 1; font-size: 16px; font-weight: 600; color: #fff; }
.lbnote { font-size: 13px; color: #b9bcc2; margin-top: 4px; }
.pill { height: 34px; padding: 0 12px; border-radius: 999px; display: inline-flex; align-items: center; gap: 6px; font-size: 13px; border: 1px solid rgba(255,255,255,.22); color: #e6e7e9; background: rgba(255,255,255,.06); }
.pill.keep { background: var(--amber); color: #0e0f11; border-color: var(--amber); font-weight: 600; }
.pillrow { display: flex; gap: 8px; margin-top: 12px; }
.ai { margin-top: 10px; text-align: center; }
.list { display: flex; flex-direction: column; gap: 8px; }
.lrow { display: flex; gap: 10px; align-items: center; padding: 8px; border-radius: 12px; background: var(--surface); border: 1px solid var(--border); }
.lrow .thumb { width: 52px; height: 52px; }
.lt { flex: 1; min-width: 0; }
.ln { font-size: 14px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lp { font-size: 12px; color: var(--text-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lk { color: var(--amber); font-size: 16px; }
.hit { background: color-mix(in srgb, var(--amber) 30%, transparent); color: var(--text); border-radius: 3px; padding: 0 1px; }
.empty { color: var(--text-3); font-size: 13px; text-align: center; padding: 14px 0 0; }
"""

# Placeholder pictures: gradients stand in for renders; ratios are the tiles' shapes.
PICS = [
    ("linear-gradient(135deg,#d96f3b,#6b2c1d 60%,#1b1d2a)", 1.0, "a red fox in snow, golden hour"),
    ("linear-gradient(160deg,#284a73,#89b4d9 55%,#e9d9b0)", 1.5, "harbor at dawn, wide"),
    ("linear-gradient(120deg,#d96f3b,#8a3a20 50%,#20222c)", 1.0, "a red fox in snow, closer crop"),
    ("linear-gradient(200deg,#2f5d3a,#9cc28a 60%,#e8edd0)", 0.75, "forest path poster, tall"),
    ("linear-gradient(140deg,#e0a64a,#a1402a 55%,#24151a)", 1.0, "a red fox in snow, warmer"),
    ("linear-gradient(170deg,#4b3b73,#c79ad9 60%,#f3e3f0)", 1.5, "logo study, violet"),
]

LABELS = {
    0: ("Fox hero", True, "The lighting Jeff liked. Base for the poster."),
    3: ("Poster v2", True, ""),
    5: ("Logo B", False, "Second logo round"),
}


def tile(i: int, *, star: str = "label", more: bool = False, sel: bool = False) -> str:
    bg, ratio, prompt = PICS[i]
    name, keeper, _ = LABELS.get(i, ("", False, ""))
    style = f"flex-grow:{ratio};flex-basis:calc({ratio} * var(--h) + 2px)"
    inner = f'<div class="pic" style="aspect-ratio:{ratio};background:{bg}"></div>'
    badge = ""
    if star == "label" and keeper:
        badge = '<span class="star">★</span>'
    elif star == "toggle":
        badge = f'<span class="star{"" if keeper else " off"}">{"★" if keeper else "☆"}</span>'
    cap = f'<span class="name">{name}</span>' if name else ""
    dots = '<span class="more">⋯</span>' if more else ""
    cls = "tile sel" if sel else "tile"
    return f'<div class="{cls}" style="{style}">{inner}{badge}{cap}{dots}</div>'


def audio_card(*, star: str = "label", more: bool = False) -> str:
    style = "flex-grow:1;flex-basis:calc(1 * var(--h) + 2px)"
    badge = '<span class="star off">☆</span>' if star == "toggle" else ""
    dots = '<span class="more">⋯</span>' if more else ""
    return (
        f'<div class="tile" style="{style}"><div class="card"><span class="gl audio">♪</span>'
        f'<span class="ct">calm piano under rain, 90 bpm</span><span class="ck">audio</span>'
        f"</div>{badge}{dots}</div>"
    )


def doc_card(*, star: str = "label", more: bool = False) -> str:
    style = "flex-grow:1;flex-basis:calc(1 * var(--h) + 2px)"
    badge = '<span class="star off">☆</span>' if star == "toggle" else ""
    dots = '<span class="more">⋯</span>' if more else ""
    return (
        f'<div class="tile" style="{style}"><div class="card"><span class="gl doc">¶</span>'
        f'<span class="ct">Poster copy, draft 3</span><span class="ck">doc</span>'
        f"</div>{badge}{dots}</div>"
    )


def shelf(order: list, **kw) -> str:
    parts = []
    for o in order:
        if o == "audio":
            parts.append(audio_card(star=kw.get("star", "label"), more=kw.get("more", False)))
        elif o == "doc":
            parts.append(doc_card(star=kw.get("star", "label"), more=kw.get("more", False)))
        else:
            parts.append(tile(o, sel=o == kw.get("sel"), **{k: v for k, v in kw.items() if k != "sel"}))
    return f'<div class="grid">{"".join(parts)}<span class="end"></span></div>'


ORDER = [0, 1, "audio", 2, 3, 4, "doc", 5]


def bar(extra: str = "", count: int = 8) -> str:
    return (
        f'<div class="bar"><span class="back">‹</span><span class="ttl">Artifacts</span>'
        f'<span class="sub">this chat · {count}</span><span class="grow"></span>{extra}</div>'
    )


def sheet(i: int) -> str:
    bg, _, prompt = PICS[i]
    name, _, note = LABELS[i]
    return (
        '<div class="scrim"></div><div class="sheet"><div class="grab"></div>'
        f'<div class="sh"><div class="thumb" style="background:{bg}"></div><div>'
        f'<div class="sht">Label artifact</div><div class="shs">Image · {prompt}</div></div></div>'
        f'<div class="lbl">Name</div><div class="in">{name}</div>'
        f'<div class="lbl">Note</div><div class="in area">{note}</div>'
        '<div class="krow">★ Keeper<span class="tog"></span></div>'
        '<div class="btns"><span class="btn">Cancel</span><span class="btn pri">Save</span></div></div>'
    )


def search_box(text: str = "", typed: bool = False) -> str:
    cls = "field typed" if typed else "field"
    return f'<div class="{cls}">⌕ {text or "Search names, notes, prompts"}</div>'


def page(title: str, sub: str, phones: list[tuple[str, str]]) -> str:
    cols = "".join(f'<div><p class="cap">{c}</p><div class="phone">{p}</div></div>' for c, p in phones)
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>'
        f'<link rel="stylesheet" href="tokens.css"><style>{CSS}</style></head><body>'
        f'<p class="dir">{title}</p><p class="dirsub">{sub}</p><div class="row">{cols}</div></body></html>'
    )


def variant_a() -> str:
    shelf_ph = bar() + (
        f'<div class="body"><div class="search">{search_box()}<span class="chip">★ Keepers</span></div>'
        f"{shelf(ORDER, more=True)}</div>"
    )
    sheet_ph = bar() + (
        f'<div class="body"><div class="search">{search_box()}<span class="chip">★ Keepers</span></div>'
        f"{shelf(ORDER, more=True)}</div>{sheet(0)}"
    )
    found_ph = bar(count=8) + (
        f'<div class="body"><div class="search">{search_box("fox", True)}<span class="chip on">★ Keepers</span></div>'
        f"{shelf([0], more=True)}"
        '<div class="empty">1 of 3 matches is a keeper · clear the filter for all</div></div>'
    )
    return page(
        "A · Tile menu + label sheet",
        "Every tile carries a small ⋯ in its corner. Tapping the tile still opens it; tapping ⋯ opens a"
        " bottom sheet with Name, Note and a Keeper switch. A named tile shows its name over a scrim at"
        " the foot, and a keeper wears an amber star top-right. A search field and a ★ Keepers chip sit"
        " above the shelf and filter it in place.",
        [
            ("Shelf: names on tiles, ★ on keepers, ⋯ on every tile", shelf_ph),
            ("⋯ opens the label sheet", sheet_ph),
            ("Search “fox” with ★ Keepers on", found_ph),
        ],
    )


def variant_b() -> str:
    shelf_ph = bar('<span class="ibtn">✎</span>') + (
        f'<div class="body"><div class="chips"><span class="chip on" style="background:var(--surface);color:var(--text);border-color:var(--border)">All 8</span>'
        f'<span class="chip">★ Keepers 2</span><span class="chip">Named 3</span><span class="chip">⌕</span></div>'
        f"{shelf(ORDER)}</div>"
    )
    edit_ph = bar('<span class="ibtn on">✓</span>') + (
        '<div class="body editing"><div class="empty" style="padding:0 0 10px">Tap a star to keep it, tap a tile to name it</div>'
        f"{shelf(ORDER, star='toggle')}</div>"
    )
    sheet_ph = bar('<span class="ibtn on">✓</span>') + (
        f'<div class="body editing">{shelf(ORDER, star="toggle", sel=0)}</div>{sheet(0)}'
    )
    return page(
        "B · Edit mode",
        "The shelf looks as it does today plus names and keeper stars. A pencil in the bar switches to"
        " edit mode: every tile shows a star you tap to keep or unkeep it at once, and tapping a tile"
        " opens the label sheet instead of the viewer. Filter chips (All, ★ Keepers, Named, and a search"
        " field behind ⌕) sit above the shelf.",
        [
            ("Shelf with filter chips; ✎ enters edit mode", shelf_ph),
            ("Edit mode: one-tap stars on every tile", edit_ph),
            ("Edit mode: tapping a tile opens the label sheet", sheet_ph),
        ],
    )


def variant_c() -> str:
    shelf_ph = bar() + (
        f'<div class="body"><div class="search">{search_box()}<span class="chip">★ Keepers</span></div>'
        f"{shelf(ORDER)}</div>"
    )
    bg = PICS[0][0]
    viewer = (
        '<div class="lb"><div class="lbtop"><span>✕</span><span>1 / 6</span><span></span></div>'
        f'<div class="lbpic"><div style="width:100%;aspect-ratio:1;border-radius:6px;background:{bg}"></div></div>'
        '<div class="lbfoot"><div class="lbrow"><span class="lbname">Fox hero</span><span class="pill">✎ Edit</span></div>'
        '<div class="lbnote">The lighting Jeff liked. Base for the poster.</div>'
        '<div class="pillrow"><span class="pill keep">★ Keeper</span><span class="pill">Is this AI?</span></div></div></div>'
    )
    viewer_unnamed = (
        '<div class="lb"><div class="lbtop"><span>✕</span><span>3 / 6</span><span></span></div>'
        f'<div class="lbpic"><div style="width:100%;aspect-ratio:1;border-radius:6px;background:{PICS[2][0]}"></div></div>'
        '<div class="lbfoot"><div class="lbrow"><span class="lbname" style="color:#8a8e96;font-weight:500">a red fox in snow, closer crop</span></div>'
        '<div class="pillrow"><span class="pill">☆ Keep</span><span class="pill">✎ Name</span><span class="pill">Is this AI?</span></div></div></div>'
    )
    return page(
        "C · Label where you look",
        "The shelf gains names, keeper stars, a search field and a ★ Keepers chip, but no new controls"
        " on the tiles. Labelling happens in the full-screen viewer (and on a track's, report's or"
        " document's own card in the panel): a footer shows the name and note, a ☆ Keep pill stars it in"
        " one tap, and ✎ opens the same Name / Note / Keeper sheet.",
        [
            ("Shelf: names, ★ keepers, search; tiles unchanged", shelf_ph),
            ("Viewer on a named keeper", viewer),
            ("Viewer on an unnamed image: ☆ Keep in one tap", viewer_unnamed),
        ],
    )


for name, fn in (("a-tile-menu", variant_a), ("b-edit-mode", variant_b), ("c-in-viewer", variant_c)):
    (HERE / f"{name}.html").write_text(fn())
