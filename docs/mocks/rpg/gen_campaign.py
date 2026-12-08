"""Builds the three mock directions for the RPG's roster and campaign screens (wave R3)."""

from gen import clocks, dots, page, phone, top

CHARS = [  # initial, name, playbook, setting, line, stress
    ("R", "Rook", "Pilot", "Flies like the ship owes her money.", 2),
    ("D", "Dave", "Mechanic", "Fixes anything; trusts nothing blinking.", 5),
    ("S", "Sable", "Face", "Talks first, shoots never, lies often.", 1),
    ("V", "Vex", "Pilot", "Ex-Corvex, and the Combine remembers.", 0),
]
THREADS = [("The Synod's ledger", 8, 3, "ok"), ("Corvex wants the Magpie", 6, 4, "bad")]

# The main chat's composer, as the intake borrows it (owner, 2026-12-08).
OMNI = '''<div class="omni"><div class="omni-seg"><span class="on">Describe</span><span>Edit by hand</span></div>
<div class="omni-in">{ph}</div><div class="omni-foot"><span class="omni-send">➤</span></div></div>'''

INTAKE_LINES = '''<div class="pc me"><span class="who">You</span><span class="tx">A pilot who got kicked out of the Corvex academy for flying a training cutter through a hangar on a dare. Cocky, loyal to whoever pays, terrified of being grounded.</span></div>
<div class="gm"><span class="who">Jerv</span><span class="tx">Love it. One question: when it goes wrong, does she bluff her way out or fly her way out?</span></div>
<div class="pc me"><span class="who">You</span><span class="tx">Fly. Always fly.</span></div>'''

PROPOSAL = f'''<div class="card" style="border-color:var(--steel);display:flex;flex-direction:column;gap:6px">
<div class="micro warn-t">Jerv proposes</div>
<div style="display:flex;gap:10px;align-items:center"><span class="av me" style="width:44px;height:44px">R</span>
<div style="display:flex;flex-direction:column"><b class="bd" style="font-weight:500">Rook · Pilot</b><span class="micro dim3">Ability: Slipstream</span></div></div>
<div class="kv"><span>Fly</span>{dots(2)}<span>Sneak</span>{dots(1)}<span>Scan</span>{dots(1)}</div>
<div class="kv"><span>Fight</span>{dots(1)}<span>Charm</span>{dots(1)}<span>Sense</span>{dots(1)}</div>
<div class="micro dim">Drive: never be grounded again · Flaw: can't say no to a dare · Voice: fast, cocky, swears at the ship.</div>
<div class="grid2"><button class="btn">Change something</button><button class="btn pri">Save Rook</button></div></div>'''


def char_row(a, name, pb, line, stress, right=""):
    return f'''<div class="seat"><span class="av ai">{a}</span><div class="tx"><b>{name} · {pb}</b><span>{line}</span></div>{right}</div>'''


def thread_rows():
    return clocks([(n, s, f, t) for n, s, f, t in THREADS])


def stage(on):
    return '<div class="mini" style="width:100%">' + "".join(
        f'<button class="{"on" if s == on else ""}" style="flex:1">{s}</button>' for s in ("Early", "Mid", "End")
    ) + "</div>"


def downtime_sheet(who="Rook"):
    acts = [("Recover", "Heal harm on a healing clock"), ("Train", "Mark xp on a track"), ("Indulge a vice", "Clear stress, roll for it"),
            ("Long-term project", "Tick a project clock"), ("Acquire an asset", "Spend credits"), ("Reduce heat", "Lie low with the Unions")]
    rows = "".join(f'<div class="seat"><div class="tx"><b>{n}</b><span>{d}</span></div><button class="chip">Pick</button></div>' for n, d in acts)
    return f'''<div class="scrim"></div><div class="sheet"><div class="grab"></div>
<div class="bd" style="font-weight:500">Downtime for {who}</div><span class="micro dim">2 actions left before the next job.</span>{rows}</div>'''


def campaign_body(extra=""):
    crew = "".join(char_row(a, n, p, f"stress {s}/9 · 2 downtime left", s) for a, n, p, _, s in CHARS[:3])
    return f'''<div class="card" style="display:flex;flex-direction:column;gap:8px"><div class="kv"><span>Kestrel Reach</span><b>The Magpie · 14 credits · heat 2</b></div>{stage("Mid")}</div>
<div class="sec">Threads</div>{thread_rows()}
<div class="sec">Crew</div><div class="card" style="padding:4px 14px">{crew}</div>{extra}'''


# ---------- D: the campaign is the hub ----------
def dir_d():
    home = f'''{top("RPG")}<div class="body">
<div class="card" style="border-color:var(--amber);display:flex;flex-direction:column;gap:4px"><span class="micro warn-t">Your move</span><b class="sm" style="font-weight:500">The Lantern job · Rook</b><span class="micro dim3">Jerv is waiting on you. Scene 2.</span></div>
<div class="sec">Campaigns</div>
<div class="card" style="padding:4px 14px">
<div class="seat"><div class="tx"><b>The Magpie's debt</b><span>Kestrel Reach · Mid stage · 3 crew</span></div><span class="badge steel">Open</span></div>
<div class="seat"><div class="tx"><b>Dust and debts</b><span>Kestrel Reach · Early stage · AI only</span></div><span class="badge ok">Playing</span></div></div>
<button class="btn block">New campaign</button>
<div class="sec">Characters</div><div class="card" style="padding:4px 14px">{"".join(char_row(a, n, p, l, s) for a, n, p, l, s in CHARS)}</div></div>'''
    camp = f'''{top("The Magpie's debt")}<div class="body">{campaign_body()}
<div class="sec">Next job</div><div class="card" style="display:flex;flex-direction:column;gap:4px"><b class="sm" style="font-weight:500">The Synod's ledger, part 1</b><span class="micro dim3">Mid · 2–3 sessions · ticks "The Synod's ledger"</span></div>
<div class="grid2"><button class="btn">Downtime</button><button class="btn pri">Set the table</button></div></div>'''
    intake = f'''{top("New character")}<div class="body" style="gap:10px">{INTAKE_LINES}{PROPOSAL}</div>
<div class="dock">{OMNI.format(ph="Tell Jerv who they are…")}</div>'''
    down = f'''{top("The Magpie's debt")}<div class="body" style="opacity:.35">{campaign_body()}</div>{downtime_sheet()}'''
    page("hub-d-campaign", "D — The campaign is the hub",
         "RPG opens on what waits on you, then your campaigns, then your characters. A campaign screen holds everything between games: the stage, the threads with their clocks, the crew with stress and downtime, the next job from the setting, and Set the table (the seat setup from C). A new character is a chat with Jerv in the main chat's composer, ending in a proposal card you save or change. Downtime is a sheet per character.",
         [("RPG home", phone(home)), ("A campaign", phone(camp)), ("Making a character", phone(intake)), ("Downtime", phone(down))])


# ---------- E: three tabs ----------
def tabs(on):
    return '<div class="tabs">' + "".join(f'<button class="{"on" if t == on else ""}">{t}</button>' for t in ("Games", "Campaigns", "Crew")) + "</div>"


def dir_e():
    crew = f'''{top("RPG")}{tabs("Crew")}<div class="body">
<div class="card" style="padding:4px 14px">{"".join(char_row(a, n, p, l, s, '<span class="micro dim3">›</span>') for a, n, p, l, s in CHARS)}</div>
<button class="btn pri block">New character</button></div>'''
    sheet = f'''{top("Rook")}<div class="body">
<div style="display:flex;gap:14px;align-items:center"><span class="av me" style="width:84px;height:84px;font-size:28px">R</span>
<div style="display:flex;flex-direction:column;gap:4px"><b class="bd" style="font-weight:500">Rook · Pilot</b><span class="micro dim3">Kestrel Reach · in The Magpie's debt</span><button class="chip">Change portrait</button></div></div>
<div class="card" style="display:flex;flex-direction:column;gap:4px">
<div class="kv"><span>Insight</span><span>Scan {dots(1)} Hack {dots(0)} Patch {dots(0)} Fix {dots(0)}</span></div>
<div class="kv"><span>Prowess</span><span>Fly {dots(2)} Sneak {dots(1)} Fight {dots(1)} Wreck {dots(0)}</span></div>
<div class="kv"><span>Resolve</span><span>Sense {dots(1)} Lead {dots(0)} Bargain {dots(0)} Charm {dots(1)}</span></div></div>
<div class="card" style="display:flex;flex-direction:column;gap:4px"><div class="kv"><span>Stress</span><b>2/9</b></div><div class="kv"><span>Harm</span><b>Burned hands (2)</b></div><div class="kv"><span>Abilities</span><b>Slipstream</b></div></div>
<div class="micro dim">Drive: never be grounded again. Flaw: can't say no to a dare.</div>
<div class="grid2"><button class="btn">Edit</button><button class="btn">Advance</button></div></div>'''
    camp = f'''{top("RPG")}{tabs("Campaigns")}<div class="body">
<div class="card" style="display:flex;flex-direction:column;gap:6px"><div class="kv"><b class="sm">The Magpie's debt</b><span class="badge steel">Mid</span></div>{thread_rows()}<span class="micro dim3">Rook, Dave, Sable · downtime open</span></div>
<div class="card" style="display:flex;flex-direction:column;gap:6px"><div class="kv"><b class="sm">Dust and debts</b><span class="badge n">Early</span></div><span class="micro dim3">Vex, Dave, Sable · a game is playing</span></div>
<button class="btn pri block">New campaign</button></div>'''
    intake = f'''{top("New character")}<div class="body" style="gap:10px">
<div class="mini"><button class="on">Kestrel Reach</button><button>Non-Retrieval</button></div>{INTAKE_LINES}</div>
<div class="dock">{OMNI.format(ph="Tell Jerv who they are…")}</div>'''
    page("hub-e-tabs", "E — Three tabs: Games, Campaigns, Crew",
         "RPG is three tabs. Games is today's list and the play screen. Campaigns are cards with their stage and thread clocks. Crew is the roster: a character opens a full sheet with its portrait, dots, stress, harm and story, and Edit and Advance. A new character picks its setting first, then is a chat with Jerv; the proposal lands as a card in the chat.",
         [("Crew tab", phone(crew)), ("A character", phone(sheet)), ("Campaigns tab", phone(camp)), ("Making a character", phone(intake))])


# ---------- F: one scroll with a portrait shelf ----------
def shelf():
    cells = "".join(f'<div style="display:flex;flex-direction:column;align-items:center;gap:4px;width:70px"><span class="av ai" style="width:58px;height:58px;font-size:20px">{a}</span><span class="micro">{n}</span><span class="micro dim3">{p}</span></div>' for a, n, p, _, _ in CHARS)
    return f'<div style="display:flex;gap:6px;overflow:hidden">{cells}<div style="display:flex;flex-direction:column;align-items:center;gap:4px;width:70px"><span class="av" style="width:58px;height:58px;font-size:20px">+</span><span class="micro">New</span></div></div>'


def dir_f():
    home = f'''{top("RPG")}<div class="body">
<div class="card" style="border-color:var(--amber);display:flex;flex-direction:column;gap:4px"><span class="micro warn-t">Continue</span><b class="sm" style="font-weight:500">The Lantern job · your move as Rook</b></div>
<div class="sec">Your crew</div>{shelf()}
<div class="sec">Campaigns</div>
<div class="card" style="display:flex;flex-direction:column;gap:6px"><div class="kv"><b class="sm">The Magpie's debt</b><span class="badge steel">Mid</span></div>{thread_rows()}</div>
<div class="card"><div class="kv"><b class="sm">Dust and debts</b><span class="badge ok">AI only · playing</span></div></div>
<button class="btn block">New campaign</button></div>'''
    camp = f'''{top("The Magpie's debt")}<div class="body">{campaign_body('<div class="msg info">Downtime is open: tap a crew member to spend their two actions.</div>')}
<div class="sec">Jobs</div><div class="card" style="padding:4px 14px">
<div class="seat"><div class="tx"><b>The Synod's ledger</b><span>Mid · 2–3 sessions</span></div><button class="chip on">Play</button></div>
<div class="seat"><div class="tx"><b>Cold iron run</b><span>One-off</span></div><button class="chip">Play</button></div></div></div>'''
    portrait = f'''{top("Rook")}<div class="body" style="align-items:center">
<span class="av me" style="width:150px;height:150px;font-size:54px">R</span><button class="chip">Upload a portrait</button>
<b class="bd" style="font-weight:500">Rook · Pilot</b><span class="micro dim" style="text-align:center">Flies like the ship owes her money. Drive: never be grounded again.</span>
<div class="card" style="width:100%;display:flex;flex-direction:column;gap:4px"><div class="kv"><span>Fly</span>{dots(2)}</div><div class="kv"><span>Sneak · Scan · Fight · Charm · Sense</span>{dots(1)}</div><div class="kv"><span>Stress</span><b>2/9</b></div></div>
<div class="grid2" style="width:100%"><button class="btn">Edit with Jerv</button><button class="btn">Advance</button></div></div>'''
    intake = f'''{top("New character")}<div class="body" style="gap:10px">{INTAKE_LINES}{PROPOSAL}</div>
<div class="dock">{OMNI.format(ph="Tell Jerv who they are…")}</div>'''
    page("hub-f-shelf", "F — One scroll, a shelf of portraits",
         "RPG is one scroll: Continue on top, your crew as a shelf of portraits (the last is New), then campaigns with their thread clocks. A character opens big on its portrait, with Upload and Edit with Jerv. A campaign lists its jobs to play next, and during downtime you tap a crew member for their sheet. A new character is the same chat with Jerv, ending in a proposal card.",
         [("RPG home", phone(home)), ("A campaign", phone(camp)), ("A character", phone(portrait)), ("Making a character", phone(intake))])


if __name__ == "__main__":
    dir_d()
    dir_e()
    dir_f()
