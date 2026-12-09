"""Dice for Traveller: six-sided dice written as `2D`, `3D+2`, `1D-1`, `2D x 1000`, `3DD`, `D3`
and `D66` (Core Rulebook p5 for the notation, p74 for `DD`).

Every function takes the faces from the caller or from a `random.Random` the caller passes in,
so a roll can be seeded, replayed, or come from the owner's own picks (`engine.HiddenRoll`).
"""

from __future__ import annotations

import random
import re
from collections.abc import Sequence
from dataclasses import dataclass

from jbrain.rpg.engine import RuleError

_EXPR = re.compile(
    r"^\s*(?P<count>\d*)\s*D(?P<destructive>D?)\s*(?P<sides>[36])?"
    r"\s*(?:(?P<sign>[+-])\s*(?P<mod>\d+))?"
    r"\s*(?:[x×*]\s*(?P<mult>\d[\d,]*))?\s*$",
    re.IGNORECASE,
)
MAX_DICE = 20


@dataclass(frozen=True)
class DiceExpr:
    count: int
    modifier: int = 0
    multiplier: int = 1
    destructive: bool = False
    # D3 is a d6 halved, rounded up; D66 reads two dice as tens and units.
    d3: bool = False
    d66: bool = False

    @property
    def faces_needed(self) -> int:
        return 2 if self.d66 else self.count

    def total(self, faces: Sequence[int]) -> int:
        if len(faces) != self.faces_needed:
            raise RuleError(f"{self} needs {self.faces_needed} dice, not {len(faces)}.")
        for f in faces:
            check_face(f)
        if self.d66:
            return faces[0] * 10 + faces[1]
        values = [(f + 1) // 2 for f in faces] if self.d3 else list(faces)
        base = (sum(values) + self.modifier) * self.multiplier
        # A destructive weapon's damage is ten times the roll (p74).
        return base * 10 if self.destructive else base

    def __str__(self) -> str:
        if self.d66:
            return "D66"
        text = f"{self.count}D{'D' if self.destructive else ''}{'3' if self.d3 else ''}"
        if self.modifier:
            text += f"{self.modifier:+d}"
        if self.multiplier != 1:
            text += f" x {self.multiplier}"
        return text


def parse(text: str) -> DiceExpr:
    raw = text.strip()
    if raw.upper() == "D66":
        return DiceExpr(count=2, d66=True)
    m = _EXPR.match(raw)
    if not m:
        raise RuleError(f"{text!r} is not a dice expression like 2D, 3D+2 or 2D x 1000.")
    count = int(m["count"]) if m["count"] else 1
    if not 1 <= count <= MAX_DICE:
        raise RuleError(f"A roll is 1 to {MAX_DICE} dice, not {count}.")
    mod = int(m["mod"]) if m["mod"] else 0
    mult = int(m["mult"].replace(",", "")) if m["mult"] else 1
    if mult < 1:
        raise RuleError("A dice multiplier is at least 1.")
    return DiceExpr(
        count=count,
        modifier=-mod if m["sign"] == "-" else mod,
        multiplier=mult,
        destructive=bool(m["destructive"]),
        # "2D6" is how most games write the book's "2D"; only D3 changes the die.
        d3=m["sides"] == "3",
    )


def whole(value: object, what: str) -> int:
    """Refuse anything but a real whole number, since tool calls and saved games arrive as
    JSON where 3.0, "3" and true would otherwise slip through as numbers."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuleError(f"{what} is a whole number, not {repr(value)[:40]}.")
    return value


def check_face(face: int) -> int:
    whole(face, "A die face")
    if not 1 <= face <= 6:
        raise RuleError(f"A die shows 1 to 6, not {face}.")
    return face


def throw(count: int, rng: random.Random) -> tuple[int, ...]:
    return tuple(rng.randint(1, 6) for _ in range(count))


@dataclass(frozen=True)
class Rolled:
    """A rolled expression with its dice, for the log and the PWA's info boxes."""

    expr: str
    dice: tuple[int, ...]
    total: int


def roll(text: str | DiceExpr, rng: random.Random) -> Rolled:
    expr = parse(text) if isinstance(text, str) else text
    faces = throw(expr.faces_needed, rng)
    return Rolled(str(expr), faces, expr.total(faces))


def read(text: str | DiceExpr, faces: Sequence[int]) -> Rolled:
    """The same as `roll`, with faces the owner picked."""
    expr = parse(text) if isinstance(text, str) else text
    return Rolled(str(expr), tuple(faces), expr.total(faces))
