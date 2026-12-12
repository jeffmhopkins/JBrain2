"""Random encounters and NPC reactions, read from the rules pack's own tables.

Both are the referee's rolls, made on the engine's dice. Which tables exist, their dice and every
row's words come from the pack (`RulesPack.encounter_tables`, `reaction_table`): code only finds
the table, rolls its dice, adds the DMs the referee names and reads the row.

The 2022 Core Rulebook settles how a person reacts with checks (Persuade, Diplomat, Carouse,
Streetwise and the like) rather than a reaction table, so a pack may carry none. A reaction is
then refused with a pointer to `call_for_check`, never answered from a table the book lacks.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import dice
from jbrain.rpg.traveller.checks import DM
from jbrain.rpg.traveller.pack import DiceTable, RulesPack

NO_REACTION_TABLE: Final = (
    "This rules pack has no reaction table: the rulebook settles how someone reacts with a"
    " check. Use call_for_check with the Traveller's Persuade, Diplomat, Carouse or Streetwise,"
    " at a difficulty for how hard this person is to sway."
)


def _fold(text: str) -> str:
    return " ".join(str(text).replace("_", " ").split()).casefold()


def encounter_table(pack: RulesPack, name: str) -> DiceTable:
    """An encounter table by id or name (in any case); a refusal lists the pack's own."""
    tables = pack.encounter_tables()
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
    """Read the row the dice (plus any DMs) land on. A total past the table's ends reads its
    nearest row, as a table's "12+" would; a gap the pack left reads as no row."""
    expr = _expr(table)
    natural = expr.total(faces)
    total = natural + sum(d.value for d in dms)
    row = table.row(total)
    if row is None and table.rows:
        lows = [r.low for r in table.rows if r.low is not None]
        highs = [r.high for r in table.rows if r.high is not None]
        if lows and total < min(lows):
            row = min(table.rows, key=lambda r: r.low if r.low is not None else -(10**6))
        elif highs and total > max(highs):
            row = max(table.rows, key=lambda r: r.high if r.high is not None else 10**6)
    return {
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


def throw(table: DiceTable, rng: random.Random) -> list[int]:
    return list(dice.throw(_expr(table).faces_needed, rng))


def reaction_table(pack: RulesPack) -> DiceTable:
    found = pack.reaction_table()
    if found is None:
        raise RuleError(NO_REACTION_TABLE)
    return found
