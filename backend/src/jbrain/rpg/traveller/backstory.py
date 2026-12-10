"""A finished Traveller's written history: the lifepath the rules made and the player's own
notes on each term, drafted by a model the owner then edits or keeps (`TRAVELLER_PLAN.md` §4).

The draft is only offered; nothing is saved until the owner saves it, as the character's
`history` story field, which is what a referee reads at the table."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, Protocol

from jbrain.llm.promptfile import load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmMessage, UserMessage
from jbrain.rpg.engine import RuleError
from jbrain.rpg.intake import STORY_FIELDS
from jbrain.rpg.traveller.lifepath import CareerRecord, Lifepath, Step

_PROMPT = load_prompt(Path(__file__).parent / "backstory.prompt")
# The owner is waiting on the creation screen: the workshop slot, as the character intake.
_TASK = "agent.turn"
_ROLE = SlotRole.WORKSHOP
_MAX_TOKENS = 1200
# The story field's own cap: the history goes on every turn's sheet.
HISTORY_MAX: Final = STORY_FIELDS["history"]
_WORDS: Final = 220
# The roll's mechanics, which the history is told without.
_DROP: Final = frozenset(
    {
        "term",
        "what",
        "faces",
        "kept",
        "dms",
        "dice",
        "natural",
        "total",
        "boon",
        "bane",
        "target",
        "effect",
    }
)


class Conversant(Protocol):
    async def converse(
        self,
        task: str,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        max_tokens: int = ...,
        strength: str | None = None,
        slot_role: SlotRole | None = None,
    ) -> Any: ...


def _entry(e: dict[str, Any]) -> str:
    parts = [
        f"{k}: {v}"
        for k, v in e.items()
        if k not in _DROP and isinstance(v, str | int | bool) and v not in ("", None)
    ]
    return f"{e.get('what')}" + (f" ({'; '.join(parts)})" if parts else "")


def _career(path: Lifepath, c: CareerRecord) -> str:
    """A career as the book names it, with the rank's title where the table has one; a pack
    changed since keeps the record's own ids rather than failing the draft."""
    level = c.officer_rank if c.officer_rank is not None else c.rank
    try:
        career = path.rules.career(c.career)
        where = career.assignment(c.assignment).name
        titles = {
            r.rank: r.title for r in career.rank_table(c.assignment, officer=c.officer) if r.title
        }
        name = career.name
    except RuleError:
        name, where, titles = c.career, c.assignment, {}
    rank = titles.get(level) or f"{'officer ' if c.officer else ''}rank {level}"
    return f"Career: {name}, {where}, {c.terms} terms, {rank}."


def facts(path: Lifepath) -> str:
    """The lifepath in plain lines: who they are now, then each term's record."""
    lines = [f"Age {path.age}, {path.terms} terms."]
    if path.chars is not None:
        lines.append(f"Characteristics (UPP): {path.chars.upp()}.")
    for c in path.careers:
        lines.append(_career(path, c))
    named = [f"{k} {v}" for k, v in path.skills.base.items()]
    for k, specs in path.skills.specialities.items():
        named += [f"{k} ({s}) {v}" for s, v in specs.items()]
    if named:
        lines.append("Skills: " + ", ".join(sorted(named)) + ".")
    for a in path.associates:
        about = f": {a['about']}" if a.get("about") else ""
        lines.append(f"{a['kind'].capitalize()} (from {a.get('note', 'their past')}){about}")
    if path.items:
        lines.append("Possessions: " + ", ".join(path.items) + ".")
    for i in path.injuries:
        lines.append(f"Injury: lost {i.get('points')} {i.get('characteristic')}.")
    lines.append(f"Credits: {path.credits}. Pension: {path.pension} a year.")
    by_term: dict[int, list[str]] = {}
    for e in path.log:
        by_term.setdefault(int(e.get("term", 0)), []).append(_entry(e))
    for term, done in sorted(by_term.items()):
        after = path.step is Step.DONE and term > path.terms
        head = "After the last term" if after else f"Term {term}"
        lines.append(f"{head}: " + "; ".join(done))
    return "\n".join(lines)


def notes(path: Lifepath) -> str:
    told = [f"Term {k}: {v}" for k, v in sorted(path.notes.items(), key=lambda x: int(x[0]))]
    return "\n".join(told) or "(none)"


def _fit(text: str) -> str:
    """Within the field's cap, cut at the last sentence that fits rather than mid-word."""
    words = text.strip()
    if len(words) <= HISTORY_MAX:
        return words
    cut = words[:HISTORY_MAX]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > 0 else cut.rsplit(" ", 1)[0]


async def draft(llm: Conversant, path: Lifepath) -> str:
    if path.step is not Step.DONE:
        raise RuleError("Finish making the Traveller first.")
    system = _PROMPT.render(name=path.name, facts=facts(path), notes=notes(path), words=_WORDS)
    result = await llm.converse(
        _TASK,
        system=system,
        messages=[UserMessage(text="Write the history.")],
        max_tokens=_MAX_TOKENS,
        strength=_PROMPT.strength,
        slot_role=_ROLE,
    )
    text = _fit(str(getattr(result, "text", "") or ""))
    if not text:
        raise RuleError("The model wrote nothing; try again.")
    return text
