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
_DAMAGE_TOOLS: Final = frozenset({"attack", "apply_damage", "ship_attack", "space_round"})
_TIME_TOOLS: Final = frozenset({"pass_time", "travel", "jump", "study", "heal", "npc_update"})

_MONEY: Final = re.compile(
    r"\b(?:MCr|KCr|Cr)\s?(\d[\d,]*(?:\.\d+)?)|\b(\d[\d,]*)\s?(?:credits|MCr|KCr)\b", re.I
)
_DAMAGE: Final = re.compile(
    r"\b(\d+)\s+(?:points?\s+of\s+)?(?:damage|dmg)\b"
    r"|\b(?:takes?|taking|took|suffers?|suffered|loses?|lost)\s+(\d+)\s+(?:points?|hits?)\b",
    re.I,
)
_COUNT: Final = r"\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|a few|several"
_TIME: Final = re.compile(
    rf"\b(?:{_COUNT})\s+(?:hours?|days?|weeks?|months?|years?)\s+"
    r"(?:later|pass(?:es|ed)?|go(?:es)? by|went by|of travel|in jump)\b",
    re.I,
)
_SPEECH: Final = (
    r"(?:says?|said|asks?|asked|repl(?:y|ies|ied)|shouts?|shouted|whispers?|whispered"
    r"|mutters?|muttered|tells?|told|answers?|answered|laughs?|laughed|calls? out)"
)


def flags(narration: str, *, called: Iterable[str], backing: str, dead: Sequence[str]) -> list[str]:
    """What in `narration` the state does not stand behind, one line each for the referee.
    `backing` is the text of this turn's tool results and the rolls since the referee last
    spoke: a figure that appears there was the engine's, not the narration's."""
    tools = set(called)
    held = _numbers(backing)
    out: list[str] = []
    if not tools & _MONEY_TOOLS:
        out += [
            f"the narration names {m.group(0).strip()} but no credits, ship, cargo, trade or"
            " upkeep call moved it"
            for m in _MONEY.finditer(narration)
            if _digits(m.group(1) or m.group(2)) not in held
        ]
    if not tools & _DAMAGE_TOOLS:
        out += [
            f'"{m.group(0).strip()}" but no attack or apply_damage call dealt it'
            for m in _DAMAGE.finditer(narration)
            if _digits(m.group(1) or m.group(2)) not in held
        ]
    if not tools & _TIME_TOOLS:
        out += [
            f'"{m.group(0).strip()}" but no pass_time, travel or jump call passed the time'
            for m in _TIME.finditer(narration)
        ]
    for name in dead:
        if re.search(rf"\b{re.escape(name)}\b[^.!?\n]{{0,40}}\b{_SPEECH}\b", narration, re.I):
            out.append(f"{name} speaks, but the roster has them dead")
    # One line per figure, in order: the same phrase twice is one miss.
    return list(dict.fromkeys(out))


def note(found: Sequence[str]) -> str:
    """The one correction the referee gets in the turn: make the call, or go on if it was talk."""
    listed = "\n".join(f"- {f}" for f in found)
    return (
        "A check of your last words against the state found:\n"
        f"{listed}\n"
        "Narration never changes the numbers. If something there did change, make the tool call"
        " that does it now; if it was only talk, a figure from earlier or a mistake, put it"
        " right in a sentence or go on. Do not repeat your narration."
    )


def _numbers(text: str) -> set[str]:
    return {_digits(n) for n in re.findall(r"\d[\d,]*", text)}


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", str(value or "").split(".")[0]).lstrip("0") or "0"
