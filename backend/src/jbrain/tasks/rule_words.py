"""The owner's own words for when a task runs, turned into trigger pieces (owner, 2026-12-27:
picked "say it, then blocks" for the task editor).

The model reads the words and answers with names as he said them ("home", "keys"); the box
matches those names to his saved places and Tiles itself. So the list of his places and Tiles
never goes into the prompt, and an off-box model only ever sees what he typed. Nothing is
saved here: the editor shows the pieces for him to check and fix, and saving is the ordinary
task save, with its own checks.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from jbrain import model_calls
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.tasks import conditions

log = structlog.get_logger()

TASK = "tasks.rule"
_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "task_rule.prompt")
# The pieces are a few short fields; the rest is a small model's thinking.
_MAX_TOKENS = 2048
WORDS_CAP = 500


@dataclass(frozen=True)
class Named:
    id: str
    name: str


@dataclass
class RuleDraft:
    """What the words came to: the starting event, the "only if" rule, and what to check."""

    transition: str = "enter"
    place_entity_id: str | None = None
    place_tile_uuid: str | None = None
    conditions: dict[str, Any] | None = None
    assumed: list[str] = field(default_factory=list)
    # Names it heard that match nothing saved, for the editor to say so.
    unknown: list[str] = field(default_factory=list)
    # The words named the owner as who moves, so a Tile picked before is cleared; when they
    # named a Tile it couldn't match, the editor keeps what was picked.
    who_is_me: bool = True


def match(said: str, choices: Sequence[Named]) -> Named | None:
    """The saved place or Tile he meant: the same name first, then one that contains the
    other ("home" for "Home (Main St)", "my keys" for "Keys"). Two equally good is none."""
    want = " ".join(said.casefold().replace("my ", " ").replace("the ", " ").split())
    if not want:
        return None
    exact = [c for c in choices if c.name.casefold().strip() == want]
    if len(exact) == 1:
        return exact[0]
    near = [c for c in choices if want in c.name.casefold() or c.name.casefold() in want]
    return near[0] if len(near) == 1 else None


def _list(raw: dict[str, Any], key: str) -> list[Any]:
    """A list the model was asked for, or none: a reply off its schema never raises."""
    value = raw.get(key)
    return value if isinstance(value, list) else []


def _leaves(raw: dict[str, Any], tiles: Sequence[Named], draft: RuleDraft) -> list[dict]:
    out: list[dict[str, Any]] = []
    days = sorted({d for d in _list(raw, "days") if isinstance(d, int) and 0 <= d <= 6})
    if days and len(days) < 7:
        out.append({"kind": conditions.DAYS, "days": days})
    start, end = str(raw.get("from") or ""), str(raw.get("until") or "")
    if start and end:
        out.append({"kind": conditions.BETWEEN, "from": start, "until": end})
    for t in _list(raw, "tiles"):
        if not isinstance(t, dict):
            continue
        hit = match(str(t.get("name") or ""), tiles)
        if hit is None:
            draft.unknown.append(str(t.get("name") or ""))
            continue
        out.append({"kind": conditions.TILE, "tile": hit.id, "is": t.get("is")})
    # A piece the model got wrong (a "25:00", a third Tile state) is dropped and said, rather
    # than the whole rule refused: the owner fixes the rest in the editor.
    kept: list[dict[str, Any]] = []
    for leaf in out:
        try:
            conditions.check(leaf)
        except ValueError:
            draft.assumed.append(f"left out a part I couldn't read ({leaf['kind']})")
            continue
        kept.append(leaf)
    return kept


def draft_from(raw: dict[str, Any], places: Sequence[Named], tiles: Sequence[Named]) -> RuleDraft:
    """The model's answer, matched to what the owner has saved. Pure, for the tests."""
    draft = RuleDraft(
        transition="exit" if raw.get("transition") == "exit" else "enter",
        assumed=[str(a).strip()[:120] for a in _list(raw, "assumed") if str(a).strip()][:6],
    )
    place = str(raw.get("place") or "")
    hit = match(place, places)
    if hit is not None:
        draft.place_entity_id = hit.id
    elif place:
        draft.unknown.append(place)
    who = str(raw.get("who") or "me")
    if who.casefold() not in ("me", "i", "myself", ""):
        draft.who_is_me = False
        tile = match(who, tiles)
        if tile is None:
            draft.unknown.append(who)
        else:
            draft.place_tile_uuid = tile.id
    leaves = _leaves(raw, tiles, draft)
    draft.conditions = {"all": leaves} if leaves else None
    return draft


async def rule_from_words(
    router: LlmRouter, words: str, *, places: Sequence[Named], tiles: Sequence[Named]
) -> RuleDraft:
    text = " ".join(words.split())[:WORDS_CAP]
    if not text:
        return RuleDraft()
    with model_calls.about(
        activity=model_calls.JOBS, kind="Task", ref="task:rule", purpose="Reading a task's rule"
    ):
        result = await router.complete(
            TASK,
            system=_PROMPT.render(),
            user_text=text,
            json_schema=_PROMPT.output_schema,
            max_tokens=_MAX_TOKENS,
        )
    try:
        raw = json.loads(result.text or "{}")
    except ValueError:
        log.info("tasks.rule_unreadable")
        raw = {}
    return draft_from(raw if isinstance(raw, dict) else {}, places, tiles)
