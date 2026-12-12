"""A rule-based check of the referee's narration against the state
(`TRAVELLER_TABLE_MEMORY_PLAN.md` §6): no model call. "Narration never changes the numbers"
was the prompt's alone; this flags a credit amount, damage figure or span of time that no tool
call this turn and no roll just before it backs, and a dead roster NPC who speaks."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

# The tools whose call stands behind each kind of figure.
_MONEY_TOOLS: Final = frozenset({"credits", "ship", "cargo", "trade", "upkeep"})
_DAMAGE_TOOLS: Final = frozenset(
    {"attack", "apply_damage", "ship_attack", "salvo_impact", "ship_action", "space_round"}
)
_TIME_TOOLS: Final = frozenset({"pass_time", "travel", "jump", "study", "heal", "npc_update"})

# A number is digits with single commas between groups, so a run of "1,1,1,..." costs one
# linear pass, never a backtrack per boundary.
_NUM: Final = r"\d{1,3}(?:,\d{3}){1,4}|\d{1,15}"
_MONEY: Final = re.compile(
    rf"\b(MCr|KCr|Cr)\s?({_NUM})(?:\.(\d{{1,3}}))?|(?<![\w.,])({_NUM})\s?(credits|MCr|KCr)\b", re.I
)
_SCALE: Final = {"mcr": 1_000_000, "kcr": 1_000, "cr": 1, "credits": 1}
_DAMAGE: Final = re.compile(
    r"\b(\d{1,4})\s+(?:points?\s+of\s+)?(?:damage|dmg)\b"
    r"|\b(?:takes?|taking|took|suffers?|suffered|loses?|lost)\s+(\d{1,4})\s+(?:points?|hits?)\b",
    re.I,
)
_COUNT: Final = r"\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|a few|several"
_TIME: Final = re.compile(
    rf"\b(?:{_COUNT})\s+(?:hours?|days?|weeks?|months?|years?)\s+"
    r"(?:later|pass(?:es|ed)?|go(?:es)? by|went by|have passed)\b",
    re.I,
)
# Only what the narrator says happened: a line inside quotation marks is someone's words.
_QUOTED: Final = re.compile(r'"[^"\n]{0,600}"|“[^”\n]{0,600}”')
# A referee's turn is a few paragraphs; past this a model is looping, and the cap keeps the
# check's cost flat whatever it wrote.
CHECK_CHARS: Final = 6000
DEAD: Final = "speaks, but the roster has them dead"
_SPEECH: Final = (
    r"(?:says?|said|asks?|asked|repl(?:y|ies|ied)|shouts?|shouted|whispers?|whispered"
    r"|mutters?|muttered|tells?|told|answers?|answered|laughs?|laughed|calls? out)"
)


def flags(
    narration: str,
    *,
    called: Iterable[str],
    backing: str,
    dead: Sequence[str],
    sums: str = "",
) -> list[str]:
    """What in `narration` the state does not stand behind, one line each for the referee.
    `backing` is the text of this turn's tool results and the rolls since the referee last
    spoke: a figure that appears there was the engine's, not the narration's. `sums` (the
    referee's sheet) backs a credit figure only, by the sums it writes as money: its other
    numbers (characteristics, skill levels, turn counts) would back almost any damage."""
    tools = set(called)
    held = _numbers(backing)
    money = held | {a for m in _MONEY.finditer(sums[:200_000]) for a in _amounts(m)}
    prose = _QUOTED.sub(" ", narration[:CHECK_CHARS])
    out: list[str] = []
    if not tools & _MONEY_TOOLS:
        out += [
            f"the narration names {m.group(0).strip()} but no credits, ship, cargo, trade or"
            " upkeep call moved it"
            for m in _MONEY.finditer(prose)
            if not _amounts(m) & money
        ]
    if not tools & _DAMAGE_TOOLS:
        out += [
            f'"{m.group(0).strip()}" but no attack or apply_damage call dealt it'
            for m in _DAMAGE.finditer(prose)
            if _digits(m.group(1) or m.group(2)) not in held
        ]
    if not tools & _TIME_TOOLS:
        out += [
            f'"{m.group(0).strip()}" but no pass_time, travel or jump call passed the time'
            for m in _TIME.finditer(prose)
        ]
    for name in dead:
        # The name as the speaker: "Vex says" or "Vex, quietly, asks".
        who = rf"(?<!\w){re.escape(name)}(?!\w)"
        # Whitespace sits inside the optional aside, so a name and a run of blanks never
        # backtrack against each other.
        if re.search(rf"{who}(?:\s*,[^,.!?\n]{{0,30}},)?\s*{_SPEECH}\b", prose, re.I):
            out.append(f"{name} {DEAD}")
    # One line per figure, in order: the same phrase twice is one miss.
    return list(dict.fromkeys(out))


def note(found: Sequence[str]) -> str:
    """The one correction the referee gets in the turn: make the call, or go on if it was talk."""
    listed = "\n".join(f"- {f}" for f in found)
    return (
        "A check of your last words against the state found:\n"
        f"{listed}\n"
        "Most often this is only talk: a price quoted, a balance recalled, a figure from earlier."
        " Then go on as you were, with no tool call. Only if your words said the state changed"
        " just now (money paid, damage dealt, time passed) and no tool did it, make that one"
        " call now. If a dead person spoke, put it right in a sentence. Do not repeat your"
        " narration."
    )


def _numbers(text: str) -> set[str]:
    # Digits glued to a letter (a seat "s2", an id "c3") are names, not figures.
    # A sum the sheet writes "Cr12,000" is a figure too.
    text = re.sub(r"(?<!\w)(MCr|KCr|Cr)(?=\d)", r"\1 ", text[:200_000], flags=re.I)
    return {_digits(n) for n in re.findall(rf"(?<![\w.])(?:{_NUM})", text)}


def _amounts(m: re.Match[str]) -> set[str]:
    """A money figure as written and in credits, so "MCr2" is backed by 2000000 or by 2."""
    unit = (m.group(1) or m.group(5) or "cr").lower()
    raw = m.group(2) or m.group(4) or "0"
    scale = _SCALE[unit]
    frac = m.group(3) or ""
    credits = int(raw.replace(",", "")) * scale
    if frac:
        credits += int(frac) * scale // 10 ** len(frac)
    return {_digits(raw), str(credits)}


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", str(value or "")).lstrip("0") or "0"
