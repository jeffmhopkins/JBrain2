"""Where play stands in the adventure's book (`TRAVELLER_TABLE_MEMORY_PLAN.md` §3).

The prompt asked the referee to play the book "in its order", and the order lived only in the
model's memory: the Death Station game framed the same room twice. This keeps the record a
referee keeps beside the book: which sections have been read and which are done, the next in the
chapter's order, and the clues the crew holds. One GM-only campaign note of kind `adventure` per
chapter (the hook or plot a game is pinned to), so a later game in the same chapter starts where
the last one stopped. It reaches only the referee's sheet: section names are the adventure's,
never shown to the table, a seat, a guest or *Ask*.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from jbrain.rpg.sheet import fenced, safe

CLUES_MAX: Final = 40
CLUE_MAX: Final = 200
SECTIONS_KEPT: Final = 200


def blank(chapter: str) -> dict[str, Any]:
    return {"chapter": chapter, "read": [], "done": [], "clues": []}


def clean(body: Mapping[str, Any] | None, chapter: str) -> dict[str, Any]:
    """The record as stored, or a blank one: a hand-edited or older row never breaks a turn."""
    out = blank(chapter)
    if not isinstance(body, Mapping):
        return out
    for key in ("read", "done"):
        raw = body.get(key)
        if isinstance(raw, list):
            out[key] = [str(x) for x in raw if isinstance(x, str) and x][:SECTIONS_KEPT]
    raw = body.get("clues")
    if isinstance(raw, list):
        out["clues"] = [dict(c) for c in raw if isinstance(c, Mapping) and c.get("text")][
            :CLUES_MAX
        ]
    return out


def _has(names: Sequence[str], name: str, key: Callable[[str], str]) -> bool:
    return any(key(n) == key(name) for n in names)


def mark_read(record: dict[str, Any], section: str, key: Callable[[str], str]) -> bool:
    """A section read for the scene at hand. True when the record changed."""
    if _has(record["read"], section, key) or len(record["read"]) >= SECTIONS_KEPT:
        return False
    record["read"].append(section)
    return True


def mark_done(record: dict[str, Any], section: str, key: Callable[[str], str]) -> bool:
    if _has(record["done"], section, key):
        return False
    record["done"].append(section)
    mark_read(record, section, key)
    return True


def add_clue(record: dict[str, Any], text: str, by: str, *, guest: bool) -> None:
    clue: dict[str, Any] = {"text": text, "by": by}
    if guest:
        # Per clue, not per record: one guest-steered clue reads fenced without marking the rest.
        clue["from_guest_table"] = True
    record["clues"].append(clue)


def adventure_text(
    record: Mapping[str, Any] | None, sections: Sequence[str], key: Callable[[str], str]
) -> str:
    """The referee's *In the book* block; empty before anything is recorded or listed."""
    if record is None:
        record = blank("")
    read, done = list(record.get("read") or []), list(record.get("done") or [])
    if not read and not done and not record.get("clues") and not sections:
        return ""
    in_play = [s for s in read if not _has(done, s, key)]
    lines = ["In the book (yours alone; the table never sees section names):"]
    lines.append(f"Done: {'; '.join(safe(s) for s in done) or 'nothing yet'}.")
    if in_play:
        lines.append(f"Read and still in play: {'; '.join(safe(s) for s in in_play)}.")
    if sections:
        upcoming = [s for s in sections if not _has(read, s, key)]
        lines.append(
            f"Next in the chapter's order: {safe(upcoming[0])}."
            if upcoming
            else "Every section of this chapter has been read."
        )
    clues = record.get("clues") or []
    if clues:
        lines.append("Clues the crew holds:")
        for c in clues:
            by = f" (found by {safe(c.get('by'))})" if c.get("by") else ""
            text = (
                fenced(c.get("text"), guest=True)
                if c.get("from_guest_table")
                else safe(c.get("text"))
            )
            lines.append(f"- {text}{by}")
    return "\n".join(lines)
