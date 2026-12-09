"""Ageing and pensions. Core Rulebook p46 for pensions and p47 for ageing.

Ageing starts at the end of the fourth term (age 34) and repeats each term; in play, every four
years. The roll is 2D minus the Traveller's total terms (plus the terms on anagathics), and the
Traveller chooses which characteristics take each reduction.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.characteristics import MENTAL, NAMES, PHYSICAL, Characteristics
from jbrain.rpg.traveller.checks import DM

FIRST_AGEING_TERM: Final = 4
TERM_YEARS: Final = 4
START_AGE: Final = 18
CRISIS_COST_PER_DIE: Final = 10_000
PENSION_MIN_TERMS: Final = 5
PENSION_TABLE: Final = {5: 10_000, 6: 12_000, 7: 14_000, 8: 16_000}
PENSION_PER_EXTRA_TERM: Final = 2_000


@dataclass(frozen=True)
class Ageing:
    """How many distinct physical characteristics lose 2, how many others lose 1, and how many
    mental characteristics lose 1."""

    physical_2: int
    physical_1: int
    mental_1: int


_TABLE: Final = {
    -6: Ageing(3, 0, 1),
    -5: Ageing(3, 0, 0),
    -4: Ageing(2, 1, 0),
    -3: Ageing(1, 2, 0),
    -2: Ageing(0, 3, 0),
    -1: Ageing(0, 2, 0),
    0: Ageing(0, 1, 0),
}
NO_EFFECT: Final = Ageing(0, 0, 0)


def ageing_dms(terms: int, anagathic_terms: int = 0) -> tuple[DM, ...]:
    dms = [DM("terms served", -terms)]
    if anagathic_terms:
        dms.append(DM("terms on anagathics", anagathic_terms))
    return tuple(dms)


def ageing(result: int) -> Ageing:
    if result >= 1:
        return NO_EFFECT
    return _TABLE[max(-6, result)]


def ages(term: int) -> bool:
    """Whether ageing is rolled at the end of this (1-based) term."""
    return term >= FIRST_AGEING_TERM


def apply_ageing(
    body: Characteristics,
    effect: Ageing,
    *,
    by_two: Sequence[str] = (),
    by_one: Sequence[str] = (),
    mental: Sequence[str] = (),
) -> bool:
    """Apply the Traveller's picks; returns True on an ageing crisis (any characteristic at 0)."""
    if (len(by_two), len(by_one), len(mental)) != (
        effect.physical_2,
        effect.physical_1,
        effect.mental_1,
    ):
        raise RuleError(
            f"Pick {effect.physical_2} physical to lose 2, {effect.physical_1} to lose 1 and "
            f"{effect.mental_1} mental to lose 1."
        )
    physical = [*by_two, *by_one]
    if len(set(physical)) != len(physical) or any(k not in PHYSICAL for k in physical):
        raise RuleError("Each reduction is to a different physical characteristic.")
    if len(set(mental)) != len(mental) or any(k not in MENTAL for k in mental):
        raise RuleError("A mental reduction is to INT or EDU.")
    for k in by_two:
        body.reduce(k, 2)
    for k in [*by_one, *mental]:
        body.reduce(k, 1)
    return any(body.full[k] == 0 for k in NAMES)


def survive_crisis(body: Characteristics) -> int:
    """Paid-for medical care brings every characteristic at 0 back to 1; returns how many."""
    raised = 0
    for k in NAMES:
        if body.full[k] == 0:
            body.full[k] = 1
            body.lost.pop(k, None)
            raised += 1
    return raised


def crisis_cost(face: int) -> int:
    """1D x Cr10000, or the Traveller dies (p47)."""
    if not 1 <= face <= 6:
        raise RuleError("The cost rolls 1D.")
    return face * CRISIS_COST_PER_DIE


def pension(terms: int, *, eligible: bool = True) -> int:
    """Credits a year for a Traveller who retired after five or more terms in one career; the
    book excludes some careers, which the caller marks with `eligible` (p46)."""
    if not eligible or terms < PENSION_MIN_TERMS:
        return 0
    if terms in PENSION_TABLE:
        return PENSION_TABLE[terms]
    return PENSION_TABLE[8] + PENSION_PER_EXTRA_TERM * (terms - 8)
