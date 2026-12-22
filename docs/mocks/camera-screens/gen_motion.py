"""Builds the motion-alert mocks (zones, an alert, the events timeline, detection settings)
and their overview, reusing gen.py's helpers and B's viewer chrome. Stills come from
gen_images.py and motion_images.py; render.js turns each page into a 2x PNG."""

import gen as G
from gen import ic, img, phone, top

OUT = G.OUT

G.I.update({
    "bell": '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 21h4"/>',
    "eyeoff": '<path d="M3 3l18 18"/><path d="M10.6 6.1A9 9 0 0 1 21 12a14 14 0 0 1-2.4 3.2M6.4 7.5A14 14 0 0 0 3 12s3 6 9 6a8 8 0 0 0 3.4-.8"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "shape": '<path d="M5 6l12-2 3 11-9 5-7-6z"/><circle cx="5" cy="6" r="1.4"/><circle cx="17" cy="4" r="1.4"/><circle cx="20" cy="15" r="1.4"/>',
    "box": '<rect x="4" y="5" width="16" height="14" rx="1"/>',
    "undo": '<path d="M9 7L4 12l5 5"/><path d="M4 12h10a6 6 0 0 1 0 12"/>',
    "moon": '<path d="M20 14A8 8 0 1 1 10 4a6 6 0 0 0 10 10z"/>',
    "phone": '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    "tv": '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    "play": '<path d="M8 5l11 7-11 7z"/>',
    "trash": '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    "check": '<path d="M5 12l5 5 9-10"/>',
})

PATH = [(45, 63), (59, 63), (78, 100), (28, 100)]
LAWN = [(0, 64), (40, 64), (31, 91), (0, 91)]
STREET = [(0, 42), (100, 42), (100, 63), (0, 63)]
# Each object's box as percents of the still, printed by motion_images.py.
BOX = {
    "porch-person": (49.5, 38.9, 5.4, 32.2, "Person 91%"),
    "porch-package": (50.8, 77.8, 6.2, 7.8, "Package"),
    "porch-car": (17.6, 43.3, 23.8, 20.0, "Vehicle 88%"),
    "porch-cat": (17.0, 69.6, 9.4, 8.2, "Animal 76%"),
    "porch-night-person": (54.5, 47.8, 6.2, 36.7, "Person 84%"),
    "living-dog-couch": (53.8, 44.4, 21.9, 15.6, "Animal 93%"),
}


def poly(pts):
    return " ".join(f"{x},{y}" for x, y in pts)


HATCH = ('<defs><pattern id="h" width="1.6" height="2.8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
         '<rect width="0.5" height="2.8" fill="rgba(200,203,208,.42)"/></pattern></defs>')


def zones(items, extra=""):
    """items: (kind, pts, opts). kind w = watch, i = ignore, nw = watch being drawn (open)."""
    s = [f'<svg class="zones" viewBox="0 0 100 100" preserveAspectRatio="none">{HATCH}']
    for kind, pts, sel in items:
        sw = 2.6 if sel else 1.6
        if kind == "w":
            s.append(f'<polygon points="{poly(pts)}" fill="rgba(127,167,201,{0.26 if sel else 0.16})" stroke="#7fa7c9" stroke-width="{sw}" vector-effect="non-scaling-stroke"/>')
        elif kind == "i":
            s.append(f'<polygon points="{poly(pts)}" fill="url(#h)" stroke="#9a9da3" stroke-width="{sw}" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/>')
        elif kind == "nw":
            s.append(f'<polygon points="{poly(pts)}" fill="rgba(127,167,201,.12)" stroke="none"/>')
            s.append(f'<polyline points="{poly(pts)}" fill="none" stroke="#7fa7c9" stroke-width="2.2" vector-effect="non-scaling-stroke"/>')
            s.append(f'<polyline points="{poly([pts[-1], pts[0]])}" fill="none" stroke="#7fa7c9" stroke-width="1.6" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>')
    s.append("</svg>")
    return "".join(s) + extra


def zl(x, y, text, kind="w"):
    return f'<span class="zl {kind}" style="left:{x}%;top:{y}%">{text}</span>'


def handles(pts, kind="", first=False):
    return "".join(f'<span class="hd {kind}{" first" if first and i == 0 else ""}" style="left:{x}%;top:{y}%"></span>' for i, (x, y) in enumerate(pts))


def det(name, label=True):
    x, y, w, h, t = BOX[name]
    return f'<div class="det" style="left:{x}%;top:{y}%;width:{w}%;height:{h}%">{f"<b>{t}</b>" if label else ""}</div>'


def ethumb(name, box=True):
    return f'<div class="ethumb" style="background-image:url({img(name)})">{det(name, False) if box and name in BOX else ""}</div>'


def pic(name, inner="", tl="", tr="", br="", cls=""):
    return G.pic(name, tl=tl, tr=tr, br=br, extra=inner, cls=cls)


def tog(on=True):
    return f'<span class="tog{" on" if on else ""}"></span>'


def radio(on=False):
    return f'<span class="radio{" on" if on else ""}"></span>'


def chip(t, on=False, icon=None):
    i = ic(icon, "ic s") if icon else ""
    return f'<span class="chip{" on" if on else ""}">{i}{t}</span>'


def page(name, title, sub, screens, width=1720):
    cols = "".join(f'<div><p class="cap" style="width:{w}px">{cap}</p>{html}</div>' for cap, html, w in screens)
    (OUT / f"{name}.html").write_text(
        f"""<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="tokens.css"><link rel="stylesheet" href="cameras.css"><link rel="stylesheet" href="motion.css"></head>
<body style="width:{width}px"><p class="dir">{title}</p><p class="dirsub">{sub}</p><div class="row4" style="flex-wrap:wrap;row-gap:30px">{cols}</div></body></html>"""
    )


DONE = '<span class="btn pri" style="min-height:36px;padding:0 14px">Done</span>'
VIEW_NOTE = f"""<div class="row micro dim" style="padding:8px 16px 0;gap:6px">{ic("pin", "ic s")}<span>Zones for the <b style="color:var(--text)">Gate</b> view.
Porch stays at Gate while you edit.</span></div>"""

# ---------------------------------------------------------------- (a) zones

NEW_W = [(45, 63), (59, 63), (78, 99), (36, 99)]
Z1 = phone(top("Zones · Porch", DONE) + VIEW_NOTE + f"""<div style="padding:8px 0 0">{pic("porch-now", zones(
    [("i", STREET, False), ("w", LAWN, False), ("nw", NEW_W, True)],
    zl(2, 44, f'{ic("eyeoff", "ic s")}Street', "i") + zl(2, 66, "Front lawn") + handles(NEW_W, first=True)
    + zl(62, 66, "Tap the first dot to close", "new")))}</div>
<div class="body" style="gap:10px">
<div class="row" style="gap:8px"><div class="segs grow"><b class="on">{ic("eye", "ic s")}Watch</b><b>{ic("eyeoff", "ic s")}Ignore</b></div>
<div class="segs" style="flex:none"><b class="on" style="padding:0 10px">{ic("shape", "ic s")}</b><b style="padding:0 10px">{ic("box", "ic s")}</b></div>
<span class="ibtn" style="border:1px solid var(--border)">{ic("undo")}</span></div>
<div class="micro dim3">Tap to add corners. A zone counts where an object stands, so draw the ground, not the air above it.</div>
<div class="sec">Zones at Gate</div>
<div class="card">
<div class="srow"><span style="color:var(--steel-text);display:flex">{ic("shape")}</span><div class="grow"><div class="sm">New zone</div><div class="micro dim3">drawing · 4 corners</div></div></div>
<div class="srow"><span style="color:var(--steel-text);display:flex">{ic("shape")}</span><div class="grow"><div class="sm">Front lawn</div><div class="micro dim3">Watch · Animal, Person · just log</div></div>{tog()}</div>
<div class="srow"><span class="dim" style="display:flex">{ic("eyeoff")}</span><div class="grow"><div class="sm">Street</div><div class="micro dim3">Ignore · everything</div></div>{tog()}</div>
</div>
<div class="micro dim3">Driveway and Mailbox have no zones: nothing is watched while Porch points there.</div>
</div>""")

DOTS = "".join(f'<span class="mdot" style="left:{x}%;top:{y}%"></span>' for x, y in [
    (6, 52), (11, 50), (14, 55), (19, 51), (24, 53), (27, 49), (33, 52), (38, 54), (43, 50), (52, 51), (57, 53), (63, 50),
    (68, 52), (72, 55), (77, 51), (83, 53), (88, 50), (93, 52), (97, 54), (30, 57), (66, 58), (8, 58), (47, 56), (85, 58),
    (21, 78), (52, 75), (50, 68), (12, 20), (40, 18)])
NEW_I = [(0, 42), (100, 42), (100, 63), (0, 63)]
Z2 = phone(top("Zones · Porch", DONE) + VIEW_NOTE + f"""<div style="padding:8px 0 0">{pic("porch-now", zones(
    [("w", PATH, False), ("w", LAWN, False), ("i", NEW_I, True)],
    DOTS + handles([(1.5, 42), (98.5, 42), (98.5, 63), (1.5, 63)], "i") + zl(36, 33, f'{ic("eyeoff", "ic s")}New ignore zone', "new")
    + zl(46, 88, "Path &amp; gate") + zl(2, 82, "Front lawn")))}</div>
<div class="body" style="gap:10px">
<div class="row" style="gap:8px"><div class="segs grow"><b>{ic("eye", "ic s")}Watch</b><b class="on">{ic("eyeoff", "ic s")}Ignore</b></div>
<div class="segs" style="flex:none"><b style="padding:0 10px">{ic("shape", "ic s")}</b><b class="on" style="padding:0 10px">{ic("box", "ic s")}</b></div>
<span class="ibtn" style="border:1px solid var(--border)">{ic("undo")}</span></div>
<div class="row micro dim"><span class="mdot" style="position:static;margin:0;flex:none"></span><span class="grow">Today's motion · 212 · most of it on the street</span>{tog()}</div>
<div class="lbl">Name</div><div class="field">Street</div>
<div class="lbl">Ignore</div>
<div class="chips">{chip("Everything", True)}{chip("Only vehicles")}{chip("Only shadows and light")}</div>
<div class="micro dim3">Motion here never reaches the detector. Someone who walks from the street onto the path is still seen on the path.</div>
<span class="btn pri block">Save zone</span>
</div>""")

Z3 = phone(top("Zones · Porch", DONE) + f"""<div>{pic("porch-now", zones(
    [("i", STREET, False), ("w", LAWN, False), ("w", PATH, True)], handles(PATH)))}</div>
<div class="sheet" style="top:276px;gap:9px"><div class="grab"></div>
<div class="row"><span style="color:var(--steel-text);display:flex">{ic("shape")}</span><span class="tl grow">Path &amp; gate</span><span class="badge steel">Watch</span><span class="ibtn">{ic("x")}</span></div>
<div class="lbl">Alert on</div>
<div class="chips">{chip("Person", True, "check")}{chip("Package", True, "check")}{chip("Animal")}{chip("Vehicle")}</div>
<div class="lbl">Only if it stays</div>
<div class="segs"><b>Any</b><b class="on">2 s</b><b>5 s</b><b>30 s</b></div>
<div class="lbl">When</div>
<div class="segs"><b class="on">Always</b><b>Set hours</b></div>
<div class="lbl">Then</div>
<div class="card">
<div class="srow">{radio(True)}<div class="grow"><div class="sm">Wake jerv with the still</div><div class="micro dim3">jerv looks and decides whether to tell you</div></div></div>
<div class="srow">{radio()}<div class="grow"><div class="sm">Tell me straight away</div><div class="micro dim3">no jerv, just “Person at Path &amp; gate”</div></div></div>
<div class="srow">{radio()}<div class="grow"><div class="sm">Just log it</div><div class="micro dim3">shows in Events, nobody is told</div></div></div>
</div>
<div class="row" style="gap:8px"><span class="btn ghost" style="color:var(--danger-text)">{ic("trash", "ic s")}Delete</span><span class="btn pri grow">Save</span></div>
</div>""")

Z4 = phone(G.B_TOP + f"""{pic("porch-drive", tl='<span class="badge onimg mono">pan 92 · tilt 45 · Driveway</span>', tr=f'<span class="badge onimg">{ic("refresh", "ic s")} 2 s ago</span>')}
<div class="body" style="gap:12px;padding-top:12px">
<div class="banner"><div class="row sm" style="gap:6px;color:var(--warn-text);font-weight:500">{ic("eyeoff", "ic s")}Not watching right now</div>
<div class="micro" style="color:var(--text-2);line-height:1.45">Porch is at Driveway. Its zones are drawn on the Gate view, so alerts are paused. Back to Gate in <b class="mono" style="color:var(--text)">1:40</b> if nobody aims it.</div>
<div class="row" style="gap:8px"><span class="btn" style="min-height:36px;flex:1">{ic("home", "ic s")}Go back now</span><span class="btn" style="min-height:36px;flex:1">Stay 30 min</span></div></div>
{G.range_strip(78, 26)}
<div class="chips"><span class="chip">{ic("eye", "ic s")}Gate · watch</span><span class="chip on">{ic("pin", "ic s")}Driveway</span><span class="chip">{ic("pin", "ic s")}Mailbox</span><span class="chip add">+ Save view</span></div>
<div class="callout"><b>Zones follow a saved view.</b> Each camera has one watch view, which is also where it parks after a restart.
A move by you or jerv pauses detection (the camera mutes its own motion while the motors run), and Porch goes back after 2 idle minutes.
jerv is told too: “Porch is off watch until 14:52.” A view can get its own zones later; only the one the camera is at is live.</div>
</div>""")

page("motion-zones", "Motion zones: drawn on the picture, tied to a saved view",
     "The ⋯ menu in the viewer (or Settings → Devices → Cameras → Zones) opens the editor on the camera's watch view. Watch zones (steel) "
     "say where to look and what counts; ignore zones (hatched) drop motion before any detector runs. Draw a shape corner by corner or drag "
     "a box; today's motion as dots shows what to ignore. Each watch zone has its own rules. Because the camera turns, zones belong to a "
     "saved view and pause when it points elsewhere.",
     [("1 · Drawing a watch zone: tap corners, tap the first one to close.", Z1, 390),
      ("2 · Dragging an ignore box over the street, with today's motion as dots.", Z2, 390),
      ("3 · A watch zone's rules: what, how long, when, and who hears.", Z3, 390),
      ("4 · Aimed away from the watch view: paused, with the way back.", Z4, 390)])

# ---------------------------------------------------------------- (b) alert

L1 = phone(f"""<div class="lock"></div><div style="position:relative;display:flex;flex-direction:column;height:100%">
<div class="ltime">14:43</div><div class="ldate">Tuesday 22 December</div>
<div style="flex:1"></div>
<div style="display:flex;flex-direction:column;gap:8px;padding:0 10px 30px">
<div class="ncard"><div class="app"><span class="appic">j</span>jBrain · Porch<span style="flex:1"></span>1 min ago</div>
<div class="row" style="align-items:flex-start"><div class="grow"><div class="t">Box left on the path</div>
<div class="b">jerv: The person at 14:41 left a box by the gate and walked off.</div></div>
<div class="ethumb" style="width:64px;background-image:url({img("porch-package")})">{det("porch-package", False)}</div></div></div>
<div class="ncard"><div class="app"><span class="appic">j</span>jBrain · Porch<span style="flex:1"></span>2 min ago</div>
<div class="t">Someone at the gate</div>
<div class="b">jerv: A person in a brown jacket at the gate, holding a box. Not anyone I know.</div>
<div class="big" style="background-image:url({img("porch-person")})">{det("porch-person")}</div>
<div class="acts"><span>Look live</span><span>Ask jerv</span><span>Dismiss</span></div></div>
<div class="callout" style="background:rgba(17,19,23,.92)">The owner app's own notifications (no FCM): the still and jerv's one line, so most alerts are read without opening anything.
A zone set to <b>Tell me straight away</b> sends “Person at Path &amp; gate” instead.</div>
</div></div>""")

A_TOP = top("Porch · 14:41", f'<span class="ibtn">{ic("more")}</span>')
A2 = phone(A_TOP + f"""{pic("porch-person", zones([("w", PATH, True)], det("porch-person") + zl(29, 90, "Path &amp; gate")),
    tl='<span class="badge onimg mono">14:41:09</span>')}
<div class="body" style="gap:10px;padding-top:10px">
<div class="row" style="gap:6px">{''.join(f'<div class="grow"><div class="ethumb" style="width:100%;{"outline:2px solid var(--amber);" if t == "14:41:09" else ""}background-image:url({img(n)})"></div><div class="micro mono dim3" style="margin-top:3px">{t}</div></div>' for n, t in [("porch-now", "14:41:03"), ("porch-person", "14:41:09"), ("porch-person", "14:41:40"), ("porch-package", "14:42:30")])}</div>
<div class="row" style="gap:6px;flex-wrap:wrap"><span class="badge" style="background:var(--amber-tint);color:var(--warn-text)">Person</span><span class="badge steel">Path &amp; gate</span><span class="badge vio">woke jerv</span><span class="micro dim3">told your phone and Kitchen panel</span></div>
<div class="card pad" style="display:flex;flex-direction:column;gap:6px"><div class="row micro" style="gap:5px"><span class="who jerv">{ic("bot", "ic s")}jerv looked</span><span class="dim3">14:41:12</span></div>
<div class="reply" style="font-size:var(--fs-body)">A person in a brown jacket at the gate, holding a box. Not anyone I know. I told you because it's a person on the path.</div></div>
<div class="row" style="gap:8px"><span class="btn pri grow">{ic("play", "ic s")}Look live</span><span class="btn grow">{ic("chat", "ic s")}Ask jerv</span><span class="btn">Dismiss</span></div>
<span class="btn ghost block" style="color:var(--text-2)">{ic("eyeoff", "ic s")}Not interesting: ignore things like this</span>
</div>""")

A3 = phone(A_TOP + f"""{pic("porch-person", zones([("w", PATH, True)], det("porch-person")))}
<div class="scrim" style="top:0"></div>
<div class="sheet" style="top:226px;gap:10px"><div class="grab"></div>
<div class="row"><span class="tl grow">Ignore things like this</span><span class="ibtn">{ic("x")}</span></div>
<div class="card">
<div class="srow">{radio(True)}<div class="grow"><div class="sm">People on Path &amp; gate, for a while</div><div class="micro dim3">still logged, nobody told</div></div></div>
<div style="padding:0 14px 12px 44px"><div class="segs"><b class="on">1 hour</b><b>Rest of today</b><b>14:00–15:00 daily</b></div></div>
<div class="srow">{radio()}<div class="grow"><div class="sm">Anything in this spot</div><div class="micro dim3">makes an ignore zone from this box</div></div>
<div class="ethumb" style="width:64px;background-image:url({img("porch-person")})"><div style="position:absolute;left:44%;top:30%;width:18%;height:60%;border:1.5px dashed var(--text-2);background:repeating-linear-gradient(45deg,rgba(200,203,208,.4) 0 2px,transparent 2px 5px)"></div></div></div>
<div class="srow">{radio()}<div class="grow"><div class="sm">People on Path &amp; gate: just log</div><div class="micro dim3">changes the zone's rule for good</div></div></div>
</div>
<div class="lbl">Tell jerv why (optional)</div>
<div class="field dim3">e.g. the mail carrier comes about 2 pm</div>
<div class="micro dim3">jerv keeps the reason and uses it next time it is woken here.</div>
<span class="btn pri block">Save</span>
</div>""")

A4 = phone(G.chat_top("Camera alerts") + f"""<div class="body" style="gap:10px">
<div class="callout">jerv's woken turns land in one <b>Camera alerts</b> chat, so its choices are easy to check. Each turn gets the still,
the zone and its rule, and decides: tell, stay quiet, or look again.</div>
<div class="step">{ic("eye", "ic s")}Woken by Porch · Person at Path &amp; gate · 23:12 · quiet hours</div>
<div class="row" style="gap:10px;align-items:flex-start"><div class="ethumb" style="width:110px;background-image:url({img("porch-night-person")})">{det("porch-night-person", False)}</div>
<div class="reply grow" style="font-size:var(--fs-secondary)">Someone walking past the gate. They kept going. Quiet hours and no stop, so I did not wake you.</div></div>
<div><span class="badge n">stayed quiet</span></div>
<div class="step" style="margin-top:6px">{ic("eye", "ic s")}Woken by Porch · Person at Path &amp; gate · 14:41</div>
<div class="row" style="gap:10px;align-items:flex-start"><div class="ethumb" style="width:110px;background-image:url({img("porch-person")})">{det("porch-person", False)}</div>
<div class="reply grow" style="font-size:var(--fs-secondary)">A person at the gate, holding a box. Not anyone I know.</div></div>
<div class="row" style="gap:6px"><span class="badge vio">told you</span><span class="badge vio">Kitchen panel</span></div>
<div class="step" style="margin-top:6px">{ic("eye", "ic s")}Woken by Porch · Package at Path &amp; gate · 14:42</div>
<div class="step">{ic("cam", "ic s")}Looked through a camera · Porch</div>
<div class="reply" style="font-size:var(--fs-secondary)">The box is on the path and the person has gone. Told you.</div>
</div>
<div class="composer"><span class="grow">Message jerv</span>{ic("clip")}{ic("send")}</div>""")

page("motion-alert", "Motion alert: from the lock screen to the still",
     "Only events that pass the zones and rules reach anyone. A woken jerv writes the one line on the phone, with the still and the box. "
     "Tapping opens the event: the frames around it, the zone it hit, what jerv said, and Look live, Ask jerv, Dismiss. "
     "Not interesting offers three plain ways to stop it happening again. In direction A or C this same screen opens from the Activity tab "
     "or the image viewer.",
     [("1 · Lock screen: jerv's line, the still with the box, three actions.", L1, 390),
      ("2 · Tapped: the event with frames, zone, jerv's take and the actions.", A2, 390),
      ("3 · Not interesting: snooze, ignore the spot, or change the rule.", A3, 390),
      ("4 · The Camera alerts chat: every time jerv was woken, and what it chose.", A4, 390)])

# ---------------------------------------------------------------- (c) events

HOURS = [0, 2, 1, 0, 0, 0, 3, 9, 14, 11, 8, 12, 10, 16, 13, 6, 0, 0, 0, 0, 0, 0, 0, 1]
WOKE = {9, 14}
DAY = "".join(f'<i class="{"w" if h in WOKE else ""}" style="height:{max(2, v * 1.8)}px;{"background:var(--text-3)" if v else ""}"></i>' for h, v in enumerate(HOURS))


def ev(name, what, zone, outcome, t, kind):
    col = {"woke": "badge vio", "log": "badge n", "drop": "badge n"}[kind]
    return f"""<div class="erow">{ethumb(name)}<div class="grow"><div class="sm ell"><b>{what}</b> · {zone}</div>
<div class="row" style="gap:6px;margin-top:3px"><span class="{col}">{outcome}</span><span class="micro mono dim3">{t}</span></div></div><span class="dim3">›</span></div>"""


E1 = phone(G.B_TOP + f"""{pic("porch-person", det("porch-person"), tl='<span class="badge onimg" style="color:var(--amber)">Then · 14:41 · woke jerv</span>', br=f'<span class="badge onimg">{ic("play", "ic s")} Look live</span>', cls="stale")}
<div class="sheet" style="top:282px;border-radius:20px 20px 0 0;gap:10px"><div class="grab"></div>
<div class="segs"><b>Looks <span class="n">7</span></b><b class="on">Events <span class="n">14</span></b></div>
<div class="card pad" style="display:flex;flex-direction:column;gap:10px">
<div class="funnel micro dim3"><div><b style="color:var(--text-2)">212</b>motion</div><div><b style="color:var(--text-2)">198</b>dropped</div><div><b>11</b>logged</div><div><b style="color:var(--violet-text)">3</b>woke jerv</div></div>
<div class="day">{DAY}</div><div class="row micro mono dim3" style="justify-content:space-between;margin-top:-6px"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div></div>
<div class="chips">{chip("All", True)}{chip('<span class="dot" style="background:var(--violet)"></span>Woke jerv')}{chip("Logged")}{chip("Dropped")}</div>
<div class="card">
{ev("porch-package", "Package", "Path &amp; gate", "woke jerv · told you", "14:42", "woke")}
{ev("porch-person", "Person", "Path &amp; gate", "woke jerv · told you", "14:41", "woke")}
<div class="erow"><div class="mv" style="width:84px">{ic("eyeoff")}</div><div class="grow"><div class="sm"><b>64 dropped</b> · 11:05 to 14:40</div>
<div class="micro dim3" style="margin-top:3px">Street 51 · nothing found 11 · camera moving 2</div></div><span class="dim3">›</span></div>
{ev("porch-cat", "Animal", "Front lawn", "logged", "11:05", "log")}
</div></div>""")

REASONS = [("Street (ignore zone)", 151), ("Nothing found", 38), ("Camera moving", 6), ("Too short (under 2 s)", 3)]
E2 = phone(top("Dropped · Porch · today") + f"""{pic("porch-now", zones([("i", STREET, False), ("w", PATH, False), ("w", LAWN, False)], DOTS), tl='<span class="badge onimg">198 dropped, as dots</span>')}
<div class="body" style="gap:10px">
<div class="sec">Why</div>
<div class="card pad" style="display:flex;flex-direction:column;gap:10px">
{''.join(f'<div><div class="row sm"><span class="grow">{r}</span><span class="mono dim">{n}</span></div><div class="bar" style="margin-top:5px"><i style="width:{n / 151 * 100:.0f}%"></i></div></div>' for r, n in REASONS)}
</div>
<div class="sec">Some of them</div>
<div class="card">
{ev("porch-car", "Vehicle", "Street", "ignore zone", "13:20", "drop")}
{ev("porch-gate", "Motion", "Path &amp; gate", "nothing found", "12:47", "drop")}
{ev("porch-drive", "Motion", "off watch view", "camera moving · jerv aimed it", "13:47", "drop")}
</div>
<div class="micro dim3">Stills of dropped motion are kept a day, so a miss can be checked. Nothing here woke jerv.</div>
<span class="btn block">{ic("shape", "ic s")}Edit zones</span>
</div>""")

page("motion-events", "Events: what the camera noticed, and what got through",
     "B's history drawer gains an Events tab beside Looks. A count line says how much motion was dropped before any model saw it, how much "
     "was logged and how much woke jerv, over a day strip (violet dots: jerv woken). Dropped motion folds into one row per stretch; opening "
     "it shows why, with the dropped spots as dots on the picture, which is how a bad zone shows itself. In A this is a filter on Activity.",
     [("1 · Events tab: the funnel, the day, then woken, logged and folded dropped rows.", E1, 390),
      ("2 · Dropped, opened: where and why, with stills kept a day for checking.", E2, 390)], 900)

# ---------------------------------------------------------------- (d) settings

S1 = phone(top("Porch · Detection") + f"""<div class="body" style="gap:10px">
<div class="card"><div class="srow"><div class="grow"><div class="bd" style="font-weight:500">Detection</div><div class="micro dim3">Runs on the box. Nothing leaves the house.</div></div>{tog()}</div>
<div class="srow">{ic("cpu", "ic s")}<div class="grow micro dim">Motion, then a small object model on the CPU · 14 ms a look · 198 of 212 never needed it</div></div></div>
<div class="sec">Where</div>
<div class="card">
<div class="srow">{ic("pin", "ic s")}<div class="grow"><div class="sm">Watch view</div><div class="micro dim3">Zones live here; Porch parks here</div></div><span class="sm dim">Gate ›</span></div>
<div class="srow"><div class="grow"><div class="sm">Go back after aiming</div></div><div class="segs" style="flex:none"><b style="padding:0 9px">1 m</b><b class="on" style="padding:0 9px">2 m</b><b style="padding:0 9px">10 m</b><b style="padding:0 9px">Never</b></div></div>
<div class="srow"><div class="ethumb" style="width:72px;background-image:url({img("porch-now")})"><svg class="zones" viewBox="0 0 100 100" preserveAspectRatio="none" style="position:absolute;inset:0;width:100%;height:100%"><polygon points="{poly(PATH)}" fill="rgba(127,167,201,.3)" stroke="#7fa7c9" stroke-width="1.5" vector-effect="non-scaling-stroke"/><polygon points="{poly(LAWN)}" fill="rgba(127,167,201,.2)" stroke="#7fa7c9" stroke-width="1" vector-effect="non-scaling-stroke"/></svg></div>
<div class="grow"><div class="sm">Zones</div><div class="micro dim3">2 watch · 1 ignore</div></div><span class="sm dim">Edit ›</span></div></div>
<div class="sec">How touchy</div>
<div class="card pad" style="display:flex;flex-direction:column;gap:8px">
<div class="row micro dim"><span>Low</span><div class="axis grow"><i style="left:45%"></i></div><span>High</span></div>
<div class="micro dim3">Low ignores small or quick changes (leaves, headlights). 212 motions today at this setting.</div></div>
<div class="sec">Look for</div>
<div class="chips" style="flex-wrap:wrap">{chip("Person", True, "check")}{chip("Vehicle", True, "check")}{chip("Animal", True, "check")}{chip("Package", True, "check")}</div>
<div class="micro dim3" style="margin-top:-4px">Each zone picks which of these alert. Package is checked by jerv on the still.</div>
<div class="sec">Quiet hours</div>
<div class="card"><div class="srow">{ic("moon", "ic s")}<div class="grow"><div class="sm mono">23:00 – 06:30</div></div>{tog()}</div>
<div class="srow"><div class="grow micro dim">During them</div><div class="segs" style="flex:none"><b class="on" style="padding:0 9px">jerv decides</b><b style="padding:0 9px">Log only</b><b style="padding:0 9px">As usual</b></div></div></div>
</div>""")

S2 = phone(top("Porch · Detection") + f"""<div class="body" style="gap:10px">
<div class="sec">Who hears about it</div>
<div class="card">
<div class="srow"><span class="who jerv">{ic("bot")}</span><div class="grow"><div class="sm">jerv</div><div class="micro dim3">Gets the still, decides who to tell</div></div>{tog()}</div>
<div class="srow"><span class="dim">{ic("phone")}</span><div class="grow"><div class="sm">Your phone</div><div class="micro dim3">When jerv says so, or a zone says straight away</div></div>{tog()}</div>
<div class="srow"><span class="dim">{ic("panel")}</span><div class="grow"><div class="sm">Kitchen panel</div><div class="micro dim3">Shows the still for 30 s · people only</div></div>{tog()}</div>
<div class="srow"><span class="dim3">{ic("tv")}</span><div class="grow"><div class="sm dim">Living room TV</div><div class="micro dim3">Cast the still, only when the TV is idle</div></div>{tog(False)}</div>
</div>
<div class="sec">Limits</div>
<div class="card">
<div class="srow"><div class="grow"><div class="sm">Same zone again</div><div class="micro dim3">no repeat alert within</div></div><div class="segs" style="flex:none"><b style="padding:0 9px">1 m</b><b class="on" style="padding:0 9px">5 m</b><b style="padding:0 9px">15 m</b></div></div>
<div class="srow"><div class="grow"><div class="sm">Wake jerv at most</div><div class="micro dim3">then just log until midnight · 3 today</div></div><span class="sm mono dim">20 a day ›</span></div>
<div class="srow"><div class="grow"><div class="sm">Keep events</div></div><div class="segs" style="flex:none"><b style="padding:0 9px">7 days</b><b class="on" style="padding:0 9px">30 days</b></div></div>
<div class="srow"><div class="grow"><div class="sm">Keep stills of dropped motion</div><div class="micro dim3">one day, for checking misses</div></div>{tog()}</div>
</div>
<div class="sec">The camera</div>
<div class="card"><div class="srow"><div class="grow"><div class="sm">Camera's own motion alarm</div><div class="micro dim3">Thingino tells the box when something moves, so the box can sleep on a quiet scene</div></div>{tog(False)}</div>
<div class="srow micro dim3">Reads the small stream (640×360) · camera at 192.168.1.40</div></div>
<span class="btn ghost block" style="color:var(--danger-text)">Turn off and clear today's events</span>
</div>""")

page("motion-settings", "Detection settings for one camera",
     "Reached from the viewer's ⋯ menu or Settings → Devices → Cameras → Porch. One switch, where it watches (the watch view, the way back "
     "after aiming, the zones), how touchy, what to look for, quiet hours, then who hears: jerv (the default door), the owner's phone, a "
     "panel, a TV. Limits keep a busy day from waking jerv every minute. Every setting is in the PWA; nothing needs the box's terminal.",
     [("1 · Top: on/off, watch view and return, zones, sensitivity, objects, quiet hours.", S1, 390),
      ("2 · Scrolled: who hears, limits, keeping stills, the camera's own alarm.", S2, 390)], 900)

# ---------------------------------------------------------------- overview

PIPE = ["Camera small stream<br><span class=dim3>640×360, a few fps</span>", "Motion<br><span class=dim3>frame difference, no model</span>",
        "Ignore zones<br><span class=dim3>dropped here</span>", "Object model<br><span class=dim3>only where it moved</span>",
        "Watch zone rules<br><span class=dim3>what, how long, when</span>", "jerv, phone, panel<br><span class=dim3>or just a log line</span>"]
pipe = f'<span class="dim3" style="font-size:22px">→</span>'.join(f'<div class="card pad sm" style="flex:1;text-align:center;line-height:1.35">{p}</div>' for p in PIPE)
OV = [("Zones", Z3, "Watch and ignore zones drawn on the picture, each watch zone with its own rules, all tied to the camera's watch view."),
      ("Alert", L1, "Only what passes the rules arrives: jerv's one line, the still and the box, on the lock screen."),
      ("Event", A2, "Tapped: frames, the zone, jerv's take, Look live / Ask jerv / Dismiss, and Not interesting."),
      ("Events", E1, "In the viewer's drawer: how much was dropped, logged, or woke jerv, and why."),
      ("Settings", S1, "One page per camera: on/off, watch view, sensitivity, objects, quiet hours, who hears.")]
cols = "".join(f'<div><p class="dir" style="font-size:18px;margin:0 0 4px 6px">{t}</p><p class="cap" style="min-height:56px">{d}</p>{h}</div>' for t, h, d in OV)
(OUT / "motion-overview.html").write_text(
    f"""<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><title>Motion alerts · overview</title>
<link rel="stylesheet" href="tokens.css"><link rel="stylesheet" href="cameras.css"><link rel="stylesheet" href="motion.css"></head>
<body style="width:2130px"><p class="dir">Motion alerts and zones · so jerv isn't watching every frame</p>
<p class="dirsub">Most motion never reaches a model, and almost none reaches jerv. Fits direction B (viewer, history drawer); the same screens hang off A's Activity tab or C's Settings.</p>
<div class="row" style="gap:10px;margin:0 0 26px;align-items:center">{pipe}</div>
<div class="row4">{cols}</div></body></html>"""
)
print("motion ok")
