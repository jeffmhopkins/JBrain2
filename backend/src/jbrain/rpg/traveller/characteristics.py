"""The six characteristics, their dice modifiers, damage to them, and the UPP string.

Core Rulebook p8 for the modifier bands and the human maximum; p74 for damage eroding a
characteristic's modifier until it heals; p75 for stun damage, which an hour's rest clears.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.dice import whole

NAMES: Final = ("STR", "DEX", "END", "INT", "EDU", "SOC")
PHYSICAL: Final = ("STR", "DEX", "END")
MENTAL: Final = ("INT", "EDU")
HUMAN_MAX: Final = 15
_FULL_NAMES: Final = {
    "STRENGTH": "STR",
    "DEXTERITY": "DEX",
    "ENDURANCE": "END",
    "INTELLIGENCE": "INT",
    "EDUCATION": "EDU",
    "SOCIAL STANDING": "SOC",
}
# Extended hexadecimal skips I and O so they are never misread as 1 and 0 (p8's UPP).
_EHEX: Final = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
# Saved characters may pass the human maximum (augments, aliens, a SOC raised in play), so a
# stored value is bounded only by what a UPP digit can show.
STORED_MAX: Final = len(_EHEX) - 1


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
    """`"dex"`, `"DEX"` or `"Dexterity"` to `"DEX"`."""
    key = " ".join(str(value).strip().upper().split())
    key = _FULL_NAMES.get(key, key)
    if key not in NAMES:
        raise RuleError(f"{value!r} is not a characteristic; they are {', '.join(NAMES)}.")
    return key


def names(values: Mapping[str, int] | list[str] | tuple[str, ...]) -> list[str]:
    keys = [name(v) for v in values]
    if len(set(keys)) != len(keys):
        raise RuleError("A characteristic is named more than once.")
    return keys


@dataclass
class Characteristics:
    """Each characteristic's full value, the points it has lost, and how much of END's loss is
    stun, which rest clears and healing does not count as a wound."""

    full: dict[str, int]
    lost: dict[str, int] = field(default_factory=dict)
    stunned: int = 0

    @classmethod
    def of(cls, values: Mapping[str, int], *, maximum: int = HUMAN_MAX) -> Characteristics:
        full = {}
        for raw, key in zip(values, names(values), strict=True):
            v = whole(values[raw], key)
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

    def wounded(self, key: str) -> int:
        """Points lost to wounds, which healing restores; stun is not one."""
        k = name(key)
        return self.lost.get(k, 0) - (self.stunned if k == "END" else 0)

    def damaged(self) -> tuple[str, ...]:
        return tuple(n for n in NAMES if self.wounded(n) > 0)

    def lose(self, key: str, points: int, *, stun: bool = False) -> int:
        """Take up to `points` off a characteristic, never below 0; returns what was taken."""
        k = name(key)
        if whole(points, "Damage") < 0:
            raise RuleError("Damage is never negative.")
        if stun and k != "END":
            raise RuleError("Stun damage only comes off END.")
        taken = min(points, self.current(k))
        if taken:
            self.lost[k] = self.lost.get(k, 0) + taken
            if stun:
                self.stunned += taken
        return taken

    def restore(self, key: str, points: int) -> int:
        """Heal up to `points` of wounds, never above the full value; returns what healed."""
        k = name(key)
        if whole(points, "Healing") < 0:
            raise RuleError("Healing is never negative.")
        healed = min(points, self.wounded(k))
        if healed:
            self._drop(k, healed)
        return healed

    def recover_stun(self) -> int:
        """An hour's rest clears all stun damage (p75); returns the points recovered."""
        back = self.stunned
        if back:
            self.stunned = 0
            self._drop("END", back)
        return back

    def _drop(self, k: str, points: int) -> None:
        self.lost[k] -= points
        if not self.lost[k]:
            del self.lost[k]

    def reduce(self, key: str, points: int) -> int:
        """A permanent loss (ageing, injury): lowers the full value, never below 0."""
        k = name(key)
        if whole(points, "A reduction") < 0:
            raise RuleError("A reduction is never negative.")
        taken = min(points, self.full[k])
        # Wounds outrank stun when the cap bites, so rest never heals a real wound.
        wounds = self.wounded(k)
        self.full[k] -= taken
        self.lost[k] = min(self.lost.get(k, 0), self.full[k])
        if k == "END":
            self.stunned = self.lost[k] - min(wounds, self.lost[k])
        if not self.lost[k]:
            del self.lost[k]
        return taken

    def upp(self) -> str:
        """The six current values as extended-hex digits, in book order (p8)."""
        return "".join(ehex(self.current(n)) for n in NAMES)

    def to_dict(self) -> dict[str, object]:
        return {"full": dict(self.full), "lost": dict(self.lost), "stunned": self.stunned}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Characteristics:
        full, lost = data.get("full"), data.get("lost", {})
        if not isinstance(full, Mapping) or not isinstance(lost, Mapping):
            raise RuleError("Saved characteristics need 'full' and 'lost' mappings.")
        made = cls.of(full, maximum=STORED_MAX)
        for raw, k in zip(lost, names(lost), strict=True):
            v = whole(lost[raw], f"{k}'s loss")
            if not 0 <= v <= made.full[k]:
                raise RuleError(f"{k} cannot have lost {v} of {made.full[k]}.")
            if v:
                made.lost[k] = v
        stunned = whole(data.get("stunned", 0), "Stun")
        if not 0 <= stunned <= made.lost.get("END", 0):
            raise RuleError("Stun cannot exceed END's loss.")
        made.stunned = stunned
        return made
