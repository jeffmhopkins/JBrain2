"""Standing facts: what is true right now, kept where the referee reads it every turn
(`TRAVELLER_TABLE_MEMORY_PLAN.md` §2).

A real referee keeps a sealed door sealed and a quoted price quoted; ours kept them only in a
long transcript and drifted. A fact is a campaign note of kind `fact`: a short key, a one-line
value, `table` or `gm` visibility. Setting a key replaces its value; an empty value retires it.
A fact belongs to its game unless the referee marks it `keep`, which carries it to the
campaign's later games.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Final

from jbrain.rpg.sheet import fenced, note_text, safe
from jbrain.rpg.store import NoteRow

FACTS_MAX: Final = 40
KEY_MAX: Final = 60
VALUE_MAX: Final = 200
FACTS_SHOWN: Final = 30


def fact_key(raw: Any) -> str:
    """Keys match whatever their case and spacing, so "Lab door" and "lab  door" are one fact."""
    return " ".join(str(raw or "").split()).casefold()[:KEY_MAX]


def fact_value(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:VALUE_MAX]


def standing(notes: Iterable[NoteRow], game: int) -> list[NoteRow]:
    """The facts true in `game`: its own and the campaign's kept ones, retired ones dropped,
    newest change first. Two rows under one key keep the newer, so a kept fact a later game
    set again reads once."""
    found: dict[str, NoteRow] = {}
    for n in notes:
        if n.kind != "fact" or not str(n.body.get("value") or ""):
            continue
        if n.game_id != game and not n.body.get("keep"):
            continue
        key = fact_key(n.body.get("key"))
        if key and (key not in found or _seq(n) > _seq(found[key])):
            found[key] = n
    return sorted(found.values(), key=_seq, reverse=True)


def all_rows(notes: Iterable[NoteRow], game: int) -> dict[str, NoteRow]:
    """Every row a set may update in `game`, retired ones included, by key."""
    found: dict[str, NoteRow] = {}
    for n in notes:
        if n.kind != "fact" or (n.game_id != game and not n.body.get("keep")):
            continue
        key = fact_key(n.body.get("key"))
        if key and (key not in found or _seq(n) > _seq(found[key])):
            found[key] = n
    return found


def next_seq(notes: Iterable[NoteRow]) -> int:
    return max((_seq(n)[0] for n in notes if n.kind == "fact"), default=0) + 1


def _seq(n: NoteRow) -> tuple[int, int]:
    raw = n.body.get("n")
    return (raw if isinstance(raw, int) and not isinstance(raw, bool) else 0, n.id)


def fact_lines(rows: Sequence[NoteRow], *, gm: bool) -> str:
    """One line a fact. The table's copy has no GM-only fact; a fact written at a guest's
    table reads fenced, key and value, as every note from one does."""
    lines = []
    for n in rows:
        if n.visibility == "gm" and not gm:
            continue
        tags = []
        if gm and n.visibility == "gm":
            tags.append("GM only")
        if gm and n.body.get("keep"):
            tags.append("kept")
        tail = f" ({', '.join(tags)})" if tags else ""
        # The key is as steerable as the value: fenced too when a guest's table wrote it.
        raw = n.body.get("key")
        key = fenced(raw, guest=True) if n.body.get("from_guest_table") else safe(raw)
        lines.append(f"- {key}: {note_text(n.body, 'value')}{tail}")
        if len(lines) >= FACTS_SHOWN:
            break
    return "\n".join(lines)


def table_facts(rows: Sequence[NoteRow]) -> list[dict[str, str]]:
    """The table's facts for the play screen, newest first: never a GM-only one, since the
    owner's client holds the whole game state."""
    return [
        {"key": str(n.body.get("key") or ""), "value": str(n.body.get("value") or "")}
        for n in rows
        if n.visibility == "table"
    ][:FACTS_SHOWN]
