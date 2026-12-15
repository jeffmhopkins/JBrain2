"""What the Traveller referee and each Traveller seat are told (`TRAVELLER_PLAN.md` §5, T3).

The dice-pool game's sheets (`rpg/sheet.py`) render playbooks, stress and clocks; a Traveller
game has none of those. These render the same turn shape (the numbers handed over afresh every
turn, the referee's copy with what only it may see) from Traveller's own sheet: the UPP and each
characteristic's DM, skills, condition, credits, the fight in initiative order and the time
passed. The chapter's book sections are listed for the referee, never their text: it reads one
with `read_book` when the scene needs it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, Final

from jbrain.rpg.sheet import note_text, npc_roster, pack_text, safe, seat_name
from jbrain.rpg.store import NoteRow
from jbrain.rpg.table import taken_back
from jbrain.rpg.traveller.business import business_text, market_text
from jbrain.rpg.traveller.facts import fact_lines
from jbrain.rpg.traveller.play import (
    JUMP_SPACE,
    body_of,
    combat_text,
    condition,
    elapsed,
    traveller_line,
)
from jbrain.rpg.traveller.space_play import space_text, station_of

REFEREE_TOOLS: Final = (
    "frame_scene",
    "spotlight",
    "call_for_check",
    "opposed_check",
    "start_combat",
    "attack",
    "apply_damage",
    "next_round",
    "end_combat",
    "start_space_combat",
    "manoeuvre",
    "ship_attack",
    "ship_action",
    "salvo_impact",
    "space_round",
    "end_space_combat",
    "heal",
    "credits",
    "gear",
    "shop",
    "pass_time",
    "study",
    "encounter",
    "reaction",
    "ship",
    "jump",
    "travel",
    "world",
    "cargo",
    "trade",
    "upkeep",
    "fact",
    "adventure",
    "appearance",
    "look_up_rules",
    "read_book",
    "npc_add",
    "npc_update",
    "gm_note",
    "end_scene",
    "end_game",
)
SECTIONS_SHOWN: Final = 60


def pending_text(state: dict[str, Any]) -> str:
    p = state.get("pending")
    if p is None:
        return "Nothing: it is the referee's turn."
    who = seat_name(state, p["seat"])
    if p["type"] == "move":
        return f"{who} to say what they do."
    task = p.get("skill") or p.get("characteristic")
    return (
        f"{who} to roll a {p.get('difficulty')} ({p.get('target')}+) {task} check:"
        f" {p.get('why', '')}"
    )


def _crew(
    state: dict[str, Any],
    *,
    private: bool,
    skip: str | None = None,
    stories: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[str]:
    """`stories` adds each Traveller's past, for the referee: without it the owner's first game
    introduced an AI crew member as "strong as an ox, army-trained" and nothing else."""
    out = []
    for s in state["seats"]:
        if s["seat"] in ("gm", skip) or s["kind"] == "empty":
            continue
        line = f"- {s['seat']}: {traveller_line(s['sheet'], private=private)}"
        if s["sheet"].get("marks"):
            line += f"\n  Marked in play: {safe(s['sheet']['marks'])}"
        if stories is not None:
            story = stories.get(s["seat"]) or {}
            line += f"\n  Their past: {past(s['sheet'], story)}"
            look = story.get("look")
            if isinstance(look, str) and look.strip():
                line += f"\n  How they look now: {safe(look.strip())}"
        out.append(line)
    return out


PAST_MAX: Final = 900
_LABELS: Final = {"look": "How they look now", "personality": "Personality"}
_EVENTS: Final = ("event", "mishap", "event roll")


def past(sheet: Mapping[str, Any], story: Mapping[str, Any]) -> str:
    """Who a Traveller was before play: the history the owner saved, or else what the lifepath
    made of them (careers, how each ended, and what happened in them, without the rules'
    instructions). A Traveller with no written history played as nothing but their numbers."""
    written = story.get("history")
    if isinstance(written, str) and written.strip():
        return _clip(safe(written.strip()))
    try:
        return _clip(safe(_lifepath_past(sheet.get("lifepath") or {})))
    except (AttributeError, TypeError, ValueError):
        # A sheet the engine did not make must not cost the referee its turn.
        return "(not recorded)"


def _clip(text: str) -> str:
    """At most PAST_MAX, cut at a sentence's end where there is one."""
    if len(text) <= PAST_MAX:
        return text
    cut = text[:PAST_MAX]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > 0 else cut.rsplit(" ", 1)[0] + "\u2026"


def _lifepath_past(path: Mapping[str, Any]) -> str:
    left = path.get("last_left") or {}
    bits = []
    for c in path.get("careers") or []:
        career = str(c.get("career", "")).replace("_", " ").capitalize()
        where = str(c.get("assignment", "")).replace("_", " ")
        terms = int(c["terms"]) if str(c.get("terms", "")).isdigit() else 0
        officer = " as an officer" if c.get("officer_rank") else ""
        line = f"{career} ({where}), {terms} term{'s' if terms != 1 else ''}{officer}"
        if left.get("career") == c.get("career") and left.get("ejected"):
            line += ", forced out"
        bits.append(line)
    said: list[str] = []
    for e in path.get("log") or []:
        text = str(e.get("text") or "").strip() if e.get("what") in _EVENTS else ""
        # The table's own words up to the rule they then set: "Surrounded and outnumbered by
        # the enemy, you hold out until relief arrives." without "Gain DM+2 to ...".
        first = re.split(r"(?<=[.!?])\s+", text)[0] if text else ""
        first = re.sub(r"\s*\([^)]*\)|\s+-\s.*$", "", first).strip()
        # A bare table result ("Navy.") or a roll instruction says nothing of who they were.
        if len(first.split()) < 2 or first.startswith(("Roll ", "Life Event")):
            continue
        first = first if first[-1] in ".!?" else first + "."
        if first not in said:
            said.append(first)
    out = "; ".join(bits) or "no career"
    if said:
        out += ". In service: " + " ".join(said)
    return out


_COUNTS = ("no Travellers", "one Traveller", "two Travellers", "three Travellers")


def _count(n: int) -> str:
    return _COUNTS[n] if n < len(_COUNTS) else f"{n} Travellers"


def _plot(brief: dict[str, Any] | None) -> str:
    if not brief:
        return ""
    private = bool(brief.get("private"))
    out = ""
    if brief.get("plot"):
        title = pack_text(brief["plot"].get("title"), private=private)
        pitch = pack_text(brief["plot"].get("pitch"), private=private)
        out += f"\nThis game's chapter: {title}: {pitch}"
    if brief.get("plot_notes"):
        out += (
            "\nYour hidden notes on this chapter (reveal them through play, never all at"
            f" once):\n{pack_text(brief['plot_notes'], private=private)}"
        )
    if brief.get("story_so_far"):
        out += "\nThe campaign so far:\n" + "\n".join(f"- {x}" for x in brief["story_so_far"])
    return out


def _off_book(state: dict[str, Any]) -> str:
    found = state["table"].get("off_book")
    if not found:
        return ""
    return (
        "\nTERM BOUND: your last narration named "
        + ", ".join(safe(str(x)) for x in found)
        + ", which the rules do not have. Never use it again: name what the rulebook has"
        " (look_up_rules), or describe the thing plainly."
    )


# Crew moves with no check, past which the sheet asks for one. The real table rolled about
# thirty checks in an episode, about one every two or three moves in a tense scene; the first
# all-AI Death Station game rolled nine in 67 crew moves, five of them unskilled Recon
# (2026-12-14).
CHECK_GAP: Final = 4
# How many of the referee's own last turns the pacing notes read.
PACE_TURNS: Final = 3
# A closing menu, "Push on, or hold here?": a comma before the "or", in the last question.
_EITHER_OR: Final = re.compile(r",\s+or\b[^.!?]*\?\s*$", re.I)


def pacing(state: dict[str, Any], transcript: Sequence[dict[str, Any]]) -> str:
    """Notes on the referee's own pacing in this scene, from the transcript: too long with no
    check, the same skill or no skill every time, and every turn ending on an either-or. Each
    is a line the prompt already asks for, which play drifted from. Outside a fight only,
    where the rounds pace it, and only the checks the referee called: a fight's opening
    Tactics roll, which the rules make, counts for neither."""
    if state["scene"].get("number", 0) == 0 or state.get("combat") or state.get("space"):
        return ""
    opened = max((i for i, e in enumerate(transcript) if e.get("t") == "scene"), default=-1)
    scene = transcript[opened + 1 :]
    crew = {s["seat"] for s in state["seats"] if s["seat"] != "gm" and s["kind"] != "empty"}
    at = [
        i
        for i, e in enumerate(scene)
        if e.get("t") == "roll"
        and e.get("roll") == "check"
        and not e.get("by_rule")
        and e.get("seat") in crew
    ]
    checks = [scene[i] for i in at]
    moves = sum(
        1
        for e in scene[(at[-1] if at else -1) + 1 :]
        if e.get("t") == "speech"
        and e.get("seat") in crew
        and not e.get("reply_to")
        and not e.get("said")
    )
    out: list[str] = []
    if moves >= CHECK_GAP and state.get("pending") is None:
        out.append(
            f"No check in the crew's last {moves} moves. When a move could fail where failing"
            " matters, call one with the skill the Traveller is really using: Persuade,"
            " Deception or Streetwise to talk someone round or read them, Education or a"
            " Science to know a name, place or piece of tech that matters, Electronics,"
            " Mechanic or Engineer for gear, Stealth or Athletics under strain. A failure"
            " turns the story."
        )
    recent = checks[-PACE_TURNS:]
    if len(recent) == PACE_TURNS:
        skills = {str(c.get("skill") or "") for c in recent}
        if len(skills) == 1 and (skill := skills.pop()):
            out.append(
                f"Your last {PACE_TURNS} checks were all {safe(skill)}: reach for another"
                " skill next."
            )
        if all(_unskilled(c) for c in recent):
            out.append(
                f"None of the last {PACE_TURNS} checks used a skill its Traveller has. Their"
                " sheets show what each is good at: call the next check on a skill they have."
            )
    said = [e for e in scene if e.get("t") == "narration" and e.get("seat") == "gm"]
    ends = [str(e.get("text") or "").strip() for e in said[-PACE_TURNS:]]
    if len(ends) == PACE_TURNS and all(_EITHER_OR.search(t) for t in ends):
        out.append(
            f"Your last {PACE_TURNS} turns each ended on an either-or choice. End this one open:"
            ' an NPC\'s words, something happening, or a plain "What do you do?".'
        )
    return "".join(f"\nPacing: {line}" for line in out)


def _unskilled(check: Mapping[str, Any]) -> bool:
    return any("unskilled" in str(d.get("source") or "") for d in check.get("dms") or ())


def _all_down(state: dict[str, Any]) -> bool:
    crew = [s for s in state["seats"] if s["seat"] != "gm" and s["kind"] != "empty"]
    return bool(crew) and all(
        s["sheet"].get("dead")
        or condition(body_of(s["sheet"]), awake=bool(s["sheet"].get("awake")))
        in ("unconscious", "dead")
        for s in crew
    )


def referee_sheet(
    state: dict[str, Any],
    *,
    kind: str,
    stage: str,
    sessions: int,
    notes: Sequence[NoteRow],
    brief: dict[str, Any] | None,
    books: Sequence[str],
    sections: Sequence[str],
    stories: Mapping[str, Mapping[str, Any]] | None = None,
    adventure: str = "",
) -> str:
    hidden = [n for n in notes if n.kind == "note"]
    owed = ", ".join(seat_name(state, s) for s in state["table"].get("round", [])) or "nobody"
    if sections:
        shown = list(sections)[:SECTIONS_SHOWN]
        book_line = "This chapter's book sections (read_book reads one by name): " + "; ".join(
            safe(x) for x in shown
        )
    elif books:
        book_line = "The adventure's book is " + ", ".join(books) + ": read_book lists or finds"
        book_line += " its sections."
    else:
        book_line = "This campaign has no adventure book on the box: play from your notes."
    ship = state.get("ship") or {}
    crew = _crew(state, private=True, stories=stories or {})
    return (
        "THE STATE SHEET (code keeps these numbers; trust them over memory)\n"
        f"Game: {kind} game, campaign stage {stage}, session {sessions or 1}.{_plot(brief)}\n"
        f"{book_line}\n"
        + (f"{adventure}\n" if adventure else "")
        + f"Scene {state['scene'].get('number', 0)}: {safe(state['scene'].get('title'))}\n"
        f"Time since the game began: {elapsed((state.get('time') or {}).get('seconds', 0))}.\n"
        # The book's party size is a guess at the table's: the model read "the four of you"
        # from a pack's opening to a crew of two, so the real count is stated outright.
         + f"The crew: {_count(len(crew))}, whatever number the book assumes"
        " (UPP is STR DEX END INT EDU SOC):\n"
        + "\n".join(crew)
        + (f"\nTheir ship: {ship_line(ship)}" if ship.get("name") else "")
        + (f"\nAboard: {business_text(ship)}" if business_text(ship) else "")
        + (f"\n{market_text(state)}" if market_text(state) else "")
        + (f"\nJump: {jump_line(state)}" if state.get("jump") or _adrift(ship) else "")
        + (f"\nWorlds the crew has seen: {worlds_line(state)}" if state.get("worlds") else "")
        + _shop_line(state)
        + _facts_block(notes, gm=True)
        + _off_book(state)
        + f"\nFight: {combat_text(state, gm=True)}\n"
        + (f"Space fight: {space_text(state, gm=True)}\n" if state.get("space") else "")
        + f"NPCs:\n{npc_roster(notes, gm=True)}\n"
        "Your hidden notes:\n"
        + ("\n".join(f"- {note_text(n.body, 'text')}" for n in hidden[-20:]) or "- (none)")
        + f"\nStill owed the spotlight this round: {owed}.\n"
        f"Turns this session: {state['budget']['turns']} of {state['budget']['turn_cap']}.\n"
        f"Waiting on: {pending_text(state)}"
        + (
            "\nEvery Traveller is down. Say what happens while they lie there, then wake or heal"
            " them as the rules say (heal), let time pass, or end_game if none can come back."
            if _all_down(state)
            else ""
        )
    )


def _shop_line(state: dict[str, Any]) -> str:
    trip = state.get("shop")
    if not isinstance(trip, dict):
        return ""
    return (
        f"\nShopping: the shop at {safe(trip.get('place'))} is open, up to TL{trip.get('tl')}."
        " The players buy on their own screens; close it (shop, open false) when they move on."
    )


def _facts_block(notes: Sequence[NoteRow], *, gm: bool) -> str:
    """The standing facts (`TRAVELLER_TABLE_MEMORY_PLAN.md` §2), newest first; empty when
    there are none, so a game that keeps none reads as before."""
    lines = fact_lines([n for n in notes if n.kind == "fact"], gm=gm)
    if not lines:
        return ""
    head = "Standing facts (true until changed with fact)" if gm else "What stands now"
    return f"\n{head}:\n{lines}"


def traveller_seat_sheet(
    state: dict[str, Any], seat: str, *, story: dict[str, Any], notes: Sequence[NoteRow]
) -> str:
    me = next(s for s in state["seats"] if s["seat"] == seat)
    story_lines = "\n".join(
        f"  {_LABELS.get(k, k.capitalize())}: {safe(v)}"
        for k, v in story.items()
        if isinstance(v, str) and v.strip()
    )
    return (
        "YOUR SHEET (code keeps these numbers; trust them over memory)\n"
        f"You play {seat}: {traveller_line(me['sheet'], private=True)}\n"
        + (f"Marked in play: {safe(me['sheet']['marks'])}\n" if me["sheet"].get("marks") else "")
        + (f"Who they are:\n{story_lines}\n" if story_lines else "")
        + (
            ""
            if str(story.get("history") or "").strip()
            else f"Your past, from your careers: {past(me['sheet'], story)}\n"
        )
        + "The rest of the crew:\n"
        + ("\n".join(_crew(state, private=False, skip=seat)) or "- (nobody)")
        + _facts_block(notes, gm=False)
        + f"\nFight: {combat_text(state, gm=False)}\n"
        + (
            f"Space fight: {space_text(state, gm=False)}\n"
            f"Your station: {station_of(state, seat) or 'none'}.\n"
            if state.get("space")
            else ""
        )
        + f"People you have met:\n{npc_roster(notes, gm=False)}\n"
        f"Scene {state['scene'].get('number', 0)}: {safe(state['scene'].get('title'))}\n"
        f"Waiting on: {pending_text(state)}"
    )


def traveller_table_sheet(
    state: dict[str, Any], *, notes: Sequence[NoteRow], brief: dict[str, Any] | None
) -> str:
    """What every player can see, for the owner's side questions: no referee notes, no NPC's
    hidden side, nothing of the adventure's pages."""
    scene = state["scene"]
    plot = (brief or {}).get("plot") or {}
    return (
        "THE TABLE (what every player can see)\n"
        + (f"The job: {safe(plot.get('pitch'))}\n" if plot.get("pitch") else "")
        + "The Travellers:\n"
        + ("\n".join(_crew(state, private=True)) or "- (nobody)")
        + _facts_block(notes, gm=False)
        + f"\nFight: {combat_text(state, gm=False)}\n"
        + (f"Space fight: {space_text(state, gm=False)}\n" if state.get("space") else "")
        + f"People the crew has met:\n{npc_roster(notes, gm=False)}\n"
        f"Scene {scene.get('number', 0)}: {safe(scene.get('title'))}\n"
        + (
            f"Earlier scenes:\n{safe(scene['summary_so_far'])}\n"
            if scene.get("summary_so_far")
            else ""
        )
        + f"Waiting on: {pending_text(state)}"
    )


def opening(state: dict[str, Any], transcript: Sequence[dict[str, Any]], pitch: str) -> str:
    """What the referee is asked to do this turn: session zero first, as the dice-pool game's
    runner does, with no clocks (a Forged in the Dark rule, not a Traveller one)."""
    if state["scene"].get("number", 0) > 0:
        return "It is your turn. Go on with the game."
    crew = [s for s in state["seats"] if s["seat"] not in ("gm",) and s["kind"] != "empty"]
    # Turns, not lines: a crewmate's answer is not their introduction, and the owner's
    # spoken line before his move (`said`) is part of the one turn.
    said = Counter(
        e.get("seat")
        for e in transcript
        if e.get("t") == "speech" and not e.get("reply_to") and not e.get("said")
    )
    left = [s for s in crew if not said[s["seat"]]]
    # Then one connection each, ringwise so every Traveller is tied to the next: a crew that
    # only ever introduced itself played as strangers who never spoke a line to each other,
    # where the real table's crew had a shared past to needle each other with (2026-12-14).
    unlinked = [s for s in crew if said[s["seat"]] < 2] if len(crew) > 1 else []
    # Struck words never opened the game: a taken-back preamble is said again as one.
    gone = taken_back(transcript)
    opened = any(e.get("t") == "narration" and i not in gone for i, e in enumerate(transcript))
    job = f"\n\nThe adventure's opening: {pitch}" if pitch else ""

    def named(seat: dict[str, Any]) -> str:
        return f"{safe(seat['sheet']['name'])} ({seat['seat']})"

    if not opened:
        first = named(left[0]) + "'s" if left else "the first Traveller's"
        return (
            "The game begins with session zero, before any scene: do not frame_scene or call"
            " for a check yet. In plain text, up to about 250 words, set the table as a"
            " referee does out loud: where in Charted Space this is, as the adventure's opening"
            " and your notes give it, and where the Travellers are now, naming each with a few"
            " words of their career from their sheet. Do not describe their looks or"
            f" feelings: each player will. Then put the spotlight on {first} player and ask"
            " them to introduce their Traveller." + job
        )
    if left:
        return (
            "Session zero goes on, still before any scene. In a sentence or two, react to"
            " the introduction you just heard if it fits, then put the spotlight on"
            f" {named(left[0])} and ask them to introduce their Traveller the same way." + job
        )
    if unlinked and not state.get("pitched"):
        me = unlinked[0]
        other = crew[(crew.index(me) + 1) % len(crew)]
        return (
            "Session zero ends with connections, as the Traveller rules do: in a sentence,"
            f" put the spotlight on {named(me)} and ask them one pointed question that ties"
            f" their Traveller to {named(other)}: how they met, what one owes the other, or"
            " what about the other gets on their nerves. One question; no scene yet." + job
        )
    if state.get("pitched"):
        return (
            "You have already set up the adventure: do not tell it again. Frame the first"
            " scene now (frame_scene) and put the spotlight on one of the Travellers." + job
        )
    state["pitched"] = True
    return (
        "Everyone has introduced their Traveller. Now open the adventure the way its book"
        " does, in a few sentences: read_book its opening section first if you have not."
        " Then frame the first scene (frame_scene) and put the spotlight on one of the"
        " Travellers." + job
    )


def ship_line(ship: dict[str, Any]) -> str:
    """The ship as the referee's sheet reads it: name, class, and the numbers play moves."""
    parts = [safe(ship.get("name"))]
    if ship.get("class_name") or ship.get("class"):
        parts.append(safe(ship.get("class_name") or ship.get("class")))
    for key, label in (("tons", "dTons"), ("jump", "jump"), ("thrust", "thrust G")):
        if key in ship:
            parts.append(f"{label} {ship[key]}")
    for now, of in (("fuel_now", "fuel"), ("hull_now", "hull")):
        if of in ship:
            parts.append(f"{of} {ship.get(now, ship[of])}/{ship[of]}")
    if "cargo" in ship:
        parts.append(f"cargo {ship['cargo']} t")
    parts.append(f"account Cr{int(ship.get('account') or 0):,}")
    if ship.get("where"):
        parts.append(f"at {safe(ship['where'])}")
    return ", ".join(parts)


def worlds_line(state: dict[str, Any]) -> str:
    return "; ".join(
        f"{safe(w.get('name'))} {safe(w.get('uwp'))}"
        + (f" {' '.join(safe(c) for c in w['codes'])}" if w.get("codes") else "")
        + (f" {safe(w['zone'])} zone" if w.get("zone") not in (None, "green") else "")
        for w in (state.get("worlds") or [])[-30:]
    )


def _adrift(ship: Mapping[str, Any]) -> bool:
    return ship.get("where") == JUMP_SPACE


def jump_line(state: dict[str, Any]) -> str:
    """The trip in hand, for the referee: a held plot, or the week in jump and how it ends."""
    trip = state.get("jump") or {}
    if not trip:
        return (
            "the ship began this game in jump space, its trip left in the last one: jump arrive"
            " with where when the story brings it out."
        )
    to = safe(trip.get("to"))
    if trip.get("stage") == "plotted":
        return (
            f"plotted to {to} ({trip.get('parsecs')} parsecs, plot Effect"
            f" {int(trip.get('plot_effect', 0)):+d}); engage when the engineer fires the drive."
        )
    due = int(trip.get("start", 0)) + int(trip.get("hours", 0)) * 3_600
    left = max(0, due - int((state.get("time") or {}).get("seconds", 0)))
    head = f"in jump space bound for {to}, breakout in {elapsed(left)}"
    effect = int(trip.get("effect", 0))
    if trip.get("kind") == "late":
        late = trip.get("late_days")
        head += f". The drive misjumped (Effect {effect:+d}): they come out {late} day(s) late"
    elif trip.get("kind") == "off":
        head += (
            f". The drive misjumped (Effect {effect:+d}): they come out"
            f" {trip.get('off_diameters')} diameters from the world"
        )
    elif trip.get("misjump"):
        head += (
            f". The drive misjumped badly (Effect {effect:+d}): look_up_rules misjump, and at"
            " arrive say where it puts them"
        )
    return head + "."
