"""Builds the camera-screen mock directions (A wall, B viewfinder, C folded in) and an
overview, as static HTML over tokens.css + cameras.css. Pictures are drawn by
gen_images.py; render.js turns each page into a 2x PNG."""

import pathlib

OUT = pathlib.Path(__file__).parent


def svg(body, cls="ic"):
    return f'<svg class="{cls}" viewBox="0 0 24 24">{body}</svg>'


I = {
    "cam": '<circle cx="12" cy="10" r="6"/><circle cx="12" cy="10" r="2"/><path d="M8 20h8M12 16v4"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "left": '<path d="M15 6l-6 6 6 6"/>',
    "right": '<path d="M9 6l6 6-6 6"/>',
    "home": '<path d="M4 11l8-7 8 7"/><path d="M6 10v9h12v-9"/>',
    "refresh": '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    "cast": '<path d="M3 8V6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-6"/><path d="M3 12a8 8 0 0 1 8 8M3 16a4 4 0 0 1 4 4"/>',
    "chat": '<path d="M4 5h16v11H9l-5 4z"/>',
    "clock": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "pin": '<path d="M12 21s-6-5.5-6-11a6 6 0 0 1 12 0c0 5.5-6 11-6 11z"/><circle cx="12" cy="10" r="2"/>',
    "target": '<circle cx="12" cy="12" r="6"/><path d="M12 2v5M12 17v5M2 12h5M17 12h5"/>',
    "bot": '<rect x="5" y="8" width="14" height="11" rx="3"/><path d="M12 4v4M9 13h.01M15 13h.01"/>',
    "you": '<circle cx="12" cy="8" r="4"/><path d="M4 21c1-4 4-6 8-6s7 2 8 6"/>',
    "task": '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>',
    "move": '<path d="M12 3v18M3 12h18M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3"/>',
    "expand": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "more": '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "send": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "clip": '<path d="M20 11l-8 8a5 5 0 0 1-7-7l8-8a3.5 3.5 0 0 1 5 5l-8 8a2 2 0 0 1-3-3l7-7"/>',
    "code": '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/>',
    "jobs": '<path d="M18 5H6l7 7-7 7h12"/>',
    "radio": '<rect x="3" y="9" width="18" height="11" rx="2"/><path d="M7 9l10-5"/><circle cx="15" cy="14.5" r="2.5"/>',
    "ops": '<path d="M4 16a8 8 0 1 1 16 0"/><path d="M12 16l4-5"/>',
    "panel": '<path d="M4 5h16v11H9l-5 4z"/>',
    "image": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 17l-5-5-9 8"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"/>',
    "net": '<circle cx="12" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><circle cx="19" cy="19" r="2"/><path d="M12 7v5M12 12l-6 5M12 12l6 5"/>',
    "pet": '<rect x="4" y="5" width="16" height="12" rx="3"/><path d="M9 21h6M12 17v4"/>',
}


def ic(name, cls="ic"):
    return svg(I[name], cls)


def img(name):
    return f"img/{name}.jpg"


def pic(name, tl="", tr="", br="", extra="", cls=""):
    parts = [f'<div class="pic {cls}" style="background-image:url({img(name)})">']
    if tl:
        parts.append(f'<div class="tl-badge">{tl}</div>')
    if tr:
        parts.append(f'<div class="tr-badge">{tr}</div>')
    if br:
        parts.append(f'<div class="br-badge">{br}</div>')
    parts.append(extra + "</div>")
    return "".join(parts)


def top(title, right=""):
    return f'<div class="topbar"><span class="chev">‹</span><span class="ttl">{title}</span>{right}</div>'


def dpad(cls=""):
    return (
        f'<div class="dpad {cls}"><span class="a u">{ic("up")}</span><span class="a d">{ic("down")}</span>'
        f'<span class="a l">{ic("left")}</span><span class="a r">{ic("right")}</span>'
        f'<span class="h">{ic("home")}</span></div>'
    )


def axes(pan, tilt, pan_was=None):
    was = f'<em style="left:{pan_was}%"></em>' if pan_was is not None else ""
    return f"""<div style="display:flex;flex-direction:column;gap:8px">
<div class="row micro dim"><span style="width:30px">Pan</span><div class="axis grow">{was}<i style="left:{pan}%"></i></div><span class="mono" style="width:30px;text-align:right">{pan}</span></div>
<div class="row micro dim"><span style="width:30px">Tilt</span><div class="axis grow"><i style="left:{tilt}%"></i></div><span class="mono" style="width:30px;text-align:right">{tilt}</span></div></div>"""


def who(kind, label=None):
    icon = {"jerv": "bot", "you": "you", "task": "task"}[kind]
    return f'<span class="who {kind}">{ic(icon, "ic s")}{label or kind}</span>'


def hrow(thumb, title, sub, kind, label=None, chev=True):
    left = f'<div class="thumb" style="background-image:url({img(thumb)})"></div>' if thumb.startswith(("porch", "living")) else f'<div class="mv">{ic(thumb)}</div>'
    return f"""<div class="hrow">{left}<div class="grow"><div class="sm ell">{title}</div>
<div class="row" style="gap:6px;margin-top:3px">{who(kind, label)}<span class="micro dim3 ell">{sub}</span></div></div>{'<span class="dim3">›</span>' if chev else ''}</div>"""


def phone(inner, cls=""):
    return f'<div class="phone {cls}">{inner}</div>'


def page(name, title, sub, screens, wrap=False):
    cols = "".join(f'<div><p class="cap" style="width:{w}px">{cap}</p>{html}</div>' for cap, html, w in screens)
    style = "flex-wrap:wrap;row-gap:30px" if wrap else ""
    (OUT / f"{name}.html").write_text(
        f"""<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="tokens.css"><link rel="stylesheet" href="cameras.css"></head>
<body><p class="dir">{title}</p><p class="dirsub">{sub}</p><div class="row4" style="{style}">{cols}</div></body></html>"""
    )


def chat_top(title):
    return top(title, f'<span class="ibtn">{ic("more")}</span>')


# ---------------------------------------------------------------- shared screens

def launcher():
    tiles = [
        ("Code", "code", ""), ("Jobs", "jobs", ""), ("Radio", "radio", ""),
        ("Ops", "ops", ""), ("jpanel", "panel", ""), ("Cast", "cast", "3 TVs idle"),
        ("Cameras", "cam", "2 · jerv 4m ago"), ("Home network", "net", ""), ("Image", "image", ""),
        ("Pet", "pet", ""), ("Settings", "settings", ""), ("GrowBot", "bot", ""),
    ]
    cells = "".join(
        f'<div class="tile{" hl" if t == "Cameras" else ""}">{ic(i)}<span>{t}</span>{f"<span class=sub>{s}</span>" if s else ""}</div>'
        for t, i, s in tiles
    )
    return phone(f"""<div class="lhead"><i></i></div><div style="height:18px"></div><div class="tgrid">{cells}</div>
<div class="callout abs"><b>Where it lives:</b> its own launcher tile, <b>Cameras</b>, beside Cast and Home network, placed
like any tile (long-press to move). The sub-line says how many cameras answer and when jerv last looked. Settings → Devices →
Cameras stays where cameras are added; the screen's empty state links there.</div>""")


def camera_card(name, still, ago, pos, last):
    return f"""<div class="card">{pic(still, tl=f'<span class="badge onimg mono">{pos}</span>', tr=f'<span class="badge onimg">{ago}</span>')}
<div class="row pad" style="padding:8px 6px 8px 14px"><div class="grow"><div class="tl row" style="gap:6px">{name}<span class="dot ok"></span></div>
<div class="micro dim3 ell">{last}</div></div>
<span class="ibtn">{ic("refresh")}</span><span class="ibtn">{ic("move")}</span><span class="ibtn">{ic("cast")}</span></div></div>"""


def chat_card(still, name, when, pos, actions):
    return f"""<div class="card">{pic(still)}<div class="pad" style="padding:9px 12px 10px">
<div class="row micro dim"><span class="row" style="gap:5px">{ic("cam", "ic s")}From camera <b style="color:var(--text)">{name}</b></span><span class="grow"></span><span class="mono dim3">{when} · {pos}</span></div>
<div class="row" style="gap:6px;margin-top:9px">{actions}</div></div></div>"""


def cast_sheet(title, opts, foot):
    return f"""<div class="scrim"></div><div class="sheet"><div class="grab"></div>
<div class="row"><span class="tl grow">{title}</span><span class="ibtn">{ic("x")}</span></div>
{opts}
<div class="card">
<div class="tv"><span class="check on">✓</span><div class="grow"><div class="sm">Living room TV</div><div class="micro dim3">Idle · ambient screen</div></div><span class="badge ok">ready</span></div>
<div class="tv"><span class="check"></span><div class="grow"><div class="sm">Bedroom TV</div><div class="micro dim3">Standby · a cast wakes it</div></div><span class="badge n">asleep</span></div>
<div class="tv"><span class="check"></span><div class="grow"><div class="sm dim">Kitchen display</div><div class="micro dim3">Playing YouTube · never covered</div></div><span class="badge amb">in use</span></div>
</div>{foot}</div>"""


# ---------------------------------------------------------------- A: camera wall

A1 = phone(top("Cameras", f'<span class="ibtn">{ic("refresh")}</span>') + f"""<div class="body">
<div class="segs"><b class="on">Cameras <span class="n">2</span></b><b>Activity <span class="n">9</span></b></div>
{camera_card("Porch", "porch-now", "2 min ago", "pan 48 · tilt 40", "jerv looked 14:32 · “Anyone at the door?”")}
{camera_card("Living room", "living-now", "4 min ago", "pan 40 · tilt 30", "Pet check task looked 14:30")}
<div class="micro dim3" style="text-align:center">Add or change a camera in Settings → Devices → Cameras</div>
</div>""")

A2 = phone(top("Cameras") + f"""<div class="body"><div class="segs"><b class="on">Cameras</b><b>Activity</b></div>
{camera_card("Porch", "porch-now", "2 min ago", "pan 48 · tilt 40", "")}</div>
<div class="scrim"></div><div class="sheet" style="top:96px">
<div class="grab"></div>
<div class="row"><span class="tl">Porch</span><span class="dot ok"></span><span class="micro dim3 grow">still every 3 s while open</span><span class="ibtn">{ic("x")}</span></div>
<div class="card" style="margin:0 -4px">{pic("porch-gate", tl='<span class="badge onimg">now</span>', extra='<span class="badge onimg" style="position:absolute;right:8px;top:8px">moving…</span>')}</div>
{axes(46, 20, pan_was=48)}
<div class="row" style="gap:16px;align-items:center;margin-top:2px">{dpad()}
<div class="grow" style="display:flex;flex-direction:column;gap:8px">
<div class="micro dim3">Step</div>
<div class="segs"><b>3%</b><b class="on">10%</b><b>25%</b></div>
<span class="btn block">{ic("refresh", "ic s")}Look again</span>
<span class="btn block">{ic("cast", "ic s")}Cast still</span></div></div>
<div class="micro dim3" style="margin-bottom:-6px">Saved views</div>
<div class="chips"><span class="chip on">{ic("pin", "ic s")}Gate</span><span class="chip">{ic("pin", "ic s")}Driveway</span><span class="chip">{ic("pin", "ic s")}Mailbox</span><span class="chip add">+ Save here</span></div>
</div>""")

A3 = phone(top("Cameras") + f"""<div class="body" style="gap:10px">
<div class="segs"><b>Cameras <span class="n">2</span></b><b class="on">Activity <span class="n">9</span></b></div>
<div class="chips"><span class="chip on">All</span><span class="chip">Porch</span><span class="chip">Living room</span><span class="chip">jerv</span><span class="chip">You</span></div>
<div class="sec">Today</div>
<div class="card">
{hrow("porch-now", "<b>Looked</b> · Porch", "14:32 · “Anyone at the door?”", "jerv")}
{hrow("living-now", "<b>Looked</b> · Living room", "14:30 · scheduled task", "task", "Pet check")}
{hrow("porch-gate", "<b>Looked</b> · Porch, at Gate", "14:02", "you")}
{hrow("move", "<b>Moved</b> Porch to pan 92 · tilt 45", "13:47 · “Is the car in…”", "jerv")}
{hrow("porch-drive", "<b>Looked</b> · Porch", "13:47 · “Is the car in…”", "jerv")}
{hrow("living-couch", "<b>Looked</b> · Living room", "12:10 · “Is the dog on…”", "jerv")}
</div>
<div class="sec">Yesterday</div>
<div class="card">{hrow("porch-night", "<b>Looked</b> · Porch", "22:41 · “Did I leave the…”", "jerv")}</div>
</div>""")

A4 = phone(chat_top("Is the car in the driveway?") + f"""<div class="body" style="gap:10px">
<div class="bubble-me">Is the car in the driveway?</div>
<div class="step">{ic("move", "ic s")}Moved a camera · Porch · to the driveway</div>
<div class="step">{ic("cam", "ic s")}Looked through a camera · Porch</div>
{chat_card("porch-drive", "Porch", "13:47", "pan 92 · tilt 45", f'<span class="btn" style="min-height:36px">{ic("expand", "ic s")}Open in Cameras</span><span class="btn" style="min-height:36px">{ic("cast", "ic s")}Cast</span>')}
<div class="reply">Yes, the red car is in the driveway, nose toward the street.</div></div>
{cast_sheet("Cast this still", "", f'<div class="row"><div class="segs grow"><b>15 s</b><b class="on">30 s</b><b>1 min</b></div></div><span class="btn pri block">{ic("cast", "ic s")}Cast to Living room TV</span>')}""")

page(
    "a-camera-wall",
    "A · Camera wall: a Cameras tile opening on every camera at once",
    "A launcher tile opens on a stacked wall of every camera's latest still (refreshed on open), each with Look again, "
    "Aim and Cast. Aim is a bottom sheet over the wall: a live-refreshing still, pan/tilt bars, a nudge pad with a step size, "
    "and saved views. An Activity tab lists what jerv, its tasks and you looked at and moved, each row opening its chat. "
    "A jerv still in a chat links back with Open in Cameras; casting reuses the Cast idle gate.",
    [
        ("0 · The launcher gains a Cameras tile.", launcher(), 390),
        ("1 · The wall: every camera's latest still. Refresh all top right.", A1, 390),
        ("2 · Aim sheet: pad, step, bars (amber tick = where it was), saved views.", A2, 390),
        ("3 · Activity: jerv's looks and moves across cameras; a row opens its chat.", A3, 390),
        ("4 · In a chat: jerv's still card; Cast uses the Cast screen's idle gate.", A4, 390),
    ],
    wrap=True,
)

# ---------------------------------------------------------------- B: viewfinder

SWITCH = '<div class="segs" style="flex:1;margin-right:4px"><b class="on">Porch</b><b>Living room</b></div>'
B_TOP = f'<div class="topbar" style="border:0"><span class="chev">‹</span>{SWITCH}<span class="ibtn">{ic("more")}</span></div>'
AIM_MARK = """<div style="position:absolute;left:62%;top:58%;width:40px;height:40px;margin:-20px;border:2px solid var(--steel);border-radius:50%"></div>
<div style="position:absolute;left:62%;top:58%;width:6px;height:6px;margin:-3px;background:var(--steel);border-radius:50%"></div>
<span class="badge steel" style="position:absolute;left:calc(62% + 26px);top:calc(58% - 10px);background:rgba(14,15,17,.8)">Aim here</span>"""


def range_strip(view_left, view_w, cam="porch"):
    pins = '<span class="pin" style="left:14%">Mailbox</span><span class="pin" style="left:50%">Gate</span><span class="pin" style="left:85%">Driveway</span>' if cam == "porch" else ""
    return f'<div class="range" style="background-image:url(img/{cam}-range.jpg)"><div class="view" style="left:{view_left}%;width:{view_w}%"></div>{pins}</div>'


B1 = phone(B_TOP + f"""{pic("porch-now", tl='<span class="badge onimg mono">pan 48 · tilt 40</span>', tr=f'<span class="badge onimg">{ic("refresh", "ic s")} 3 s ago</span>', extra=AIM_MARK)}
<div class="body" style="gap:12px;padding-top:12px">
{range_strip(36, 26)}
<div class="micro dim3" style="margin-top:-6px">Tap the picture or the strip to aim there · strip from this morning's sweep</div>
<div class="row" style="gap:14px">{dpad()}
<div class="grow" style="display:flex;flex-direction:column;gap:8px">
<span class="btn block">{ic("refresh", "ic s")}Look again</span>
<span class="btn block">{ic("chat", "ic s")}Ask jerv about this</span>
<span class="btn block">{ic("cast", "ic s")}Cast</span></div></div>
<div class="chips"><span class="chip">{ic("pin", "ic s")}Gate</span><span class="chip">{ic("pin", "ic s")}Driveway</span><span class="chip">{ic("pin", "ic s")}Mailbox</span><span class="chip add">+ Save view</span></div>
</div>
<div style="border-top:1px solid var(--border);padding:8px 16px 14px;background:var(--surface)"><div class="grab"></div>
<div class="row"><span class="sm grow" style="font-weight:500">{ic("clock", "ic s")} History <span class="dim3">· 7 today</span></span>
<div class="thumb" style="width:52px;background-image:url(img/porch-gate.jpg)"></div><div class="thumb" style="width:52px;background-image:url(img/porch-drive.jpg)"></div><div class="thumb" style="width:52px;background-image:url(img/porch-left.jpg)"></div></div></div>""")


def tile(still, t, kind, on=False):
    border = "outline:2px solid var(--steel);outline-offset:1px;" if on else ""
    k = {"jerv": "var(--violet)", "you": "var(--steel)", "task": "var(--amber)"}[kind]
    return f"""<div><div class="thumb" style="width:100%;{border}background-image:url(img/{still}.jpg)"></div>
<div class="row micro" style="gap:5px;margin-top:4px"><span class="dot" style="background:{k}"></span><span class="mono dim">{t}</span></div></div>"""


B2 = phone(B_TOP + f"""{pic("porch-drive", tl='<span class="badge onimg" style="color:var(--amber)">Then · 13:47 · jerv</span>', br=f'<span class="badge onimg">{ic("target", "ic s")} Aim back here</span>', cls="stale")}
<div class="sheet" style="top:282px;border-radius:20px 20px 0 0;gap:10px"><div class="grab"></div>
<div class="row"><span class="tl grow">History · Porch</span><span class="ibtn">{ic("x")}</span></div>
<div class="chips"><span class="chip on">All</span><span class="chip"><span class="dot" style="background:var(--violet)"></span>jerv</span><span class="chip"><span class="dot" style="background:var(--amber)"></span>Tasks</span><span class="chip"><span class="dot" style="background:var(--steel)"></span>You</span></div>
<div class="sec">Today</div>
<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px 8px">
{tile("porch-now", "14:32", "jerv")}{tile("porch-gate", "14:02", "you")}{tile("porch-drive", "13:47", "jerv", True)}
{tile("porch-left", "09:15", "task")}{tile("porch-gate", "08:30", "task")}{tile("porch-now", "07:58", "jerv")}</div>
<div class="card" style="margin-top:2px"><div class="hrow" style="padding:9px 12px"><div class="grow"><div class="sm">jerv moved to pan 92 · tilt 45, then looked</div>
<div class="micro dim3">in “Is the car in the driveway?” · 13:47</div></div><span class="btn" style="min-height:36px">{ic("chat", "ic s")}Open chat</span></div></div>
</div>""")

B3 = phone(B_TOP + f"""{pic("porch-now", tl='<span class="badge onimg mono">pan 48 · tilt 40</span>')}
<div class="body">{range_strip(36, 26)}</div>
{cast_sheet("Cast Porch", '<div class="segs"><b class="on">This still</b><b>Live view <span class="later">W3</span></b></div>', f'<div class="micro dim3">Live keeps playing on the TV until you stop it here or the TV is used.</div><span class="btn pri block">{ic("cast", "ic s")}Cast to Living room TV</span>')}""")

B4 = phone(chat_top("New chat") + f"""<div class="body" style="gap:10px">
<div class="callout">Ask jerv about this from the viewer opens a new chat (or the last one) with the still already attached, so jerv
reads the same picture you saw, not a fresh one.</div>
<div style="flex:1"></div>
<div class="bubble-me" style="padding:6px"><div class="thumb" style="width:200px;border-radius:10px;background-image:url(img/porch-gate.jpg)"></div>
<div style="padding:6px 6px 2px">Is that a package by the gate?</div></div>
<div class="step">{ic("image", "ic s")}Looked at the picture</div>
<div class="reply">No package. The thing by the left gate post is the recycling bin's lid. Want me to look again in a minute, or turn toward the porch steps?</div>
{chat_card("porch-gate", "Porch", "14:02", "pan 46 · tilt 20", f'<span class="btn" style="min-height:36px">{ic("expand", "ic s")}Open viewer</span><span class="btn" style="min-height:36px">{ic("cast", "ic s")}Cast</span>')}
</div>
<div class="composer"><span class="grow">Message jerv</span>{ic("clip")}{ic("send")}</div>""")

B5 = phone(f"""<div style="position:absolute;inset:0;background:#000 url(img/porch-now.jpg) center/cover"></div>
<div style="position:absolute;left:0;right:0;top:0;height:64px;background:linear-gradient(rgba(14,15,17,.7),transparent)"></div>
<div style="position:absolute;left:10px;top:8px;display:flex;align-items:center;gap:6px"><span class="chev" style="color:var(--text)">‹</span>
<span class="tl">Porch</span><span class="badge rose"><span class="dot live" style="width:6px;height:6px"></span>LIVE</span><span class="micro dim">RTSP via the box</span></div>
<div style="position:absolute;right:10px;top:6px;display:flex;gap:4px"><span class="ibtn" style="color:var(--text)">{ic("cast")}</span><span class="ibtn" style="color:var(--text)">{ic("cam")}</span><span class="ibtn" style="color:var(--text)">{ic("x")}</span></div>
<div style="position:absolute;left:16px;bottom:16px;opacity:.92">{dpad("sm")}</div>
<div style="position:absolute;right:16px;bottom:18px;display:flex;flex-direction:column;gap:8px;align-items:flex-end">
<div class="chips"><span class="chip" style="background:rgba(23,24,27,.85)">{ic("pin", "ic s")}Gate</span><span class="chip" style="background:rgba(23,24,27,.85)">{ic("pin", "ic s")}Driveway</span><span class="chip" style="background:rgba(23,24,27,.85)">{ic("pin", "ic s")}Mailbox</span></div>
<span class="badge onimg mono">pan 48 · tilt 40</span></div>""", "land")

page(
    "b-viewfinder",
    "B · Viewfinder: one camera, full width, aimed with the picture itself",
    "A Cameras tile opens straight on the last-used camera; a segmented switch swaps cameras. Tap the picture (or the range strip, "
    "the camera's whole pan travel stitched from a sweep) to aim there; the pad nudges, the chips are saved views. History is a "
    "drawer of this camera's stills, each one shown in the viewer as Then with Aim back here and Open chat. Ask jerv hands the "
    "still to a chat. Turned sideways it is a full-bleed live view (W3) with the pad floating.",
    [
        ("1 · Viewer: tap-to-aim mark, range strip with saved views, pad, ask, cast.", B1, 390),
        ("2 · History drawer: a contact sheet; the picked still shows above as Then.", B2, 390),
        ("3 · Cast: this still now, live view when W3 lands; Cast's idle gate.", B3, 390),
        ("4 · Ask jerv about this: the chat opens with the viewer's still attached.", B4, 390),
        ("5 · Sideways (W3): full-bleed live view, pad and views floating.", B5, 820),
    ],
    wrap=True,
)

# ---------------------------------------------------------------- C: folded in


def edge(side, pos):
    return f'<span style="position:absolute;{pos};width:40px;height:40px;border-radius:50%;background:rgba(14,15,17,.62);display:grid;place-items:center;color:var(--text)">{ic(side)}</span>'


C_ARROWS = edge("left", "left:8px;top:calc(50% - 20px)") + edge("right", "right:8px;top:calc(50% - 20px)") + edge("up", "left:calc(50% - 20px);top:8px") + edge("down", "left:calc(50% - 20px);bottom:8px")

C1 = phone(chat_top("Anyone at the door?") + f"""<div class="body" style="gap:10px">
<div class="bubble-me">Anyone at the door?</div>
<div class="step">{ic("cam", "ic s")}Looked through a camera · Porch</div>
<div class="card">{pic("porch-now", extra=C_ARROWS)}
<div class="pad" style="padding:9px 12px 10px"><div class="row micro dim"><span class="row" style="gap:5px">{ic("cam", "ic s")}Porch</span><span class="badge steel">you moved it · live in this card</span><span class="grow"></span><span class="mono dim3">pan 48</span></div>
<div class="row" style="gap:6px;margin-top:9px"><span class="btn" style="min-height:36px;padding:0 10px">{ic("home", "ic s")}</span><span class="btn" style="min-height:36px">{ic("refresh", "ic s")}Again</span>
<span class="chip" style="height:36px">Gate</span><span class="chip" style="height:36px">Driveway</span><span class="grow"></span><span class="btn" style="min-height:36px;padding:0 10px">{ic("cast", "ic s")}</span></div></div></div>
<div class="reply">Nobody's at the door. The gate is shut and the path is clear.</div>
<div class="callout">Arrows on the card turn the camera and refresh the card in place, with no turn sent. jerv is told on your next message (“you turned Porch to pan 48”).</div>
</div>
<div class="composer"><span class="grow">Message jerv</span>{ic("clip")}{ic("send")}</div>""")

C2 = phone(f"""<div style="position:absolute;inset:0;background:#000"></div>
<div style="position:relative;display:flex;align-items:center;padding:8px 6px"><span class="ibtn" style="color:var(--text)">{ic("x")}</span><span class="tl grow">Porch · 14:32</span><span class="ibtn" style="color:var(--text)">{ic("more")}</span></div>
<div style="position:relative;margin-top:120px">{pic("porch-now")}</div>
<div style="position:relative;padding:14px 16px 0">{axes(48, 40)}</div>
<div style="position:absolute;left:0;right:0;bottom:0;padding:14px 16px 18px;border-top:1px solid var(--border);background:var(--surface);display:flex;flex-direction:column;gap:12px">
<div class="micro dim3">This camera in this chat</div>
<div class="row" style="gap:8px"><div class="thumb" style="width:72px;background-image:url(img/porch-drive.jpg)"></div><div class="thumb" style="width:72px;background-image:url(img/porch-gate.jpg)"></div><div class="thumb" style="width:72px;outline:2px solid var(--steel);background-image:url(img/porch-now.jpg)"></div></div>
<div class="row" style="gap:14px">{dpad("sm")}<div class="grow" style="display:flex;flex-direction:column;gap:8px"><span class="btn block">{ic("refresh", "ic s")}Look again</span><span class="btn block">{ic("cast", "ic s")}Cast still</span><span class="btn block">{ic("pin", "ic s")}Save this view</span></div></div>
</div>""")

C3 = phone(top("Devices") + f"""<div class="body" style="gap:10px">
<div class="card pad" style="display:flex;flex-direction:column;gap:10px">
<div class="row"><span class="tl grow">Cameras</span><span class="badge ok"><span class="dot ok" style="width:6px;height:6px"></span>2 set up</span></div>
<div class="row" style="gap:10px"><div class="thumb" style="width:110px;background-image:url(img/porch-now.jpg)"></div><div class="grow"><div class="sm"><b>Porch</b></div><div class="micro dim3">192.168.1.40 · 2 min ago</div><div class="micro dim3">Views: Gate, Driveway, Mailbox</div></div></div>
<div class="row" style="gap:6px"><span class="btn" style="min-height:36px">Look</span><span class="btn" style="min-height:36px">Views</span><span class="btn" style="min-height:36px">Edit</span><span class="btn" style="min-height:36px">Remove</span></div>
<div style="border-top:1px solid var(--border)"></div>
<div class="row" style="gap:10px"><div class="thumb" style="width:110px;background-image:url(img/living-now.jpg)"></div><div class="grow"><div class="sm"><b>Living room</b></div><div class="micro dim3">192.168.1.41 · 4 min ago</div><div class="micro dim3">Views: Couch, TV</div></div></div>
<div class="row" style="gap:6px"><span class="btn" style="min-height:36px">Look</span><span class="btn" style="min-height:36px">Views</span><span class="btn" style="min-height:36px">Edit</span><span class="btn" style="min-height:36px">Remove</span></div>
<span class="btn ghost block">Add a camera</span>
</div>
<div class="sec">What jerv saw</div>
<div class="card">
{hrow("porch-now", "Porch", "14:32 · “Anyone at the door?”", "jerv")}
{hrow("living-now", "Living room", "14:30 · scheduled task", "task", "Pet check")}
{hrow("porch-drive", "Porch · moved first", "13:47 · “Is the car in…”", "jerv")}
</div></div>""")

C4 = phone(top("Cast") + f"""<div class="body" style="gap:10px">
<div class="segs"><b class="on">Send</b><b>TVs</b><b>Sent</b></div>
<div class="sec">Picture</div>
<div class="segs"><b>Photo</b><b>Draw</b><b class="on">{ic("cam", "ic s")}Camera</b></div>
<div class="chips"><span class="chip on">Porch</span><span class="chip">Living room</span><span class="chip add">Live <span class="later">W3</span></span></div>
<div class="card">{pic("porch-now", tl='<span class="badge onimg">taken now</span>', tr=f'<span class="badge onimg">{ic("refresh", "ic s")}</span>')}</div>
<div class="card pad sm dim">Title <span style="color:var(--text);margin-left:8px">Porch, right now</span></div>
<div class="sec">To</div>
<div class="card"><div class="tv"><span class="check on">✓</span><div class="grow"><div class="sm">Living room TV</div><div class="micro dim3">Idle · ambient screen</div></div><span class="badge ok">ready</span></div>
<div class="tv"><span class="check"></span><div class="grow"><div class="sm dim">Kitchen display</div><div class="micro dim3">Playing · never covered</div></div><span class="badge amb">in use</span></div></div>
<span class="btn pri block">{ic("cast", "ic s")}Cast</span>
</div>""")

page(
    "c-folded-in",
    "C · Folded in: no new screen; cameras live in the chat, Settings and Cast",
    "No launcher tile. jerv's camera card becomes the remote: arrows on the still turn the camera and refresh the card in place, "
    "Again and the saved views sit under it, and a tap opens the shared image viewer with a pad and this chat's earlier stills from "
    "that camera. Settings → Devices → Cameras gains a thumbnail, Look, saved views and a short What jerv saw. The Cast screen's "
    "picture source gains Camera. A glance always starts from a chat or from Settings.",
    [
        ("1 · The chat card is the remote: edge arrows, home, again, views, cast.", C1, 390),
        ("2 · Tap the still: the image viewer with a pad and this chat's stills.", C2, 390),
        ("3 · Settings → Devices → Cameras: thumbs, Look, views, What jerv saw.", C3, 390),
        ("4 · Cast screen: a Camera picture source beside Photo and Draw.", C4, 390),
    ],
)

# ---------------------------------------------------------------- overview

OV = [
    ("A · Camera wall", A1, "Every camera at a glance, aim in a sheet, Activity tab. Best for many cameras; with two, the wall is two cards and aiming is always one sheet away."),
    ("B · Viewfinder (recommended)", B1, "One camera big, aimed by tapping the picture or the range strip, history in a drawer. Best for actually steering; a second camera is one tap on the switch."),
    ("C · Folded in", C1, "No new screen: the chat card is the remote, Settings and Cast gain camera bits. Least to build; no quick glance without a chat, and history is scattered."),
]
cols = "".join(f'<div><p class="dir" style="font-size:18px;margin:0 0 4px 6px">{t}</p><p class="cap" style="min-height:56px">{d}</p>{h}</div>' for t, h, d in OV)
(OUT / "overview.html").write_text(
    f"""<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><title>Camera screens · overview</title>
<link rel="stylesheet" href="tokens.css"><link rel="stylesheet" href="cameras.css"></head>
<body style="width:1290px;display:inline-block"><p class="dir">Camera screens in the PWA · three directions</p>
<p class="dirsub">The first screen of each direction. Stills now; live view, motion and live casting are W3 of docs/plans/LAN_CAMERAS_PLAN.md.</p>
<div class="row4">{cols}</div></body></html>"""
)
print("ok")
