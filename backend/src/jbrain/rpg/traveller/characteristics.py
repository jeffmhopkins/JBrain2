"""The six characteristics, their dice modifiers, damage to them, and the UPP string.

Core Rulebook p8 for the modifier bands and the human maximum; p74 for damage eroding a
characteristic's modifier until it heals.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from jbrain.rpg.engine import RuleError

NAMES: Final = ("STR", "DEX", "END", "INT", "EDU", "SOC")
PHYSICAL: Final = ("STR", "DEX", "END")
MENTAL: Final = ("INT", "EDU")
HUMAN_MAX: Final = 15
# Extended hexadecimal skips I and O so they are never misread as 1 and 0 (p8's UPP).
_EHEX: Final = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def dm(value: int) -> int:
    """p8: 0 is DM-3, 1-2 is -2, 3-5 is -1, 6-8 is 0, 9-11 is +1, 12-14 is +2, 15+ is +3."""
    if value < 0:
        raise RuleError("A characteristic is never below 0.")
    if value == 0:
        return -3
    # Every three points above 0 is one step, from -2 at 1-2 up to the cap of +3 at 15.
    return min(3, value // 3 - 2)


def ehex(value: int) -> str:
    if not 0 <= value < len(_EHEX):
        raise RuleError(f"{value} has no UPP digit.")
    return _EHEX[value]


def name(value: str) -> str:
    key = value.strip().upper()[:3]
    if key not in NAMES:
        raise RuleError(f"{value!r} is not a characteristic; they are {', '.join(NAMES)}.")
    return key


@dataclass
class Characteristics:
    """Each characteristic's full value, and the points it has lost to damage."""

    full: dict[str, int]
    lost: dict[str, int] = field(default_factory=dict)

    @classmethod
    def of(cls, values: Mapping[str, int], *, maximum: int = HUMAN_MAX) -> Characteristics:
        full = {}
        for raw, v in values.items():
            key = name(raw)
            if not 0 <= v <= maximum:
                raise RuleError(f"{key} must be 0 to {maximum}, not {v}.")
            full[key] = v
        missing = [n for n in NAMES if n not in full]
        if missing:
            raise RuleError(f"Missing {', '.join(missing)}.")
        return cls(full)

    def current(self, key: str) -> int:
        k = name(key)
        return self.full[k] - self.lost.get(k, 0)

    def dm(self, key: str) -> int:
        """The modifier as the characteristic stands now: damage lowers it until healed (p74)."""
        return dm(self.current(key))

    def damaged(self) -> tuple[str, ...]:
        return tuple(n for n in NAMES if self.lost.get(n, 0) > 0)

    def lose(self, key: str, points: int) -> int:
        """Take up to `points` off a characteristic, never below 0; returns what was taken."""
        k = name(key)
        if points < 0:
            raise RuleError("Damage is never negative.")
        taken = min(points, self.current(k))
        if taken:
            self.lost[k] = self.lost.get(k, 0) + taken
        return taken

    def restore(self, key: str, points: int) -> int:
        """Heal up to `points`, never above the full value; returns what was restored."""
        k = name(key)
        if points < 0:
            raise RuleError("Healing is never negative.")
        healed = min(points, self.lost.get(k, 0))
        if healed:
            self.lost[k] -= healed
            if not self.lost[k]:
                del self.lost[k]
        return healed

    def reduce(self, key: str, points: int) -> int:
        """A permanent loss (ageing, injury): lowers the full value, never below 0."""
        k = name(key)
        if points < 0:
            raise RuleError("A reduction is never negative.")
        taken = min(points, self.full[k])
        self.full[k] -= taken
        self.lost[k] = min(self.lost.get(k, 0), self.full[k])
        if not self.lost[k]:
            self.lost.pop(k, None)
        return taken

    def upp(self) -> str:
        """The six current values as extended-hex digits, in book order (p8)."""
        return "".join(ehex(self.current(n)) for n in NAMES)

    def to_dict(self) -> dict[str, dict[str, int]]:
        return {"full": dict(self.full), "lost": dict(self.lost)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Mapping[str, int]]) -> Characteristics:
        made = cls.of(data["full"], maximum=len(_EHEX) - 1)
        for k, v in data.get("lost", {}).items():
            made.lose(k, v)
        return made
