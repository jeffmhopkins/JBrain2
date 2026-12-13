"""Skill levels and specialties, and the modifier a skill gives a check.

Core Rulebook p56: no level is untrained (DM-3), level 0 avoids that penalty, each level above
is DM+1, and a specialty is chosen on reaching level 1 in a skill that has them; a Traveller
with one specialty uses the skill's level 0 for the others. p66: Jack-of-all-Trades cuts the
unskilled penalty by its level, so level 3 removes it and more gives nothing further.
p68: Profession is the exception: its specialties are learned one by one, so holding one gives
no other at level 0; only Profession 0 itself (a general grasp of working) does.
p94: armor that needs a skill costs DM-1 per missing level, or the unskilled DM-3 with none
(p69's Vacc Suit text says DM-2 a level; the armor rule is the one followed).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.dice import whole

UNSKILLED_DM: Final = -3
JOAT: Final = "jack of all trades"
PROFESSION: Final = "profession"
MAX_LEVEL: Final = 6
# The skills that split into specialties (p56-57's list). Names only: the specialties
# themselves come from the rules pack. A caller with the pack passes `has_specialities`.
WITH_SPECIALITIES: Final = frozenset(
    {
        "animals",
        "art",
        "athletics",
        "drive",
        "electronics",
        "engineer",
        "flyer",
        "gun combat",
        "gunner",
        "heavy weapons",
        "language",
        "melee",
        "pilot",
        "profession",
        "science",
        "seafarer",
        "tactics",
    }
)
_NAME = re.compile(r"^\s*([^()]+?)\s*(?:\(\s*([^()]+?)\s*\))?\s*$")


def fold(text: str) -> str:
    # Hyphens and spacing vary between tables and between models ("Jack-of-all-Trades").
    return " ".join(re.sub(r"[-_]", " ", text).lower().split())


def split(text: str) -> tuple[str, str | None]:
    """`"Engineer (jump drive)"` to `("engineer", "jump drive")`, lower-cased."""
    m = _NAME.match(str(text))
    if not m or not m[1].strip():
        raise RuleError(f"{text!r} is not a skill like 'Pilot' or 'Engineer (jump drive)'.")
    spec = fold(m[2]) if m[2] else None
    # "(any)" in a career table means the Traveller picks; it is never a held specialty.
    return fold(m[1]), None if spec == "any" else spec


def label(skill: str, speciality: str | None) -> str:
    return f"{skill} ({speciality})" if speciality else skill


def _specialised(skill: str, given: bool | None) -> bool:
    return skill in WITH_SPECIALITIES if given is None else given


@dataclass
class Skills:
    """Each held skill's base level, and each specialty's level, keyed in lower case."""

    base: dict[str, int] = field(default_factory=dict)
    specialities: dict[str, dict[str, int]] = field(default_factory=dict)

    def level(self, text: str) -> int | None:
        """The level that applies to a check with this skill, or None if untrained."""
        skill, spec = split(text)
        if spec is not None and spec in self.specialities.get(skill, {}):
            return self.specialities[skill][spec]
        if skill in self.base:
            return self.base[skill]
        if skill == PROFESSION:
            return None
        return 0 if self.specialities.get(skill) else None

    def check_dm(self, text: str) -> int:
        held = self.level(text)
        if held is not None:
            return held
        return UNSKILLED_DM + min(3, max(0, self.base.get(JOAT, 0)))

    def set(self, text: str, level: int, *, has_specialities: bool | None = None) -> None:
        """Hold `text` at exactly `level`; a skill with specialties needs one from level 1."""
        skill, spec = split(text)
        if not 0 <= whole(level, "A skill level") <= MAX_LEVEL:
            raise RuleError(f"A skill level is 0 to {MAX_LEVEL}, not {level}.")
        if spec is None:
            if _specialised(skill, has_specialities) and level > 0:
                raise RuleError(f"Choose a specialty for {skill} at level 1 or above.")
            self.base[skill] = level
            return
        if level == 0:
            held = self.specialities.get(skill, {})
            held.pop(spec, None)
            if not held:
                self.specialities.pop(skill, None)
            self.base.setdefault(skill, 0)
            return
        self.specialities.setdefault(skill, {})[spec] = level

    def raise_by_one(self, text: str, *, has_specialities: bool | None = None) -> int:
        """A skill gained from a table: level 1 if untrained, otherwise one level higher."""
        skill, spec = split(text)
        if _specialised(skill, has_specialities) and spec is None:
            raise RuleError(f"Choose a specialty of {skill} to raise it.")
        current = self.specialities.get(skill, {}).get(spec) if spec else self.base.get(skill)
        new = 1 if current is None else current + 1
        self.set(text, new, has_specialities=has_specialities)
        return new

    def to_dict(self) -> dict[str, dict[str, int] | dict[str, dict[str, int]]]:
        specs = {k: dict(v) for k, v in self.specialities.items()}
        return {"base": dict(self.base), "specialities": specs}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Skills:
        base, specialities = data.get("base", {}), data.get("specialities", {})
        if not isinstance(base, Mapping) or not isinstance(specialities, Mapping):
            raise RuleError("Saved skills need 'base' and 'specialities' mappings.")
        made = cls()
        for k, v in base.items():
            # Saved data may come from a pack that splits skills differently from our list.
            made.set(str(k), whole(v, "A skill level"), has_specialities=False)
        for k, specs in specialities.items():
            if not isinstance(specs, Mapping):
                raise RuleError(f"{k}'s specialties must be a mapping.")
            for spec, v in specs.items():
                made.set(label(str(k), str(spec)), whole(v, "A skill level"))
        return made


def armour_skill_dm(required: int, skills: Skills, skill: str) -> int:
    """The DM for every check made while wearing armor that needs `skill` at `required`.
    With no skill it is "the usual" unskilled penalty (p94), so Jack-of-all-Trades cuts it as
    it cuts any other (p66)."""
    held = skills.level(skill)
    if held is None:
        return skills.check_dm(skill)
    return -max(0, required - held)
