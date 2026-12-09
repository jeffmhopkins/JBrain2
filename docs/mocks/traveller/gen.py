"""Builds the three Traveller mock directions as clickable static pages (eight phones each).

Every name, number and line here is invented placeholder data. The glossary words are ours,
written for the mock; the real ones come from the private rules pack, each with its page.
"""

import html
import json
import pathlib

OUT = pathlib.Path(__file__).parent

# key: (title, body). Our own plain words for each rule; the rules pack replaces them.
GL = {
    "upp": ("UPP", "Your six characteristics as one line, always in the order STR DEX END INT EDU SOC. "
            "A value over 9 is written as a letter: A is 10, B is 11, C is 12."),
    "dm": ("Characteristic DM", "Each characteristic gives a dice modifier (DM) that you add to any check "
           "using it. 0 gives −3, 1–2 gives −2, 3–5 gives −1, 6–8 gives +0, 9–11 gives +1, "
           "12–14 gives +2, 15 or more gives +3."),
    "str": ("STR · Strength", "Physical power. It also soaks damage once your END has run out."),
    "dex": ("DEX · Dexterity", "Agility, aim and reflexes. Most attacks use it, and so does initiative."),
    "end": ("END · Endurance", "Stamina. Damage comes off END first."),
    "int": ("INT · Intelligence", "Reasoning and awareness. Many technical checks use it."),
    "edu": ("EDU · Education", "What you have learned. Its DM sets how many background skills you start with."),
    "soc": ("SOC · Social Standing", "Where you stand in society. Some careers and some people care a lot."),
    "skill": ("Skill level", "Level 0 means you know enough to avoid the unskilled penalty. Each level above "
              "that adds +1 to checks with the skill."),
    "unskilled": ("Unskilled", "A check with no level at all in the skill takes DM −3."),
    "spec": ("Speciality", "Some skills split into specialities, such as Pilot (small craft). Level 0 covers "
             "every speciality; level 1 and up is per speciality."),
    "career": ("Career", "A job you live four years at a time. The careers, their assignments and their "
               "tables come from the rules pack; the names in this mock are placeholders."),
    "term": ("Term", "Four years in a career. Each term: survive, maybe an event, a skill roll, maybe "
             "advance, then age if it is time."),
    "rank": ("Rank", "Advancing in a career raises your rank. Some ranks give a skill or a bonus."),
    "aging": ("Aging", "From the end of the fourth term (age 34), you roll for aging each term. A low "
              "roll lowers physical characteristics, and later mental ones."),
    "muster": ("Mustering out", "When you leave a career you get one benefit roll per term served, more "
               "once you hold rank. Each roll is on the career's Cash table or its Benefits table, and at most "
               "three of all your rolls may be on Cash."),
    "credits": ("Credits (Cr)", "Money. Cr1,000 is written KCr1; a million is MCr1."),
    "pension": ("Pension", "Staying long enough in some careers pays a yearly pension for life."),
    "debt": ("Medical debt", "A mishap during creation can leave injuries whose treatment you still owe for."),
    "background": ("Background skills", "Before any career you take a few level-0 skills from your homeworld "
                   "and schooling: 3 plus your EDU DM."),
    "assign": ("Rolling characteristics", "Roll 2D six times, then put each total on the characteristic you "
               "choose. Nothing has to go where it was rolled."),
    "survival": ("Survival", "Each term you roll the career's survival check. Make it and the term goes on. "
                 "Miss it and a mishap ends this career; at creation it does not kill you."),
    "event": ("Term event", "Once per term, a roll on the career's events table: a chance, a contact, a rival, a problem."),
    "tables": ("Skill tables", "Each term you pick one table and roll 1D on it: personal development, "
               "service skills, your assignment's skills, or advanced education if your EDU is high enough."),
    "check": ("Check", "Roll 2D, add every DM, and meet or beat the target. Most checks are Average, 8+."),
    "diff": ("Difficulty", "Simple 2+, Easy 4+, Routine 6+, Average 8+, Difficult 10+, Very Difficult 12+, "
             "Formidable 14+, Impossible 16+."),
    "effect": ("Effect", "Your total minus the target. −6 or worse: exceptional failure. −2 to −5: failure. "
               "−1: marginal failure. 0: marginal success. 1 to 5: success. 6 or more: exceptional success. "
               "Effect also adds to damage and can give a DM to a follow-on check."),
    "boonbane": ("Boon and bane", "A boon rolls three dice and keeps the best two. A bane rolls three and "
                 "keeps the worst two. One of each cancels out."),
    "timeframe": ("Timeframe", "How long a task takes. The referee may let you take longer for a better DM, "
                  "or rush it for a worse one."),
    "twod": ("2D", "Two six-sided dice added together. 7 comes up most; 2 and 12 are rare."),
    "initiative": ("Initiative", "At the start of a fight every combatant rolls 2D plus DEX or INT DM. Highest "
                   "acts first, in that order each round."),
    "round": ("Combat round", "About six seconds. You get one significant action and one minor one, or "
              "three minor ones."),
    "range": ("Range", "Each weapon has a range. Close in can help; past it is long range and costs a DM, and far past it is extreme."),
    "damage": ("Damage", "The weapon's dice plus the attack's Effect, minus the target's armour."),
    "dmgorder": ("Where damage goes", "Damage comes off END first. Once END is 0, the rest comes off STR or "
                 "DEX. Two of the three at 0 knocks you out; all three at 0 is death."),
    "armour": ("Armour", "Takes its rating off every hit's damage."),
    "referee": ("The Referee", "Traveller's name for the game master. Here, Vesper runs it."),
    "dton": ("Displacement ton", "A ship's size, in dTons: one dTon is 14 cubic metres, the room a ton of "
             "liquid hydrogen takes up."),
    "jump": ("Jump drive", "Jump-N carries the ship up to N parsecs in one jump. Every jump takes about a "
             "week, however far. It burns fuel equal to 10% of the hull per parsec, and the ship must be "
             "100 diameters out from any world before it jumps."),
    "thrust": ("Thrust", "The manoeuvre drive's acceleration in normal space, in G. Thrust 1 is 1G."),
    "hull": ("Hull points", "How much damage the hull takes before it fails."),
    "fuel": ("Fuel", "Hydrogen in tons, for the jump drive and the power plant. Refined fuel is safe; "
             "unrefined can make a jump go wrong."),
    "payment": ("Ship payments", "Most ships are bought on a mortgage paid every month for decades."),
    "upkeep": ("Maintenance", "A ship needs maintenance paid for every year, usually spread across monthly payments, or things start to fail."),
    "uwp": ("UWP", "A world in one line: starport, size, atmosphere, hydrographics, population, government, "
            "law level, then its tech level after the dash."),
    "starport": ("Starport", "A to E, best to worst, or X for none. It sets what fuel, repairs and "
                 "shipyards you can find."),
    "size": ("Size", "The world's diameter: each step is about 1,600 km."),
    "atmo": ("Atmosphere", "What the air is like. 6 is standard: breathable without gear."),
    "hydro": ("Hydrographics", "How much of the surface is liquid, in tens of percent."),
    "pop": ("Population", "A power of ten: 7 means tens of millions."),
    "gov": ("Government", "The kind of rule. The rules pack names each code."),
    "law": ("Law level", "How strict the law is, weapons first. 0 is no law; higher is stricter."),
    "tl": ("Tech level", "What the world can build and repair. Higher is more advanced."),
}

# The app's InfoIcon (frontend/src/components/icons.tsx), not a text "i": a font's glyph sits
# off-centre in the circle, the drawn one does not.
INFO_SVG = ('<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" aria-hidden="true" '
            'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.01"/></svg>')

ME = "Ines Corra"
UPP = [("STR", 7, 0, "str"), ("DEX", 10, 1, "dex"), ("END", 8, 0, "end"),
       ("INT", 11, 1, "int"), ("EDU", 9, 1, "edu"), ("SOC", 5, -1, "soc")]
SKILLS = [("Electronics", "sensors", 2), ("Pilot", "small craft", 1), ("Astrogation", "", 1),
          ("Vacc Suit", "", 1), ("Mechanic", "", 0), ("Gun Combat", "slug", 0)]
TERMS = [("18–22", "Survey service · Term 1", "Survived. Event: a contact at a far station. Rolled Electronics."),
         ("22–26", "Survey service · Term 2", "Survived. Advanced to rank 1. Rolled Pilot."),
         ("26–30", "Survey service · Term 3", "Survived. Event: a rival from a botched survey. Rolled Vacc Suit."),
         ("30–34", "Free trader · Term 1", "Survived. Aging roll: no change. Mustered out.")]


def sg(n):
    return f"+{n}" if n > 0 else ("+0" if n == 0 else f"−{-n}")


class D:
    """One direction: how a term's explanation is reached."""

    def __init__(self, key):
        self.k = key

    def t(self, label, key, yours="", open_=False):
        y = f' data-y="{html.escape(yours)}"' if yours else ""
        o = ' data-open="1"' if open_ else ""
        if self.k == "c":
            return f'<span class="term" data-k="{key}"{y}{o}>{label}</span>'
        return f'<span class="wi">{label}<button class="i" data-k="{key}"{y}{o}>{INFO_SVG}</button></span>'

    def coach(self, head, body):
        if self.k != "b":
            return ""
        return f'<div class="coach"><div class="k"><span>{head}</span><span class="dim3">Hide</span></div>{body}</div>'

    def top(self, title, right=""):
        if self.k == "c":
            right = right + '<span class="learn">Learn<span class="tog"></span></span>'
        return f'<div class="topbar"><button class="back">‹ Back</button><span class="ttl">{title}</span>{right}</div>'


def chars(d):
    cells = "".join(
        f'<div class="ch"><span>{d.t(n, k)}</span><b>{v}</b><em>{sg(m)}</em></div>'
        for n, v, m, k in UPP)
    return f'<div class="chars">{cells}</div>'


def head_card(d, open_upp=False):
    return f'''<div class="card" style="display:flex;flex-direction:column;gap:10px">
<div style="display:flex;gap:12px;align-items:center"><span class="av me" style="width:52px;height:52px;font-size:20px">I</span>
<div style="flex:1"><b class="bd" style="font-weight:600">{ME}</b><div class="micro dim">Age 34 · 4 {d.t("terms", "term")} · Orlan</div></div></div>
<div style="display:flex;align-items:center;gap:8px"><span class="upp">7A8B95</span>{d.t('<span class="micro dim3">UPP</span>', "upp", "Yours: STR 7, DEX 10 (A), END 8, INT 11 (B), EDU 9, SOC 5.", open_upp)}</div>
<div class="micro dim3">{d.t("Characteristic DMs", "dm", "Yours: DEX 10 gives +1; SOC 5 gives −1.")} under each</div>
{chars(d)}</div>'''


def skills(d, open_key=""):
    rows = "".join(
        f'<div class="row"><div class="n">{d.t(n + (f" ({s})" if s else ""), "spec" if s else "skill")}</div><span class="lvl{" z" if lv == 0 else ""}">{lv}</span></div>'
        for n, s, lv in SKILLS)
    foot = f'<div class="micro dim3" style="padding-top:6px">Anything else: {d.t("unskilled", "unskilled", open_=(open_key == "unskilled"))}, DM −3</div>'
    return f'<div class="card" style="padding:4px 14px 10px">{rows}{foot}</div>'


def career(d):
    rows = "".join(f'<div class="term-row"><span class="age">{a}</span><div><b>{h}</b><div class="dim" style="margin-top:2px">{x}</div></div></div>' for a, h, x in TERMS)
    return f'''<div class="card" style="padding:4px 14px">{rows}</div>
<div class="note">Career names are placeholders; the rules pack supplies the real ones.</div>'''


def money(d):
    return f'''<div class="card" style="padding:6px 14px">
<div class="kv"><span>{d.t("Credits", "credits")}</span><b class="mono">Cr12,400</b></div>
<div class="kv"><span>{d.t("Pension", "pension")}</span><b>None</b></div>
<div class="kv"><span>{d.t("Medical debt", "debt")}</span><b class="mono">Cr0</b></div>
<div class="kv"><span>Ship share</span><b>1</b></div></div>
<div class="card" style="padding:4px 14px">
<div class="row"><div class="n">Vacc suit<small>{d.t("Armour", "armour")} 8 · placeholder item</small></div></div>
<div class="row"><div class="n">Sidearm<small>3D · {d.t("Range", "range")} short · placeholder item</small></div></div>
<div class="row"><div class="n">Hand comm<small>placeholder item</small></div></div></div>'''


def sheet1(d):
    if d.k == "b":
        tabs = '<div class="tabs"><button class="on">Stats</button><button>Skills</button><button>Career</button><button>Gear</button></div>'
        return f'''{d.top(ME)}{tabs}<div class="body">{head_card(d, open_upp=True)}
<div class="sec">Finances</div>{money(d)}</div>'''
    return f'''{d.top(ME, '<span class="badge steel">Traveller</span>' if d.k == "a" else "")}<div class="body">{head_card(d, open_upp=True)}
<div class="sec">Skills</div>{skills(d)}</div>'''


def sheet2(d):
    if d.k == "b":
        tabs = '<div class="tabs"><button>Stats</button><button class="on">Skills</button><button>Career</button><button>Gear</button></div>'
        return f'''{d.top(ME)}{tabs}<div class="body">{skills(d, "unskilled")}
<div class="sec">Career</div>{career(d)}</div>'''
    return f'''{d.top(ME)}<div class="body" style="padding-top:8px"><div class="micro dim3" style="text-align:center">scrolled down</div>
<div class="sec">{d.t("Career history", "career")}</div>{career(d)}
<div class="sec">{d.t("Mustered out", "muster", "Yours: 4 terms and rank 1 gave 5 benefit rolls; 2 went on Cash.", True)}</div>{money(d)}</div>'''


STEPS = ["Characteristics", "Background", "Education", "Careers", "Mustering out", "Connections"]


def stepper(at):
    bars = "".join(f'<i class="{"d" if i < at else "c" if i == at else ""}"></i>' for i in range(len(STEPS)))
    return f'<div class="steps">{bars}</div><div class="micro dim3">Step {at + 1} of {len(STEPS)} · {STEPS[at]}</div>'


def life1(d):
    rolled = [11, 10, 9, 8, 7, 5]
    chips = "".join(f'<span class="chip{" on" if i < 4 else ""}">{v}</span>' for i, v in enumerate(rolled))
    slots = "".join(
        f'<div class="row"><div class="n">{d.t(f"{n}", k)}</div>'
        + (f'<span class="lvl">{v}</span><span class="micro dim3" style="min-width:26px;text-align:right">{sg(m)}</span>' if n in ("DEX", "END", "INT", "EDU") else '<span class="chip" style="min-height:30px;border-style:dashed">Drop here</span>')
        + "</div>" for n, v, m, k in UPP)
    return f'''{d.top("New Traveller")}<div class="body">{stepper(0)}
{d.coach("Step 1 · Characteristics", "<p>You rolled 2D six times. Now place each total on the characteristic you want it on. High numbers where your character is strong.</p>")}
<div class="card scard"><div class="micro dim">{d.t("Your six rolls", "assign", "Rolled 5+6, 4+6, 3+6, 2+6, 3+4, 1+4.")}</div><div class="chiprow">{chips}</div>
<div class="micro dim3">7 and 5 left to place</div></div>
<div class="card" style="padding:4px 14px">{slots}</div>
<div class="msg info micro">Each number gives a {d.t("DM", "dm", "Your 11 on INT gives +1; a 5 would give −1.", True)}: the bands show beside it as you place.</div>
<button class="btn block" disabled style="opacity:.5">Next: background skills</button></div>'''


def life2(d):
    return f'''{d.top("New Traveller")}<div class="body">{stepper(3)}
{d.coach("Term 2 · Survival", "<ol><li>Roll survival (now)</li><li>Event or mishap</li><li>Pick a skill table, roll it</li><li>Try to advance</li><li>Stay or leave</li></ol>")}
<div class="card scard"><div class="micro dim3">Survey service · Term 2 · age 22</div>
<h3><span>{d.t("Survival", "survival", "", True)}: END 7+</span></h3>
<div class="parts"><span>{d.t("2D", "twod")}</span><span class="v">?</span>
<span>END 8 {d.t("DM", "dm")}</span><span class="v">+0</span>
<span class="tot">You need 7 or more on the dice</span><span class="v tot">7+</span></div>
<div class="micro" style="line-height:1.6"><span class="ok-t">7 or more:</span> the term goes on, roll an event.<br>
<span class="bad-t">6 or less:</span> a mishap. You leave this career at once, with no benefit roll for this term.<br>
<span class="dim3">That is a 58% chance to make it.</span></div></div>
<button class="btn pri block">Pick your dice (2D)</button>
<div class="note">Career, target and outcomes are placeholders; the rules pack supplies them.</div></div>'''


def stream_head(d):
    return f'''{d.top("Orlan Highport")}
<div class="strip"><div class="s"><span class="av gm">V</span>{d.t("Referee", "referee")}</div><div class="s"><span class="av me on">I</span>Ines</div>
<div class="s"><span class="av ai">T</span>Tolle</div><div class="s"><span class="av ai">M</span>Marn</div></div>'''


def play1(d):
    return f'''{stream_head(d)}<div class="body" style="gap:10px">
<div class="gm"><span class="who">Vesper · Referee</span><span class="tx">The cargo manifest says machine parts. The crate is cold to the touch and humming. Tolle wants to know what is inside before it goes in the hold.</span></div>
<div class="pc me"><span class="who">Ines · you</span><span class="tx">I run the handheld sensor over it, slow.</span></div>
{d.coach("A check", "<p>Vesper called for a check. Dice plus your DMs against the target; how far over or under is the Effect.</p>")}
<div class="roll"><div class="hd"><b>Ines · Electronics (sensors)</b><span style="flex:1"></span>{d.t('<span class="badge steel">Average 8+</span>', "diff")}</div>
<div class="dice">{die(4)}{die(5)}<span class="sm dim" style="margin-left:4px">= 9</span></div>
<div class="parts"><span>INT 11 {d.t("DM", "dm")}</span><span class="v">+1</span><span>Electronics (sensors) {d.t("level", "skill")}</span><span class="v">+2</span>
<span class="tot">Total vs 8</span><span class="v tot">12</span></div>
<div class="effect">{d.t('<span class="micro dim">Effect</span>', "effect", "Yours: 12 − 8 = +4, a success. Vesper reads a +4 as a clean, clear reading.", True)}<span class="big ok-t">+4</span><span class="sm ok-t">Success</span></div></div>
<div class="gm"><span class="who">Vesper · Referee</span><span class="tx">A cryo unit, running. Inside, a sealed biological sample and a customs seal that is three weeks out of date.</span></div></div>'''


def die(v):
    return f'<span class="die {"hi" if v >= 5 else "mid" if v >= 3 else "lo"}">{v}</span>'


def play2(d):
    return f'''{stream_head(d)}<div class="body" style="gap:10px;opacity:.4">
<div class="gm"><span class="who">Vesper · Referee</span><span class="tx">The squall hits the landing field sideways. The pad lights vanish in rain.</span></div></div>
<div class="body" style="position:absolute;left:0;right:0;bottom:0;gap:10px;flex:none">
{d.coach("Your roll, before you make it", "<p>Read the target and every DM first. A bane means three dice, worst two kept.</p>")}
<div class="roll mine"><div class="hd" style="color:var(--steel-text)"><b>Your move · Pilot (small craft)</b><span style="flex:1"></span>{d.t('<span class="badge decoy">Difficult 10+</span>', "diff")}</div>
<div class="micro dim">Put the cutter down on pad 3 in the squall.</div>
<div class="parts"><span>DEX 10 {d.t("DM", "dm")}</span><span class="v">+1</span><span>Pilot (small craft) {d.t("level", "skill")}</span><span class="v">+1</span>
<span>{d.t("Bane", "boonbane", "Yours: the squall. Roll 3 dice, keep the worst 2.", True)}: crosswind</span><span class="v">3D, worst 2</span>
<span>{d.t("Timeframe", "timeframe")}</span><span class="v">1D × 10 s</span>
<span class="tot">Dice needed</span><span class="v tot">8+</span></div>
<div class="micro dim3">Effect 0 or better lands her. Below 0, Vesper says what goes wrong.</div>
<button class="btn pri block">Pick your dice (3)</button></div></div>'''


def combat(d):
    def row(init, av, cls, name, sub, s, dx, e, now=False):
        def m(cur, mx, n):
            w = int(100 * cur / mx)
            tone = "" if cur / mx > .6 else "w" if cur > 0 else "b"
            return f'<span>{n}<span class="m"><i class="{tone}" style="width:{w}%"></i></span>{cur}</span>'
        return f'''<div class="cb{" now" if now else ""}"><span class="init">{init}</span><div style="display:flex;gap:9px;align-items:center"><span class="av {cls}" style="width:30px;height:30px;font-size:12px">{av}</span>
<div style="min-width:0"><div class="sm">{name}</div><div class="meters">{m(*s, "STR")}{m(*dx, "DEX")}{m(*e, "END")}</div></div></div><span class="micro dim3">{sub}</span></div>'''
    rows = (row(11, "I", "me", "Ines · you", "In range", (7, 7), (10, 10), (3, 8), True)
            + row(9, "G", "", "Dock guard 1", "In range", (8, 8), (7, 7), (7, 7))
            + row(8, "T", "ai", "Tolle", "Cover", (9, 9), (6, 6), (9, 9))
            + row(6, "G", "", "Dock guard 2", "In range", (4, 8), (6, 6), (0, 7)))
    return f'''{d.top("Fight · Bay 4", '<span class="badge n">Round 2</span>')}<div class="body" style="gap:10px">
{d.coach("Round 2 · your turn", "<p>One significant action (shoot, run, first aid) and one minor (move, draw, aim), or three minor.</p>")}
<div class="card" style="padding:4px 10px"><div class="micro dim3" style="display:flex;justify-content:space-between;padding:6px 0 2px"><span>{d.t("Initiative", "initiative")}</span><span>{d.t("Round", "round")} 2 · 6 s</span></div>{rows}</div>
<div class="roll"><div class="hd"><b>Ines shoots Dock guard 2</b><span style="flex:1"></span><span class="badge steel">Average 8+</span></div>
<div class="dice">{die(6)}{die(3)}<span class="sm dim" style="margin-left:4px">+1 DEX, +0 Gun Combat = 10</span></div>
<div class="effect"><span class="micro dim">{d.t("Effect", "effect")}</span><span class="big ok-t">+2</span><span class="sm ok-t">Hit</span></div>
<div class="parts"><span>{d.t("Damage", "damage")} 3D (4, 2, 5)</span><span class="v">11</span><span>+ Effect</span><span class="v">+2</span>
<span>− {d.t("Armour", "armour")}</span><span class="v">−2</span><span class="tot">Damage</span><span class="v tot">11</span></div>
<div class="micro dim">{d.t("7 off END, then 4 off STR", "dmgorder", "Guard 2: END 7 → 0, the other 4 → STR 8 → 4. One more at 0 and he is out.", True)}</div></div>
</div>'''


def ship(d):
    return f'''{d.top("Halyard Spur")}<div class="body">
<div class="card scard"><div class="micro dim3">Ship class from the rules pack · placeholder</div>
<h3><span>Halyard Spur</span><span class="badge n">Docked · Orlan</span></h3>
<div class="stat"><div><b>200</b><span>{d.t("dTons", "dton")}</span></div><div><b>J-2</b><span>{d.t("Jump", "jump", "Yours: Jump-2 burns 40 tons of fuel for a 2-parsec jump.", True)}</span></div>
<div><b>1G</b><span>{d.t("Thrust", "thrust")}</span></div><div><b>80</b><span>{d.t("Hull", "hull")}</span></div>
<div><b>41/41</b><span>{d.t("Fuel t", "fuel")}</span></div><div><b>64</b><span>Cargo t</span></div></div></div>
<div class="sec">Crew</div><div class="card" style="padding:4px 14px">
<div class="seat"><span class="av me">I</span><div class="tx"><b>Ines · Pilot</b><span>Pilot (small craft) 1</span></div></div>
<div class="seat"><span class="av ai">T</span><div class="tx"><b>Tolle · Engineer</b><span>Persona</span></div></div>
<div class="seat"><span class="av ai">M</span><div class="tx"><b>Marn · Astrogator</b><span>Persona</span></div></div></div>
<div class="sec">Money</div><div class="card" style="padding:6px 14px">
<div class="kv"><span>{d.t("Monthly payment", "payment")}</span><b class="mono">Cr48,000</b></div>
<div class="kv"><span>{d.t("Maintenance", "upkeep")}</span><b class="mono">Cr4,000 / mo</b></div>
<div class="kv"><span>Ship's account</span><b class="mono">Cr61,250</b></div></div>
<div class="note">Every number on this ship is invented for the mock.</div></div>'''


def world(d):
    code = "B564745-8"
    dec = [("B", "starport", "Starport", "Good: refined fuel, repairs"), ("5", "size", "Size", "About 8,000 km across"),
           ("6", "atmo", "Atmosphere", "Standard, breathable"), ("4", "hydro", "Hydrographics", "About 40% water"),
           ("7", "pop", "Population", "Tens of millions"), ("4", "gov", "Government", "Name from the rules pack"),
           ("5", "law", "Law level", "Moderate"), ("8", "tl", "Tech level", "Name from the rules pack")]
    rows = "".join(f'<div class="dec"><span class="c">{c}</span><div><b>{d.t(n, k, open_=(k == "starport"))}</b><span class="dim">{x}</span></div><span></span></div>' for c, k, n, x in dec)
    spans = "".join(f'<span class="{"on" if i == 0 else ""}">{ch}</span>' for i, ch in enumerate(code))
    return f'''{d.top("Orlan")}<div class="body">
<div class="card scard"><div class="micro dim3">World · placeholder</div>
<div style="display:flex;align-items:center;gap:8px"><div class="uwp">{spans}</div>{d.t('<span class="micro dim3">UWP</span>', "uwp")}</div>
<div class="micro dim">Visited · 3 days on the highport</div></div>
<div class="card" style="padding:4px 14px">{rows}</div>
<div class="note">Only what the table has seen shows here.</div></div>'''


SCREENS = [("Sheet", sheet1), ("Sheet, further down", sheet2), ("Lifepath · characteristics", life1),
           ("Lifepath · a term's survival roll", life2), ("A check, read", play1), ("Your roll, before you make it", play2),
           ("Combat tracker and an attack", combat), ("Ship", ship)]

DIRS = {
    "a": ("A — The ⓘ beside every term",
          "The RPG's own pattern: a small grey ⓘ next to each Traveller term, a tap floats a short box under it with a "
          "line worked from your own numbers. The sheet is one long scroll. Tap any ⓘ; one is open on each phone."),
    "b": ("B — A coach card on every step, ⓘ on the terms",
          "As A, plus a violet coach card at the top of each step that says what is happening now and what comes "
          "next (hideable once learned). The sheet is four tabs: Stats, Skills, Career, Gear."),
    "c": ("C — Every term a dotted word, a glossary sheet",
          "No ⓘ: every Traveller word is underlined with dots and opens a glossary sheet from the bottom, with your "
          "numbers, related terms to hop to and the page. A Learn switch in the header hides the dots once you "
          "know the game."),
}

RELATED = {"upp": ["dm", "str", "dex"], "dm": ["check", "upp"], "effect": ["check", "diff", "damage"],
           "boonbane": ["check", "twod"], "survival": ["term", "career"], "muster": ["credits", "pension"],
           "jump": ["fuel", "dton", "thrust"], "starport": ["uwp", "fuel"], "dmgorder": ["damage", "armour", "end"]}

JS = """
const GL = %s, REL = %s, MODE = %s;
function close(ph) { ph.querySelectorAll('.pop,.gsheet').forEach(e => e.remove()); ph.querySelectorAll('.on[data-k]').forEach(e => e.classList.remove('on')); }
function fill(box, k, yours, sheet) {
  const [t, b] = GL[k], y = yours ? `<p class="yours">${yours}</p>` : '';
  const rel = sheet ? (REL[k] || []).map(r => `<button class="chip" data-hop="${r}">${GL[r][0]}</button>`).join('') : '';
  box.innerHTML = (sheet ? '<div class="grab"></div>' : '') + `<div class="hd"><span class="t">${t}</span><button class="x">✕</button></div><p>${b}</p>${y}` +
    (rel ? `<div class="rel">${rel}</div>` : '') + `<span class="src">Core Rulebook, page from the rules pack</span>`;
  box.querySelector('.x').onclick = () => close(box.closest('.phone'));
  box.querySelectorAll('[data-hop]').forEach(c => c.onclick = ev => { ev.stopPropagation(); fill(box, c.dataset.hop, '', sheet); });
}
function open(el) {
  const ph = el.closest('.phone'), sheet = MODE === 'c';
  if (sheet && ph.classList.contains('nolearn')) return;
  const was = el.classList.contains('on'); close(ph); if (was) return;
  el.classList.add('on');
  const box = document.createElement('div');
  box.className = sheet ? 'gsheet' : 'pop';
  ph.appendChild(box);
  fill(box, el.dataset.k, el.dataset.y, sheet);
  if (!sheet) {
    const pr = ph.getBoundingClientRect(), r = el.getBoundingClientRect();
    let top = r.bottom - pr.top + 6;
    if (top + box.offsetHeight > pr.height - 8) top = r.top - pr.top - box.offsetHeight - 6;
    box.style.top = top + 'px';
  }
}
document.querySelectorAll('.learn').forEach(l => l.addEventListener('click', ev => {
  ev.stopPropagation(); const ph = l.closest('.phone'); close(ph); ph.classList.toggle('nolearn');
}));
document.querySelectorAll('.coach .k span:last-child').forEach(h => h.addEventListener('click', ev => {
  ev.stopPropagation(); const c = h.closest('.coach'), hid = c.classList.toggle('folded'); h.textContent = hid ? 'Show' : 'Hide';
}));
document.querySelectorAll('[data-k]').forEach(e => e.addEventListener('click', ev => { ev.stopPropagation(); open(e); }));
document.querySelectorAll('.phone').forEach(ph => ph.addEventListener('click', ev => { if (!ev.target.closest('.pop,.gsheet')) close(ph); }));
document.querySelectorAll('[data-open]').forEach(open);
"""


def build(key):
    d = D(key)
    title, sub = DIRS[key]
    cols = "".join(f'<div><p class="cap">{cap}</p><div class="phone">{fn(d)}</div></div>' for cap, fn in SCREENS)
    js = JS % (json.dumps(GL, ensure_ascii=False), json.dumps(RELATED), json.dumps(key))
    (OUT / f"{key}-{['ibox', 'coach', 'glossary'][ord(key) - 97]}.html").write_text(
        f'''<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="../rpg/shared.css"><link rel="stylesheet" href="../rpg/rpg.css"><link rel="stylesheet" href="traveller.css"></head>
<body><p class="dir">{title}</p><p class="dirsub">{sub} All data is invented; glossary words are placeholders for the rules pack's.</p>
<div class="row4">{cols}</div><script>{js}</script></body></html>''')


def world_page():
    """The world card, the same in all three, shown once in each pattern."""
    cols = "".join(f'<div><p class="cap">{DIRS[k][0].split(" — ")[0]}: world card</p><div class="phone">{world(D(k))}</div></div>' for k in "abc")
    js = JS.replace("MODE = %s", "MODE = 'a'") % (json.dumps(GL, ensure_ascii=False), json.dumps(RELATED))
    js = js.replace("MODE === 'c'", "el.classList.contains('term')")
    (OUT / "world.html").write_text(
        f'''<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><title>World card, UWP decoded</title>
<link rel="stylesheet" href="../rpg/shared.css"><link rel="stylesheet" href="../rpg/rpg.css"><link rel="stylesheet" href="traveller.css"></head>
<body><p class="dir">The world card · UWP decoded, in each direction</p><p class="dirsub">A world's one-line code, each digit decoded beside it. Invented world.</p>
<div class="row4">{cols}</div><script>{js}</script></body></html>''')


if __name__ == "__main__":
    for k in "abc":
        build(k)
    world_page()
