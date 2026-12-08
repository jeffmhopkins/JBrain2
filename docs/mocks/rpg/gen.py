"""Builds the three RPG mock directions as static HTML pages (four phones each)."""

import math
import pathlib

OUT = pathlib.Path(__file__).parent

GAME = "The Lantern job"
SETTING = "Kestrel Reach"
CREW = [  # seat initials, name, playbook, who plays, avatar class, stress, harm
    ("R", "Rook", "Pilot", "You", "me", 3, ""),
    ("D", "Dave", "Mechanic", "Minecraft_Dave", "ai", 5, "Cracked ribs"),
    ("S", "Sable", "Face", "Crew persona", "ai", 1, ""),
]
CLOCKS = [("Corvex patrol arrives", 6, 4, "bad"), ("Lantern's reactor", 4, 1, "warn"), ("Crack the vault", 8, 5, "ok")]


def clock(segs, filled, tone):
    col = {"bad": "var(--rose)", "warn": "var(--amber)", "ok": "var(--green)"}[tone]
    paths = []
    for i in range(segs):
        a0, a1 = 2 * math.pi * i / segs - math.pi / 2, 2 * math.pi * (i + 1) / segs - math.pi / 2
        x0, y0, x1, y1 = 9 + 8 * math.cos(a0), 9 + 8 * math.sin(a0), 9 + 8 * math.cos(a1), 9 + 8 * math.sin(a1)
        fill = col if i < filled else "var(--surface)"
        paths.append(f'<path d="M9 9L{x0:.2f} {y0:.2f}A8 8 0 0 1 {x1:.2f} {y1:.2f}Z" fill="{fill}" stroke="var(--border)" stroke-width="1"/>')
    return f'<svg viewBox="0 0 18 18">{"".join(paths)}</svg>'


def clk(name, segs, filled, tone):
    return f'<span class="clk">{clock(segs, filled, tone)}{name} <span class="dim3">{filled}/{segs}</span></span>'


def clocks(rows=CLOCKS):
    return '<div class="clkrow">' + "".join(clk(*c) for c in rows) + "</div>"


def boxes(n, of=9):
    return '<span class="boxes">' + "".join(f'<i class="{"f" if i < n else ""}"></i>' for i in range(of)) + "</span>"


def dots(n, of=3):
    return '<span class="dots">' + "".join(f'<i class="{"f" if i < n else ""}"></i>' for i in range(of)) + "</span>"


def die(v, big=False, off=False):
    tone = "hi" if v == 6 else "mid" if v >= 4 else "lo"
    return f'<span class="die {tone}{" big" if big else ""}{" off" if off else ""}">{v}</span>'


def page(name, title, sub, screens):
    cols = "".join(f'<div><p class="cap">{cap}</p>{html}</div>' for cap, html in screens)
    (OUT / f"{name}.html").write_text(f'''<!doctype html><html data-theme="dark"><head><meta charset="utf-8">
<title>{title}</title><link rel="stylesheet" href="shared.css"><link rel="stylesheet" href="rpg.css"></head>
<body><p class="dir">{title}</p><p class="dirsub">{sub}</p><div class="row4">{cols}</div></body></html>''')


def top(title, right=""):
    return f'<div class="topbar"><button class="back">‹ Back</button><span class="ttl">{title}</span>{right}</div>'


def phone(inner):
    return f'<div class="phone">{inner}</div>'


GM_OPEN = ('The <i>Ninth Lantern</i> hangs dead in the dust lane, her running lights out but her '
           'reactor still ticking. Corvex patrol beacons blink at the edge of the scope: you have '
           'until that clock fills. The vault is two decks down, past a bulkhead fused shut.')
DAVE_SAYS = '“Give me ninety seconds with the bulkhead and a pry bar. Maybe sixty. Don’t touch anything blinking.”'
ROOK_DOES = "I take the Magpie in under the Lantern’s belly and hold her there so Dave can cut through from below."
GM_CALL = "Flying under a tumbling hull in the dust? That’s <b>risky</b>. Clean, it’s <b>standard</b> effect: Dave gets his way in."


def seat_row(av, cls, name, sub, mode, extra=""):
    modes = "".join(f'<button class="{"on" if m == mode else ""}">{m}</button>' for m in ("Me", "Persona", "Empty"))
    return f'''<div class="seat"><span class="av {cls}">{av}</span><div class="tx"><b>{name}</b><span>{sub}</span></div>
{extra or f'<div class="mini">{modes}</div>'}</div>'''


def setup(ai_vs_ai=False):
    gm = '<div class="seat"><span class="av gm">J</span><div class="tx"><b>Game master: Jerv</b><span>Runs the world, never rolls</span></div><button class="chip">Change</button></div>'
    if ai_vs_ai:
        rows = (seat_row("V", "ai", "Vex · Pilot", "Crew persona", "Persona")
                + seat_row("D", "ai", "Dave · Mechanic", "Minecraft_Dave", "Persona")
                + seat_row("S", "ai", "Sable · Face", "Crew persona", "Persona")
                + seat_row("+", "", "Seat 4", "Nobody", "Empty"))
    else:
        rows = (seat_row("R", "me", "Rook · Pilot", "You play this one", "Me")
                + seat_row("D", "ai", "Dave · Mechanic", "Minecraft_Dave plays", "Persona")
                + seat_row("S", "ai", "Sable · Face", "Crew persona plays", "Persona")
                + seat_row("+", "", "Seat 4", "Nobody", "Empty"))
    return f'''{top("New game")}<div class="body">
<div class="card scard" style="gap:4px"><div class="sec" style="margin:0">Setting</div>
<b class="bd" style="font-weight:500">{SETTING}</b><span class="micro dim">Salvage crew on a beat-up hauler, the Magpie, in a lawless dust belt. Three factions, one debt.</span></div>
<div class="sec">Table</div><div class="card" style="padding:4px 14px">{gm}</div>
<div class="sec">Crew</div><div class="card" style="padding:4px 14px">{rows}</div>
{'<div class="msg info">No human seat: the crew plays itself. You can watch, pause, or take any seat.</div>' if ai_vs_ai else '<div class="msg info">The game waits for you on your turns. Pick it up any time.</div>'}
<button class="btn pri block">{"Start AI-only game" if ai_vs_ai else "Start the job"}</button></div>'''


# ---------- A: the table as a chat ----------
def dir_a():
    stream = f'''{top(GAME, '<span class="badge n">Round 3</span>')}
<div style="padding:8px 12px;border-bottom:1px solid var(--border);background:var(--surface)">{clocks()}</div>
<div class="body" style="gap:10px">
<div class="gm"><span class="who">Jerv · GM</span><span class="tx">{GM_OPEN}</span></div>
<div class="pc"><span class="who"><span class="av ai" style="width:20px;height:20px;font-size:10px">D</span>Dave · Minecraft_Dave</span><span class="tx">{DAVE_SAYS}</span></div>
<div class="pc me"><span class="who">Rook · you</span><span class="tx">{ROOK_DOES}</span></div>
<div class="roll"><div class="hd"><b>Rook · Fly</b>{dots(2)}<span class="badge decoy">Risky</span><span class="badge steel">Standard</span><span style="flex:1"></span><span>pushed +1d</span></div>
<div class="dice">{die(5)}{die(2, off=True)}{die(1, off=True)}<span class="sm warn-t" style="margin-left:6px">Success, with a cost</span></div>
<div class="micro dim">Stress 3 → 5 (push). Corvex patrol +1 → 5/6.</div></div>
<div class="gm"><span class="who">Jerv · GM</span><span class="tx">You slide in under her belly with a hand’s width to spare, but the Magpie’s wash kicks the Lantern into a slow roll. Somewhere, a patrol scope pings.</span></div>
</div>
<div class="composer"><div class="chiprow"><span class="chip on">Do</span><span class="chip">Say</span><span class="chip">Help Dave</span><span class="chip">Sheet</span></div>
<div class="in"><div class="field">What does Rook do?</div><button class="btn pri">Send</button></div></div>'''

    roll_sheet = f'''{top(GAME)}<div class="body" style="opacity:.35">
<div class="gm"><span class="who">Jerv · GM</span><span class="tx">{GM_CALL}</span></div></div>
<div class="scrim"></div><div class="sheet"><div class="grab"></div>
<div class="bd" style="font-weight:500">Roll for Rook</div>
<div class="gm"><span class="who">Jerv proposes</span><span class="tx">{GM_CALL}</span></div>
<div class="kv"><span>Action</span><b>Fly {dots(2)}</b></div>
<div class="kv"><span>Position</span><div class="mini"><button>Controlled</button><button class="on">Risky</button><button>Desperate</button></div></div>
<div class="kv"><span>Effect</span><div class="mini"><button>Limited</button><button class="on">Standard</button><button>Great</button></div></div>
<div class="micro dim3">Trade position for effect, or take it as offered.</div>
<div class="chiprow"><span class="chip on">Push +1d · 2 stress</span><span class="chip">Bargain +1d: “the Lantern starts to roll”</span><span class="chip">Sable helps</span></div>
<div class="kv"><span>Dice</span><b>3d6, take the highest</b></div>
<button class="btn pri block">Roll 3 dice</button></div>'''

    sheet = f'''{top(GAME)}<div class="body" style="opacity:.35"></div>
<div class="scrim"></div><div class="sheet" style="top:64px;gap:8px"><div class="grab"></div>
<div class="bd" style="font-weight:500">Crew and ship</div>
{"".join(f'<div class="seat"><span class="av {c}">{a}</span><div class="tx"><b>{n} · {p}</b><span>{w}{" · " + h if h else ""}</span></div>{boxes(s)}</div>' for a, n, p, w, c, s, h in CREW)}
<div class="sec">Rook’s actions</div>
<div class="grid2">{"".join(f'<div class="kv"><span>{a}</span>{dots(r)}</div>' for a, r in [("Scan", 1), ("Fly", 2), ("Hack", 0), ("Sneak", 1), ("Patch", 0), ("Fight", 1), ("Fix", 0), ("Wreck", 0), ("Sense", 1), ("Lead", 0), ("Bargain", 1), ("Charm", 0)])}</div>
<div class="sec">Clocks</div>{clocks()}
<div class="sec">The Magpie</div>
<div class="kv"><span>Hull</span>{boxes(2, 6)}</div><div class="kv"><span>Drive · Comms · Weapons</span><b>2 · 1 · 1</b></div><div class="kv"><span>Credits</span><b>14</b></div></div>'''

    page("a-table-chat", "A — The table as a chat",
         "One stream like a group chat: Jerv's narration, each character's lines, and every roll as a card with its dice, position and effect, and what it cost. You type what Rook does; when it's risky Jerv's call opens a roll sheet you can haggle with. Crew, clocks and the ship live in a sheet.",
         [("New game: seats", phone(setup())), ("Play", phone(stream)), ("A roll: Jerv proposes, you choose", phone(roll_sheet)), ("Crew, clocks, ship", phone(sheet))])


# ---------- B: tabs around a scene ----------
def tabs(on):
    return '<div class="tabs">' + "".join(f'<button class="{"on" if t == on else ""}">{t}</button>' for t in ("Scene", "Crew", "Clocks", "Log")) + "</div>"


def dir_b():
    games = f'''{top("Games")}<div class="body">
<div class="sec">Playing</div>
<div class="card scard"><h3><span>{GAME}</span><span class="badge steel">Your move</span></h3><span class="meta">{SETTING} · Rook, Dave, Sable · round 3</span>{clocks(CLOCKS[:2])}</div>
<div class="card scard"><h3><span>Dust and debts</span><span class="dot live"></span><span class="badge ok">AI only</span></h3><span class="meta">{SETTING} · Vex, Dave, Sable · round 11, playing now</span></div>
<div class="sec">Finished</div>
<div class="card scard"><h3><span>Cold run to Halvard</span><span class="badge n">3 sessions</span></h3><span class="meta">Crew paid, one trauma, Sable retired</span></div>
<div style="flex:1"></div><div class="msg info micro">Every game runs on the model the LLM screen picks for chats: Qwen4-35B-A3B.</div>
<button class="btn pri block">New game</button></div>'''

    scene = f'''{top(GAME, '<span class="badge n">R3</span>')}{tabs("Scene")}<div class="body">
<div class="card" style="display:flex;flex-direction:column;gap:6px"><div class="sec" style="margin:0">Now</div>
<span class="sm" style="line-height:1.5">Under the <i>Ninth Lantern</i>’s belly, the Magpie holding steady. Dave is cutting the bulkhead. Corvex is close.</span>{clocks(CLOCKS[:2])}</div>
<div class="gm"><span class="who">Jerv · GM</span><span class="tx">The cutter sparks. Then the Lantern’s emergency lights wake, one deck at a time, and a voice on an old channel asks who’s knocking.</span></div>
<div class="card" style="border-color:var(--steel);display:flex;flex-direction:column;gap:8px"><div class="spot warn-t micro">Spotlight on you · Rook</div>
<span class="sm">Jerv asks: the voice wants a name. What do you do?</span>
<div class="chiprow"><span class="chip">Answer it (Sway)</span><span class="chip">Cut the channel (Hack)</span><span class="chip">Ignore it, keep holding</span></div>
<div class="composer" style="padding:0;border:0;background:none"><div class="in"><div class="field">Or say it your way…</div><button class="btn pri">Go</button></div></div></div>
<div class="micro dim3">Waiting on you. Dave and Sable are ready.</div></div>'''

    result = f'''{top(GAME)}{tabs("Scene")}<div class="body" style="align-items:stretch">
<div class="card" style="display:flex;flex-direction:column;gap:12px;align-items:center;text-align:center">
<div class="micro dim">Rook · Charm {dots(1)} · Sable helps +1d · Desperate · Standard</div>
<div class="dice">{die(3, True)}{die(1, True, True)}</div><div class="micro dim3">2d6, highest is 3</div>
<div class="outcome bad-t">Bad outcome</div>
<span class="sm dim">Jerv: “The voice laughs. ‘Rook. Of the Magpie. Corvex has a bounty on that name.’ The patrol’s comms light up.”</span></div>
<div class="card" style="display:flex;flex-direction:column;gap:8px"><div class="sec" style="margin:0">Consequence</div>
<div class="kv"><span>Corvex patrol arrives</span><b>+2 → 6/6</b></div>
<div class="kv"><span>Sable (helped)</span><b>+1 stress</b></div>
<div class="micro dim3">Desperate allows up to 3 ticks; Jerv took 2.</div>
<div class="grid2"><button class="btn pri">Resist (Resolve 2d)</button><button class="btn">Accept it</button></div></div>
<div class="micro dim3">Resisting cuts it to 1 tick and costs 6 minus your best die in stress.</div></div>'''

    crew = f'''{top(GAME)}{tabs("Crew")}<div class="body">
{"".join(f'<div class="card" style="display:flex;flex-direction:column;gap:6px;padding:12px"><div class="seat" style="padding:0"><span class="av {c}">{a}</span><div class="tx"><b>{n} · {p}</b><span>{w}</span></div></div><div class="kv"><span>Stress</span>{boxes(s)}</div><div class="kv"><span>Harm</span><b>{h or "none"}</b></div>{"<div class=kv><span>Trauma</span><b>Reckless</b></div>" if n == "Dave" else ""}</div>' for a, n, p, w, c, s, h in CREW)}
<div class="card" style="padding:12px"><div class="kv"><span>The Magpie · hull</span>{boxes(2, 6)}</div><div class="kv"><span>Credits</span><b>14</b></div><div class="kv"><span>Heat</span>{boxes(3, 6)}</div></div></div>'''

    page("b-tabs", "B — Tabs around a scene",
         "A game list, then a game split into Scene, Crew, Clocks and Log. The Scene tab shows where things stand, Jerv's latest narration and a spotlight card when it's your move, with suggested moves Jerv offers as one-tap chips. A roll gets its own result card with the consequence and the Resist choice.",
         [("Games", phone(games)), ("Scene: your move", phone(scene)), ("A roll's result", phone(result)), ("Crew tab", phone(crew))])


# ---------- C: a director's view, built for AI-vs-AI too ----------
def strip(on, me=None):
    crew = [("V", "Vex", 2)] + [(a, n, s) for a, n, p, w, c, s, h in CREW[1:]]
    seats = [("J", "gm", "Jerv", "GM", None)] + [(a, "me" if n == me else "ai", n, None, s) for a, n, s in crew]
    cells = []
    for a, cls, n, role, s in seats:
        cells.append(f'<div class="s"><span class="av {cls}{" on" if n == on else ""}">{a}</span><span>{n}</span>{f"<span class=dim3>stress {s}/9</span>" if s is not None else "<span class=dim3>GM</span>"}</div>')
    return '<div class="strip">' + "".join(cells) + "</div>"


def dir_c():
    watch = f'''{top("Dust and debts", '<span class="dot live"></span><span class="badge ok">AI only</span>')}{strip("Sable")}
<div style="padding:8px 12px;border-bottom:1px solid var(--border)">{clocks()}</div>
<div class="body" style="gap:10px">
<div class="pc"><span class="who">Dave · Minecraft_Dave</span><span class="tx">{DAVE_SAYS}</span></div>
<div class="roll"><div class="hd"><b>Dave · Fix</b>{dots(3)}<span class="badge decoy">Risky</span><span class="badge steel">Standard</span></div><div class="dice">{die(6)}{die(4, off=True)}{die(2, off=True)}<span class="sm ok-t" style="margin-left:6px">Success</span></div></div>
<div class="gm"><span class="who">Jerv · GM</span><span class="tx">The bulkhead groans open. Behind it, the vault, and someone’s already been at it.</span></div>
<div class="pc"><span class="who">Sable · thinking</span><span class="tx act">Corvex is at 4 of 6. If whoever got here first is still aboard, they’re a buyer, not a threat…</span></div>
</div>
<div class="bar"><button class="btn">Pause</button><button class="btn pri">Take a seat</button></div>'''

    take = f'''{top("Dust and debts", '<span class="badge n">Paused</span>')}<div class="body" style="opacity:.35">{clocks()}</div>
<div class="scrim"></div><div class="sheet"><div class="grab"></div>
<div class="bd" style="font-weight:500">Take a seat</div>
<span class="micro dim">The persona hands the character over at the end of its turn. Give it back any time.</span>
{"".join(f'<div class="seat"><span class="av ai">{a}</span><div class="tx"><b>{n} · {p}</b><span>{w}</span></div><button class="chip{" on" if n == "Sable" else ""}">{"Taking" if n == "Sable" else "Take"}</button></div>' for a, n, p, w, c, s, h in [("V", "Vex", "Pilot", "Crew persona", "", 0, "")] + CREW[1:])}
<div class="seat"><span class="av gm">J</span><div class="tx"><b>Game master</b><span>Jerv</span></div><button class="chip">Swap persona</button></div>
<button class="btn pri block">Play as Sable</button></div>'''

    play = f'''{top("Dust and debts", '<span class="badge steel">You: Sable</span>')}{strip("Sable", me="Sable")}
<div class="body" style="gap:10px">
<div class="gm"><span class="who">Jerv · GM</span><span class="tx">A woman steps out of the vault with a cargo tag in her teeth and a pistol low. “Finders keepers, Magpies.”</span></div>
<div class="card" style="border-color:var(--steel);display:flex;flex-direction:column;gap:8px"><div class="micro warn-t">Your move, Sable · Face</div>
<div class="kv"><span>Best fits</span><b>Bargain {dots(2)} · Charm {dots(2)}</b></div>
<div class="micro dim3">Jerv will set position and effect once you say what you do.</div></div></div>
<div class="composer"><div class="chiprow"><span class="chip on">Do</span><span class="chip">Say</span><span class="chip">Give back to persona</span></div>
<div class="in"><div class="field">“Split it three ways and nobody bleeds…”</div><button class="btn pri">Send</button></div></div>'''

    recap = f'''{top("Dust and debts")}<div class="body">
<div class="card" style="display:flex;flex-direction:column;gap:6px"><div class="sec" style="margin:0">Session 1 · 14 rounds · 41 rolls</div>
<span class="sm" style="line-height:1.5">The crew cracked the Lantern’s vault, split it with a rival salvager after Sable talked her down, and ran the Corvex blockade on a burning drive.</span></div>
<div class="card" style="display:flex;flex-direction:column;gap:4px"><div class="sec" style="margin:0 0 4px">Where it left them</div>
<div class="kv"><span>Credits</span><b>14 → 31</b></div><div class="kv"><span>Heat</span><b>+2 · Corvex wants them</b></div><div class="kv"><span>Dave</span><b>Trauma: Reckless</b></div><div class="kv"><span>The Magpie</span><b>Drive 2 → 1</b></div></div>
<div class="card" style="display:flex;flex-direction:column;gap:6px"><div class="sec" style="margin:0">Rolls</div>
<div class="kv"><span>Crits · successes · costs · bad</span><b>2 · 11 · 17 · 11</b></div><div class="kv"><span>Pushes · bargains · resists</span><b>9 · 4 · 6</b></div>
<div class="kv"><span>Referee flags</span><b class="warn-t">1: narrated a clean escape on a 4</b></div></div>
<div class="grid2"><button class="btn">Read the log</button><button class="btn pri">Next session</button></div></div>'''

    page("c-director", "C — A director's view, built for AI-only games",
         "Every seat in a strip across the top with its stress, the one in the spotlight ringed. An AI-only game plays live while you watch, with Pause and Take a seat; taking one hands you that character mid-game and you play it from the same screen. Each session ends on a recap: the story so far, where it left the crew, the roll tally and any referee flags.",
         [("New game: AI-only", phone(setup(ai_vs_ai=True))), ("Watching an AI-only game", phone(watch)), ("Take a seat", phone(take)), ("Playing Sable", phone(play))])
    page("c-director-recap", "C — recap screen", "The end of a session in direction C.", [("Session recap", phone(recap))])


if __name__ == "__main__":
    dir_a()
    dir_b()
    dir_c()
