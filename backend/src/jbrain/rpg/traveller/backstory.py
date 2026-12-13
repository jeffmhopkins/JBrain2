"""A Traveller's words, drafted by a model the owner then edits or keeps (`TRAVELLER_PLAN.md`
§4): the finished history, one term's note, the current appearance and the personality. Each
draft reads the whole life so far (the lifepath the rules made, every term note and any saved
history), so it agrees with what is already written.

A draft is only offered; nothing is saved until the owner saves it: the history, the look and
the personality as the character's story fields, which the table reads (the personality by the
AI seat playing them), a note on the lifepath."""

from __future__ import annotations

import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, Protocol

from jbrain import model_calls
from jbrain.llm.promptfile import PromptFile, load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmMessage, UserMessage
from jbrain.rpg.engine import RuleError
from jbrain.rpg.intake import STORY_FIELDS
from jbrain.rpg.traveller import looks
from jbrain.rpg.traveller.lifepath import ABOUT_MAX, NOTE_MAX, CareerRecord, Lifepath, Step

_PROMPT = load_prompt(Path(__file__).parent / "backstory.prompt")
_TERM_PROMPT = load_prompt(Path(__file__).parent / "backstory_term.prompt")
_LOOK_PROMPT = load_prompt(Path(__file__).parent / "backstory_look.prompt")
_WHO_PROMPT = load_prompt(Path(__file__).parent / "backstory_associate.prompt")
_MIND_PROMPT = load_prompt(Path(__file__).parent / "backstory_personality.prompt")
# Why each draft ran, as Box vitals lists it.
_PURPOSE: Final = {
    _PROMPT.name: "Drafting a Traveller's backstory",
    _TERM_PROMPT.name: "Drafting a career term",
    _LOOK_PROMPT.name: "Drafting how a Traveller looks",
    _WHO_PROMPT.name: "Drafting a contact or rival",
    _MIND_PROMPT.name: "Drafting a Traveller's personality",
}
# The owner is waiting on the creation screen: the workshop slot, as the character intake.
_TASK = "agent.turn"
_ROLE = SlotRole.WORKSHOP
# The budget covers a reasoning model's thinking as well as the answer: a long life gives it
# more to weigh, and at 1,200 its thinking used the budget up and left no answer at all.
_MAX_TOKENS = 4000
# An answer still empty (thinking that ran long, a blank reply) is asked for once more.
_TRIES = 2
# A short piece of prose needs no deliberation: with thinking off the whole budget is the
# answer, and the owner waits less. Dropped by the router for a model that cannot think.
_EFFORT = "none"
# The story field's own cap: the history goes on every turn's sheet.
HISTORY_MAX: Final = STORY_FIELDS["history"]
LOOK_MAX: Final = STORY_FIELDS["look"]
PERSONALITY_MAX: Final = STORY_FIELDS["personality"]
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
        effort_override: str | None = None,
    ) -> Any: ...


def _value(v: Any) -> str | None:
    if isinstance(v, str | int | bool) and v not in ("", None):
        return str(v)
    # An adjustment's args say what changed ("count=1"): without them the model guesses.
    if isinstance(v, dict) and v:
        flat = [f"{k}={x}" for k, x in v.items() if isinstance(x, str | int | bool)]
        return ", ".join(flat) or None
    return None


def _entry(e: dict[str, Any]) -> str:
    parts = [
        f"{k}: {shown}" for k, v in e.items() if k not in _DROP and (shown := _value(v)) is not None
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


def _fit(text: str, cap: int) -> str:
    """Within the field's cap, cut at the last sentence that fits rather than mid-word."""
    words = text.strip()
    if len(words) <= cap:
        return words
    cut = words[:cap]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > 0 else cut.rsplit(" ", 1)[0]


async def _ask(llm: Conversant, prompt: PromptFile, system: str, ask: str, cap: int) -> str:
    for _ in range(_TRIES):
        with model_calls.about(
            activity=model_calls.GAMES,
            kind="Character creation",
            purpose=_PURPOSE.get(prompt.name, "Drafting a Traveller"),
        ):
            result = await llm.converse(
                _TASK,
                system=system,
                messages=[UserMessage(text=ask)],
                max_tokens=_MAX_TOKENS,
                strength=prompt.strength,
                slot_role=_ROLE,
                effort_override=_EFFORT,
            )
        text = _fit(str(getattr(result, "text", "") or ""), cap)
        if text:
            return text
    raise RuleError("The model wrote nothing; try again.")


def _asking(ask: str, idea: str | None, cap: int) -> str:
    """The plain ask, or the owner's own words to rewrite: a whole new text built on them,
    fuller and more vivid, never their words with more appended."""
    words = (idea or "").strip()
    if not words:
        return ask
    return (
        f"{ask} Build it on my own idea below. Rewrite it in full as your answer: keep every "
        "fact, name and idea of mine, give it more description and detail, and make it agree "
        f"with the record. Do not just add to the end of my words. Stay within {cap} "
        "characters.\n\nMy idea:\n" + words
    )


def _written(history: str | None) -> str:
    return (history or "").strip() or "(none yet)"


async def draft(llm: Conversant, path: Lifepath, idea: str | None = None) -> str:
    if path.step is not Step.DONE:
        raise RuleError("Finish making the Traveller first.")
    system = _PROMPT.render(name=path.name, facts=facts(path), notes=notes(path), words=_WORDS)
    ask = _asking("Write the history.", idea, HISTORY_MAX)
    return await _ask(llm, _PROMPT, system, ask, HISTORY_MAX)


def _term_status(path: Lifepath, term: int) -> str:
    """Where the term stands. A note is offered on the stay-or-leave screen, before the choice:
    unless the model is told it is open, it ends the term by having them leave."""
    if path.step not in (Step.DONE, Step.DEAD) and term == path.terms + 1:
        if path.between:
            return (
                f"Term {term} hasn't begun: nothing in the record belongs to it yet. Don't say "
                "what happens in it."
            )
        return (
            f"Term {term} is still under way: the record holds all that has happened in it so "
            "far. Don't say how it ends."
        )
    if path.step is Step.TERM_END and term == path.terms:
        if path.term.get("must_stay"):
            return f"Term {term} has just ended; the rules keep them in the career another term."
        return (
            f"Term {term} has just ended, and whether they stay in the career or leave it is "
            "not yet decided: don't say they left, stayed, mustered out or what came next."
        )
    # Staying logs nothing, so without this the model reads silence as a departure.
    if path.step is Step.TERM and term == path.terms and _stayed(path, term):
        return f"Term {term} is over, and they stayed on in the career for another term."
    return f"Term {term} is over; the record says what came after it."


def _stayed(path: Lifepath, term: int) -> bool:
    mine = [str(e.get("what", "")) for e in path.log if e.get("term") == term]
    return "survival" in mine and not any(w.startswith("left ") for w in mine)


async def draft_term(
    llm: Conversant, path: Lifepath, term: int, history: str | None, idea: str | None = None
) -> str:
    """One term's note, told from that term's record and consistent with everything before
    it: the life so far, the other terms' notes and any history already saved."""
    last = path.terms if path.step in (Step.DONE, Step.DEAD) else path.terms + 1
    if not 1 <= term <= last:
        raise RuleError("Write about a term this Traveller has lived.")
    system = _TERM_PROMPT.render(
        name=path.name,
        term=term,
        status=_term_status(path, term),
        facts=facts(path),
        notes=notes(path),
        history=_written(history),
        cap=NOTE_MAX,
    )
    ask = _asking(f"Write the note on term {term}.", idea, NOTE_MAX)
    return await _ask(llm, _TERM_PROMPT, system, ask, NOTE_MAX)


async def draft_look(
    llm: Conversant,
    path: Lifepath,
    history: str | None,
    idea: str | None = None,
    rng: random.Random | None = None,
) -> str:
    if path.chars is None:
        raise RuleError("Roll characteristics first: they shape how a Traveller looks.")
    system = _LOOK_PROMPT.render(
        name=path.name,
        facts=facts(path),
        notes=notes(path),
        history=_written(history),
        points=looks.starting_points(rng),
        cap=LOOK_MAX,
    )
    ask = _asking("Describe how they look now.", idea, LOOK_MAX)
    return await _ask(llm, _LOOK_PROMPT, system, ask, LOOK_MAX)


async def draft_personality(
    llm: Conversant,
    path: Lifepath,
    history: str | None,
    look: str | None,
    idea: str | None = None,
) -> str:
    if path.chars is None:
        raise RuleError("Roll characteristics first: they shape who a Traveller is.")
    system = _MIND_PROMPT.render(
        name=path.name,
        facts=facts(path),
        notes=notes(path),
        history=_written(history),
        look=_written(look),
        cap=PERSONALITY_MAX,
    )
    ask = _asking("Describe their personality.", idea, PERSONALITY_MAX)
    return await _ask(llm, _MIND_PROMPT, system, ask, PERSONALITY_MAX)


# What each kind of associate is to the Traveller, so the person drafted plays that part.
_MEANING: Final = {
    "contact": "someone the Traveller can call on for information or a small favor",
    "ally": "a friend who will help the Traveller at real cost to themselves",
    "rival": "someone who competes with the Traveller and wants to beat them, not ruin them",
    "enemy": "someone who wants to harm the Traveller",
}


def _event(path: Lifepath, note: str) -> str:
    """The words of the event an associate came from: the event still open if it is theirs,
    else the logged one with their source ("Scout event 8"). A life logged before entries
    kept their source matches on the kind and roll alone, which the career can't narrow."""
    for p in path.pending:
        if p.get("kind") == "event" and p.get("source") == note:
            return str(p.get("text") or "")
    for e in reversed(path.log):
        if e.get("text") and e.get("source") == note:
            return str(e["text"])
    for e in reversed(path.log):
        legacy = e.get("text") and "source" not in e and e.get("roll") is not None
        if legacy and note.endswith(f" {e.get('what')} {e['roll']}"):
            return str(e["text"])
    return "(not recorded)"


async def draft_associate(
    llm: Conversant, path: Lifepath, index: int, history: str | None, idea: str | None = None
) -> str:
    """Who one associate is, told from the event that brought them in and the life so far."""
    if not 0 <= index < len(path.associates):
        raise RuleError("Name an associate this Traveller has.")
    who = path.associates[index]
    kind = str(who.get("kind", "contact"))
    note = str(who.get("note") or "their past")
    system = _WHO_PROMPT.render(
        name=path.name,
        kind=kind.capitalize(),
        meaning=_MEANING.get(kind, "someone from the Traveller's past"),
        origin=note,
        event=_event(path, note),
        facts=facts(path),
        notes=notes(path),
        history=_written(history),
        cap=ABOUT_MAX,
    )
    ask = _asking(f"Write who this {kind.capitalize()} is.", idea, ABOUT_MAX)
    return await _ask(llm, _WHO_PROMPT, system, ask, ABOUT_MAX)
