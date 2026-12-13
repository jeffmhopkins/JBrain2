"""Random encounters and NPC reactions, read from the rules pack's own tables.

Both are the referee's rolls, made on the engine's dice. Which tables exist, their dice and every
row's words come from the pack (`RulesPack.encounter_tables`, `generator_tables`,
`distance_table`, `reaction_table`): code only finds the table, rolls its dice, adds the DMs the
referee names and reads the row.

The Core Rulebook gives no roll for how a person reacts to the crew (only animals have one,
p85), so a pack may carry no reaction table. A reaction is then refused: how they react is the
referee's call, never answered from a table the book lacks.
"""

from __future__ import annotations

import random
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import dice
from jbrain.rpg.traveller.checks import DM
from jbrain.rpg.traveller.pack import DiceTable, RulesPack

NO_REACTION_TABLE: Final = (
    "This rules pack has no reaction table, and the rulebook gives no roll for how a person"
    " reacts: that is your call as referee, from who they are and what the crew has done. If a"
    " Traveller tries to sway them, use call_for_check with Persuade, Diplomat, Carouse or"
    " Streetwise, at a difficulty for how hard this person is to sway."
)
# p145: in space, roll 1D every day; only a 6 meets something.
DAILY_ENCOUNTER_FACE: Final = 6
# A row like p88's "Roll on the Random Patron table" is followed, a few links deep at most.
CHAIN_MAX: Final = 3
_ROLL_ON = re.compile(r"^\s*roll on the (?P<name>.+?)(?:\s+table)?\s*\.?\s*$", re.IGNORECASE)


def _fold(text: str) -> str:
    return " ".join(str(text).replace("_", " ").split()).casefold()


def rollable_tables(pack: RulesPack) -> list[DiceTable]:
    """Every table `encounter` rolls: the random encounter tables, then the quick patron,
    mission and NPC ones."""
    out = pack.encounter_tables()
    have = {t.id for t in out}
    return out + [t for t in pack.generator_tables() if t.id not in have]


def encounter_table(pack: RulesPack, name: str) -> DiceTable:
    """An encounter table by id or name (in any case); a refusal lists the pack's own."""
    tables = rollable_tables(pack)
    if not tables:
        raise RuleError("This rules pack has no random encounter tables.")
    key = _fold(name)
    for t in tables:
        if key in (_fold(t.id), _fold(t.name)):
            return t
    if not key and len(tables) == 1:
        return tables[0]
    listed = "; ".join(f"{t.id} ({t.name})" for t in tables)
    lead = f"There is no encounter table {name[:60]!r}. " if key else "Name the table. "
    raise RuleError(f"{lead}The encounter tables are: {listed}.")


def _expr(table: DiceTable) -> dice.DiceExpr:
    try:
        return dice.parse(table.dice)
    except RuleError:
        raise RuleError(
            f"The table {table.name} rolls {table.dice}, which play can't roll."
        ) from None


def roll_on(table: DiceTable, faces: Sequence[int], dms: Sequence[DM] = ()) -> dict[str, Any]:
    """Read the row the dice (plus any DMs) land on.

    On a D66 table the DMs go on the first die only, so they move the roll by whole tens
    (p145: "applying the following DMs to the first dice rolled on the D66 only"), and a roll
    past its rows is no row. On any other table a total past the ends reads the nearest row,
    as a table's "12+" would; a gap the pack left reads as no row."""
    expr = _expr(table)
    natural = expr.total(faces)
    shift = sum(d.value for d in dms)
    if expr.d66:
        total = (faces[0] + shift) * 10 + faces[1]
        row = table.row(total)
    else:
        total = natural + shift
        row = table.row(total)
        if row is None and table.rows:
            lows = [r.low for r in table.rows if r.low is not None]
            highs = [r.high for r in table.rows if r.high is not None]
            if lows and total < min(lows):
                row = min(table.rows, key=lambda r: r.low if r.low is not None else -(10**6))
            elif highs and total > max(highs):
                row = max(table.rows, key=lambda r: r.high if r.high is not None else 10**6)
    got: dict[str, Any] = {
        "table": table.id,
        "table_name": table.name,
        "pages": table.pages,
        "expr": str(expr),
        "dice": list(faces),
        "natural": natural,
        "dms": [{"source": d.source, "value": d.value} for d in dms],
        "total": total,
        "row": row.roll if row else None,
        "result": row.text if row else None,
    }
    if expr.d66 and dms:
        got["dms_on"] = "first die"
    # A row the book prints in bold (p145) is one the crew cannot ignore.
    if row is not None and "must_respond" in row.fields:
        got["must_respond"] = bool(row.fields["must_respond"])
    return got


def throw(table: DiceTable, rng: random.Random) -> list[int]:
    return list(dice.throw(_expr(table).faces_needed, rng))


def reaction_table(pack: RulesPack) -> DiceTable:
    found = pack.reaction_table()
    if found is None:
        raise RuleError(NO_REACTION_TABLE)
    return found


def _plural_fold(text: str) -> str:
    key = _fold(text)
    return key[:-1] if key.endswith("s") else key


def _named_table(pack: RulesPack, result: Any) -> DiceTable | None:
    match = _ROLL_ON.match(str(result or ""))
    if match is None:
        return None
    key = _plural_fold(match["name"])
    return next(
        (t for t in rollable_tables(pack) if key in (_plural_fold(t.id), _plural_fold(t.name))),
        None,
    )


def follow(pack: RulesPack, got: Mapping[str, Any], rng: random.Random) -> list[dict[str, Any]]:
    """The rolls a "Roll on the ... table" row sends on to (p88), each on its own table."""
    chain: list[dict[str, Any]] = []
    seen = {got.get("table")}
    current: Mapping[str, Any] = got
    for _ in range(CHAIN_MAX):
        nxt = _named_table(pack, current.get("result"))
        if nxt is None or nxt.id in seen:
            break
        seen.add(nxt.id)
        current = roll_on(nxt, throw(nxt, rng))
        chain.append(dict(current))
    return chain


def distance_table(pack: RulesPack) -> DiceTable:
    found = pack.distance_table()
    if found is None:
        raise RuleError("This rules pack has no Encounter Distance table to roll.")
    return found


def met_today(face: int) -> bool:
    """The daily space check (p145): a 6 on 1D, and only a 6, meets something."""
    return dice.check_face(face) == DAILY_ENCOUNTER_FACE
