"""Skill levels and specialities, and the modifier a skill gives a check.

Core Rulebook p56: no level is untrained (DM-3), level 0 avoids that penalty, each level above
is DM+1, and a speciality is chosen on reaching level 1 in a skill that has them; a Traveller
with one speciality uses the skill's level 0 for the others. p66: Jack-of-all-Trades cuts the
unskilled penalty by its level, so level 3 removes it and more gives nothing further.
p94: armour that needs a skill costs DM-1 per missing level, or the unskilled DM-3 with none.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from jbrain.rpg.engine import RuleError

UNSKILLED_DM: Final = -3
JOAT: Final = "jack-of-all-trades"
MAX_LEVEL: Final = 6
_NAME = re.compile(r"^\s*([^()]+?)\s*(?:\(\s*([^()]+?)\s*\))?\s*$")


def split(text: str) -> tuple[str, str | None]:
    """`"Engineer (jump drive)"` to `("engineer", "jump drive")`, lower-cased."""
    m = _NAME.match(text)
    if not m or not m[1].strip():
        raise RuleError(f"{text!r} is not a skill like 'Pilot' or 'Engineer (jump drive)'.")
    spec = m[2].lower() if m[2] else None
    # "(any)" in a career table means the Traveller picks; it is never a held speciality.
    return m[1].lower(), None if spec == "any" else spec


def label(skill: str, speciality: str | None) -> str:
    return f"{skill} ({speciality})" if speciality else skill


@dataclass
class Skills:
    """Each held skill's base level, and each speciality's level, keyed in lower case."""

    base: dict[str, int] = field(default_factory=dict)
    specialities: dict[str, dict[str, int]] = field(default_factory=dict)

    def level(self, text: str) -> int | None:
        """The level that applies to a check with this skill, or None if untrained."""
        skill, spec = split(text)
        if spec is not None and spec in self.specialities.get(skill, {}):
            return self.specialities[skill][spec]
        if skill in self.base:
            return self.base[skill]
        return 0 if self.specialities.get(skill) else None

    def check_dm(self, text: str) -> int:
        held = self.level(text)
        if held is not None:
            return held
        return UNSKILLED_DM + min(3, max(0, self.base.get(JOAT, 0)))

    def set(self, text: str, level: int, *, has_specialities: bool = False) -> None:
        """Hold `text` at exactly `level`; a skill with specialities needs one from level 1."""
        skill, spec = split(text)
        if not 0 <= level <= MAX_LEVEL:
            raise RuleError(f"A skill level is 0 to {MAX_LEVEL}, not {level}.")
        if spec is None:
            if has_specialities and level > 0:
                raise RuleError(f"Choose a speciality for {skill} at level 1 or above.")
            self.base[skill] = level
            return
        if level == 0:
            self.base.setdefault(skill, 0)
            return
        self.specialities.setdefault(skill, {})[spec] = level

    def raise_by_one(self, text: str, *, has_specialities: bool = False) -> int:
        """A skill gained from a table: level 1 if untrained, otherwise one level higher."""
        skill, spec = split(text)
        if has_specialities and spec is None:
            raise RuleError(f"Choose a speciality of {skill} to raise it.")
        current = self.specialities.get(skill, {}).get(spec) if spec else self.base.get(skill)
        new = 1 if current is None else current + 1
        self.set(text, new, has_specialities=has_specialities)
        return new

    def to_dict(self) -> dict[str, dict[str, int] | dict[str, dict[str, int]]]:
        specs = {k: dict(v) for k, v in self.specialities.items()}
        return {"base": dict(self.base), "specialities": specs}

    @classmethod
    def from_dict(cls, data: Mapping[str, Mapping[str, object]]) -> Skills:
        made = cls()
        for k, v in data.get("base", {}).items():
            made.set(k, _int(v))
        for k, specs in data.get("specialities", {}).items():
            if not isinstance(specs, Mapping):
                raise RuleError(f"{k}'s specialities must be a mapping.")
            for spec, v in specs.items():
                made.set(label(k, str(spec)), _int(v))
        return made


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuleError(f"A skill level is a whole number, not {value!r}.")
    return value


def armour_skill_dm(required: int, skills: Skills, skill: str) -> int:
    """The DM for every check made while wearing armour that needs `skill` at `required`."""
    held = skills.level(skill)
    if held is None:
        return UNSKILLED_DM
    return -max(0, required - held)
