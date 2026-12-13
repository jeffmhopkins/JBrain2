"""Making and editing a roster character (plan §3a): the intake conversation, and the rules
every build is held to.

The owner describes who he wants to play in his own words; the table's game master
(`intake.prompt`) asks a question or two, then proposes a build as a JSON block at the end of
its reply. The model never decides what is legal: a proposal reaches the owner only after
`check_build` passes it, and one the engine refuses goes back to the model once with the
engine's reason. The intake is kept in `app.rpg_intakes` between messages, and one left alone
for a week is pruned.

A build, whether the GM proposed it in the intake or the owner typed it, becomes a character
only through `check_build`, which holds it to the creation rules: a playbook the setting has,
the engine's seven action dots, one of that playbook's special abilities to start, and a story
of short plain fields. `edit_character` lets the owner change a saved one: the story and the
name always, the build only while the character has not grown past it in play, since dots and
abilities earned in play move through advancement, not this.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm.errors import LlmError
from jbrain.llm.promptfile import load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import AssistantMessage, LlmMessage, UserMessage
from jbrain.rpg.engine import ACTIONS, RuleError, new_character
from jbrain.rpg.personas import GAME_MASTER
from jbrain.rpg.setting import Setting
from jbrain.rpg.store import _dump

log = structlog.get_logger()

NAME_MAX: Final = 80
# What a character is besides its numbers. Short on purpose: every field goes on the state
# sheet of every turn the character is in.
STORY_FIELDS: Final[dict[str, int]] = {
    "look": 400,
    "drive": 300,
    "flaw": 300,
    "voice": 300,
    "history": 1500,
    # Who a Traveller is, which the AI seat playing them reads (owner, 2026-12-12).
    "personality": 600,
}
BUILD_KEYS: Final = frozenset({"name", "playbook", "actions", "ability"})


def _pick(options: tuple[str, ...], value: Any, what: str) -> str:
    wanted = str(value or "").strip().lower()
    for option in options:
        if option.lower() == wanted:
            return option
    raise RuleError(f"{value!r} is not a {what} here. Pick one of: " + ", ".join(options) + ".")


def _name(value: Any) -> str:
    name = " ".join(str(value or "").split())
    if not name:
        raise RuleError("A character needs a name.")
    if len(name) > NAME_MAX:
        raise RuleError(f"A name can be {NAME_MAX} characters at most.")
    return name


def clean_story(raw: Any) -> dict[str, str]:
    """The story fields, trimmed and capped; anything else is dropped."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise RuleError("A story is a set of named fields: " + ", ".join(STORY_FIELDS) + ".")
    story: dict[str, str] = {}
    for key, cap in STORY_FIELDS.items():
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise RuleError(f"The {key} must be text.")
        text = value.strip()
        if len(text) > cap:
            raise RuleError(f"The {key} can be {cap} characters at most.")
        if text:
            story[key] = text
    return story


def check_build(setting: Setting, raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """A proposed build as a starting sheet and its story, or `RuleError` saying what to fix.

    `raw` holds `name`, `playbook`, `actions`, `ability` and the story fields at the top
    level, the shape the intake proposes and the owner edits."""
    playbook = _pick(setting.playbook_names, raw.get("playbook"), "playbook")
    actions = raw.get("actions")
    if not isinstance(actions, dict):
        raise RuleError("A build needs its action dots, as a mapping of action to dots.")
    character = new_character(_name(raw.get("name")), playbook, actions, setting.playbook_names)
    ability = _pick(setting.playbook(playbook).abilities, raw.get("ability"), "special ability")
    sheet = {**character.to_dict(), "abilities": [ability], "setting": setting.id}
    return sheet, clean_story(raw)


def build_of(sheet: dict[str, Any]) -> dict[str, Any]:
    """A saved sheet's build in the shape `check_build` takes."""
    abilities = sheet.get("abilities") or []
    return {
        "name": sheet.get("name"),
        "playbook": sheet.get("playbook"),
        "actions": dict(sheet.get("actions") or {}),
        "ability": abilities[0] if abilities else None,
    }


def _still_starting(setting: Setting, sheet: dict[str, Any]) -> bool:
    if len(sheet.get("abilities") or []) > 1:
        return False
    try:
        check_build(setting, build_of(sheet))
    except RuleError:
        return False
    return True


def edit_character(
    setting: Setting | None,
    sheet: dict[str, Any],
    story: dict[str, Any],
    *,
    build: dict[str, Any] | None,
    new_story: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The saved sheet and story with the owner's edits, or `RuleError`.

    Only the build keys change on the sheet; stress, harm, trauma and experience are the
    engine's, moved in play. A story edit replaces the fields it names and keeps the rest.
    `setting` is None when the character's pack is not on this box: then only the name and
    story, which never consult it, can change."""
    out_sheet = dict(sheet)
    if build:
        unknown = set(build) - BUILD_KEYS
        if unknown:
            raise RuleError("Only the name, playbook, actions and ability can be edited here.")
        if set(build) - {"name"}:
            if setting is None:
                raise RuleError(
                    "This character's setting isn't on this box, so its build is fixed."
                )
            if not _still_starting(setting, sheet):
                raise RuleError(
                    "This character has grown in play: its dots and abilities change through"
                    " advancement now. The name and story can still be edited."
                )
            checked, _ = check_build(setting, {**build_of(sheet), **build})
            for key in ("name", "playbook", "actions", "abilities"):
                out_sheet[key] = checked[key]
        else:
            out_sheet["name"] = _name(build["name"])
    out_story = dict(story)
    if new_story is not None:
        out_story.update(clean_story(new_story))
        for key, value in new_story.items():
            if key in STORY_FIELDS and isinstance(value, str) and not value.strip():
                out_story.pop(key, None)
    return out_sheet, out_story


# ---------- the intake conversation ----------

_PROMPT = load_prompt(Path(__file__).parent / "intake.prompt")
# The model the owner chats with; the workshop slot, so a character being made neither evicts
# Jerv's chat prefix nor waits behind scheduled tasks (as the guided intake does).
_TASK = "agent.turn"
_ROLE = SlotRole.WORKSHOP
_MAX_TOKENS = 4000
TEXT_MAX: Final = 4000
# Two questions, a proposal and a few rounds of changes fit well inside this.
TURNS_MAX: Final = 16
PRUNE_DAYS: Final = 7
_FENCED = re.compile(r"```[ \t]*[A-Za-z]*[ \t]*\n?(.*?)```", re.DOTALL)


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


class IntakeError(ValueError):
    """An intake that cannot take this message. The message is for the owner."""


@dataclass(frozen=True)
class Turn:
    reply: str
    # The latest build the engine passed, which may be from an earlier turn.
    proposal: dict[str, Any] | None
    messages: list[dict[str, str]]


def system_prompt(setting: Setting) -> str:
    playbooks = "\n".join(
        f"  - {p.name}: {p.blurb} Abilities: {', '.join(p.abilities)}." for p in setting.playbooks
    )
    return _PROMPT.render(
        gm_name=GAME_MASTER.label,
        gm_manner=GAME_MASTER.manner,
        setting_name=setting.name,
        premise=setting.premise,
        playbooks=playbooks,
        actions=", ".join(ACTIONS) + ".",
    )


def split_reply(reply: str) -> tuple[str, dict[str, Any] | None, bool]:
    """The reply's prose, the last JSON build in it if any, and whether a build block was there
    but did not parse (cut off at the token cap, a trailing comma), which earns the model the
    same one retry a refused build does. A model that drops the fence still gets its build read
    when the reply ends in a bare object."""
    blocks = [m for m in _FENCED.finditer(reply) if m.group(1).strip().startswith("{")]
    if blocks:
        last = blocks[-1]
        prose = (reply[: last.start()] + reply[last.end() :]).strip()
        try:
            parsed = json.loads(last.group(1))
        except json.JSONDecodeError:
            return prose, None, True
        return (prose, parsed, False) if isinstance(parsed, dict) else (prose, None, True)
    start = reply.rfind("\n{")
    start = start + 1 if start >= 0 else (0 if reply.lstrip().startswith("{") else -1)
    if start < 0 or not reply.rstrip().endswith("}"):
        return reply.strip(), None, False
    try:
        parsed = json.loads(reply[start:])
    except json.JSONDecodeError:
        return reply.strip(), None, False
    # Text from "{" to a final "}" that parses is always an object.
    return reply[:start].strip(), parsed, False


def as_build(sheet: dict[str, Any], story: dict[str, str]) -> dict[str, Any]:
    return {**build_of(sheet), **story}


def _history(messages: Sequence[dict[str, str]]) -> list[LlmMessage]:
    return [
        UserMessage(text=m["text"]) if m["role"] == "owner" else AssistantMessage(text=m["text"])
        for m in messages
    ]


async def _ask(llm: Conversant, system: str, messages: Sequence[LlmMessage]) -> str:
    with model_calls.about(
        activity=model_calls.GAMES,
        kind="Character creation",
        purpose="Helping you make a character",
    ):
        result = await llm.converse(
            _TASK,
            system=system,
            messages=messages,
            max_tokens=_MAX_TOKENS,
            strength=_PROMPT.strength,
            slot_role=_ROLE,
        )
    return str(getattr(result, "text", "") or "").strip()


async def take_turn(
    llm: Conversant,
    setting: Setting,
    messages: Sequence[dict[str, str]],
    proposal: dict[str, Any] | None,
    owner_text: str,
) -> Turn:
    """One owner message and the GM's answer. The stored conversation keeps the model's reply
    whole, its JSON included, so it sees the build it proposed; the owner sees the prose."""
    words = owner_text.strip()
    if not words:
        raise IntakeError("Say something about the character first.")
    if len(words) > TEXT_MAX:
        raise IntakeError(f"A message can be {TEXT_MAX} characters at most.")
    if sum(1 for m in messages if m["role"] == "owner") >= TURNS_MAX:
        raise IntakeError("This intake has run long. Accept the build or start a new one.")
    system = system_prompt(setting)
    history = [*_history(messages), UserMessage(text=words)]
    reply = await _ask(llm, system, history)
    prose, raw, broken = split_reply(reply)
    stored = reply
    refusal = "the build's JSON block did not parse." if broken else None
    if raw is not None:
        try:
            proposal = as_build(*check_build(setting, raw))
        except RuleError as exc:
            refusal = str(exc)
    if refusal is not None:
        # One try to fix it, told exactly what the engine refused.
        log.info("rpg.intake_refused", reason=refusal)
        try:
            retry = await _ask(
                llm,
                system,
                [
                    *history,
                    AssistantMessage(text=reply),
                    UserMessage(
                        text=f"(The rules engine refused that build: {refusal} Fix exactly "
                        "that and propose the whole build again.)"
                    ),
                ],
            )
            fixed_prose, fixed, _ = split_reply(retry)
            if fixed is None:
                raise RuleError("no build in the reply")
            proposal = as_build(*check_build(setting, fixed))
            stored, prose = retry, fixed_prose or prose
        except (RuleError, LlmError):
            # The owner must never accept a build other than the one just described to him,
            # and the model must know next turn that its build was not offered.
            proposal = None
            note = f"(That build broke the rules: {refusal} Ask me to fix it.)"
            prose, stored = f"{prose}\n\n{note}".strip(), f"{reply}\n\n{note}"
    raw_seen = raw is not None or broken
    if not prose and not raw_seen:
        prose = "Sorry, I lost my thread there. Could you say that again?"
    return Turn(
        reply=prose,
        proposal=proposal,
        messages=[
            *messages,
            {"role": "owner", "text": words},
            {"role": "jerv", "text": stored or prose},
        ],
    )


def accept(
    setting: Setting, proposal: dict[str, Any] | None, edits: dict[str, Any] | None
) -> tuple[dict[str, Any], dict[str, str]]:
    """The proposal with the owner's edits laid over it, as a sheet and story to save."""
    if proposal is None:
        raise IntakeError("The GM hasn't proposed a character yet.")
    unknown = set(edits or {}) - BUILD_KEYS - set(STORY_FIELDS)
    if unknown:
        raise RuleError(
            "Only the build and story fields can be edited: not " + ", ".join(sorted(unknown)) + "."
        )
    return check_build(setting, {**proposal, **(edits or {})})


# ---------- the store ----------


@dataclass(frozen=True)
class IntakeRow:
    id: int
    setting: str
    messages: list[dict[str, str]]
    proposal: dict[str, Any] | None


class SqlIntakes:
    """`app.rpg_intakes`, owner-only (B's R2 migration). Each call is one RLS-scoped session."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def add(
        self,
        ctx: SessionContext,
        *,
        setting: str,
        messages: list[dict[str, str]],
        proposal: dict[str, Any] | None,
    ) -> int:
        async with scoped_session(self._maker, ctx) as session:
            # A new intake is when old ones are swept: there is no other writer to do it.
            await session.execute(
                text(
                    "DELETE FROM app.rpg_intakes"
                    " WHERE updated_at < now() - make_interval(days => :days)"
                ),
                {"days": PRUNE_DAYS},
            )
            got = await session.execute(
                text(
                    "INSERT INTO app.rpg_intakes (setting, messages, proposal)"
                    " VALUES (:setting, CAST(:messages AS jsonb), CAST(:proposal AS jsonb))"
                    " RETURNING id"
                ),
                {
                    "setting": setting,
                    "messages": _dump(messages),
                    "proposal": None if proposal is None else _dump(proposal),
                },
            )
            return int(got.scalar_one())

    async def get(self, ctx: SessionContext, number: int) -> IntakeRow | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT id, setting, messages, proposal FROM app.rpg_intakes"
                    " WHERE id = :id AND updated_at >= now() - make_interval(days => :days)"
                ),
                {"id": number, "days": PRUNE_DAYS},
            )
            row = got.mappings().first()
            if row is None:
                return None
            return IntakeRow(row["id"], row["setting"], list(row["messages"]), row["proposal"])

    async def save(
        self,
        ctx: SessionContext,
        number: int,
        *,
        messages: list[dict[str, str]],
        proposal: dict[str, Any] | None,
    ) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_intakes SET messages = CAST(:messages AS jsonb),"
                    " proposal = CAST(:proposal AS jsonb), updated_at = now() WHERE id = :id"
                ),
                {
                    "id": number,
                    "messages": _dump(messages),
                    "proposal": None if proposal is None else _dump(proposal),
                },
            )
            return bool(getattr(got, "rowcount", 0))

    async def claim(self, ctx: SessionContext, number: int) -> IntakeRow | None:
        """Take an intake out of the store to accept it: of two accepts at once, only one gets
        the row, so a double tap never saves the character twice."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "DELETE FROM app.rpg_intakes"
                    " WHERE id = :id AND updated_at >= now() - make_interval(days => :days)"
                    " RETURNING id, setting, messages, proposal"
                ),
                {"id": number, "days": PRUNE_DAYS},
            )
            row = got.mappings().first()
            if row is None:
                return None
            return IntakeRow(row["id"], row["setting"], list(row["messages"]), row["proposal"])

    async def delete(self, ctx: SessionContext, number: int) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("DELETE FROM app.rpg_intakes WHERE id = :id"), {"id": number}
            )
            return bool(getattr(got, "rowcount", 0))
