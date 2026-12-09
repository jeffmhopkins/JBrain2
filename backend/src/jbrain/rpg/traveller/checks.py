"""Task checks: 2D plus modifiers against a difficulty, read by its Effect.

Core Rulebook p57-58 for the check and the difficulty ladder; p59 for boon and bane, Effect,
opposed checks and multiple tasks; p60 for timeframes and task chains. Each check keeps its
parts (the dice, each DM with its source, the target) so the log and the info boxes can show
how a result came about.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.dice import check_face


class Difficulty(IntEnum):
    """The target each difficulty needs (p58); unnamed checks are Average."""

    SIMPLE = 2
    EASY = 4
    ROUTINE = 6
    AVERAGE = 8
    DIFFICULT = 10
    VERY_DIFFICULT = 12
    FORMIDABLE = 14
    IMPOSSIBLE = 16

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title()


def difficulty(value: str | int) -> Difficulty:
    """A named difficulty or its target. `check` also takes a bare int target, for opposed
    rolls and the book's odd targets; tool inputs go through here."""
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    if isinstance(value, int):
        try:
            return Difficulty(value)
        except ValueError:
            raise RuleError(f"{value} is not a difficulty target (2 to 16, even).") from None
    key = value.strip().upper().replace(" ", "_").replace("-", "_")
    if key in Difficulty.__members__:
        return Difficulty[key]
    raise RuleError(f"{value!r} is not a difficulty; they run Simple to Impossible.")


def harder(base: Difficulty, steps: int = 1) -> Difficulty:
    """Each extra task done at once makes the check one step harder (p59), up to Impossible."""
    ladder = list(Difficulty)
    return ladder[max(0, min(len(ladder) - 1, ladder.index(base) + steps))]


class Outcome(StrEnum):
    EXCEPTIONAL_FAILURE = "exceptional failure"
    FAILURE = "failure"
    MARGINAL_FAILURE = "marginal failure"
    MARGINAL_SUCCESS = "marginal success"
    SUCCESS = "success"
    EXCEPTIONAL_SUCCESS = "exceptional success"


def outcome(effect: int) -> Outcome:
    """p59's Effect bands."""
    if effect <= -6:
        return Outcome.EXCEPTIONAL_FAILURE
    if effect <= -2:
        return Outcome.FAILURE
    if effect == -1:
        return Outcome.MARGINAL_FAILURE
    if effect == 0:
        return Outcome.MARGINAL_SUCCESS
    if effect <= 5:
        return Outcome.SUCCESS
    return Outcome.EXCEPTIONAL_SUCCESS


@dataclass(frozen=True)
class DM:
    source: str
    value: int


def dice_needed(*, boon: bool = False, bane: bool = False) -> int:
    """A boon or a bane rolls a third die; together they cancel (p59)."""
    return 3 if boon != bane else 2


@dataclass(frozen=True)
class Check:
    dice: tuple[int, ...]
    kept: tuple[int, int]
    dms: tuple[DM, ...]
    target: int
    boon: bool
    bane: bool

    @property
    def modifier(self) -> int:
        return sum(d.value for d in self.dms)

    @property
    def total(self) -> int:
        return sum(self.kept) + self.modifier

    @property
    def effect(self) -> int:
        return self.total - self.target

    @property
    def succeeded(self) -> bool:
        return self.effect >= 0

    @property
    def outcome(self) -> Outcome:
        return outcome(self.effect)

    def to_dict(self) -> dict[str, object]:
        return {
            "dice": list(self.dice),
            "kept": list(self.kept),
            "dms": [{"source": d.source, "value": d.value} for d in self.dms],
            "boon": self.boon,
            "bane": self.bane,
            "total": self.total,
            "target": self.target,
            "effect": self.effect,
            "outcome": self.outcome.value,
        }


def check(
    dice: Sequence[int],
    dms: Sequence[DM] = (),
    target: Difficulty | int = Difficulty.AVERAGE,
    *,
    boon: bool = False,
    bane: bool = False,
) -> Check:
    """Read a rolled check. With a boon the best two of three dice count, with a bane the
    worst two; only one applies, so both together cancel."""
    faces = tuple(check_face(f) for f in dice)
    if len(faces) != dice_needed(boon=boon, bane=bane):
        raise RuleError(f"This check needs {dice_needed(boon=boon, bane=bane)} dice.")
    ordered = sorted(faces)
    if boon and not bane:
        kept = (ordered[1], ordered[2])
    elif bane and not boon:
        kept = (ordered[0], ordered[1])
    else:
        kept = (faces[0], faces[1])
    return Check(faces, kept, tuple(dms), int(target), boon, bane)


def opposed(a: Check, b: Check) -> int:
    """The higher Effect wins (p59): 1 if `a` wins, -1 if `b` does, 0 on a tie for the referee."""
    return (a.effect > b.effect) - (a.effect < b.effect)


def task_chain_dm(effect: int) -> int:
    """The DM a check's Effect passes to the next in a chain (p60)."""
    if effect <= -6:
        return -3
    if effect <= -2:
        return -2
    if effect == -1:
        return -1
    if effect == 0:
        return 0
    return 1 if effect <= 5 else 2


@dataclass(frozen=True)
class Timeframe:
    dice: str
    unit_seconds: int
    label: str


TIMEFRAMES: Final = (
    Timeframe("1D", 1, "1D seconds"),
    Timeframe("1D", 6, "1D combat rounds"),
    Timeframe("1D", 10, "1D x 10 seconds"),
    Timeframe("1D", 60, "1D minutes"),
    Timeframe("1D", 600, "1D x 10 minutes"),
    Timeframe("1D", 3_600, "1D hours"),
    Timeframe("1D", 14_400, "1D x 4 hours"),
    Timeframe("1D", 36_000, "1D x 10 hours"),
    Timeframe("1D", 86_400, "1D days"),
)
HASTE_DM: Final = 2


def timeframe(label: str) -> int:
    for i, t in enumerate(TIMEFRAMES):
        if t.label.lower() == label.strip().lower():
            return i
    raise RuleError(f"{label!r} is not on the timeframe ladder.")


def hurry(base: int, steps: int) -> tuple[Timeframe, DM | None]:
    """Choose, before rolling, to work `steps` levels faster (negative: slower). Each level
    faster is DM-2 and each slower is DM+2 (p60)."""
    if not 0 <= base < len(TIMEFRAMES):
        raise RuleError("No such timeframe.")
    new = base - steps
    if not 0 <= new < len(TIMEFRAMES):
        raise RuleError("The timeframe ladder does not go that far.")
    if steps == 0:
        return TIMEFRAMES[base], None
    word = "faster" if steps > 0 else "slower"
    return TIMEFRAMES[new], DM(f"working {abs(steps)} level(s) {word}", -HASTE_DM * steps)


def duration_seconds(frame: Timeframe, face: int) -> int:
    return check_face(face) * frame.unit_seconds
