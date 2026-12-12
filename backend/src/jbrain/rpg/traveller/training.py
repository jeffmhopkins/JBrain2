"""Training between adventures: raising one skill by weeks of study (Core Rulebook, the
Training rules; the pack's glossary gives the page).

A Traveller studies one skill at a time in Study Periods of eight weeks. The weeks need not
run together, but each is given wholly to study, so the referee or the owner says which weeks
count. At the end of each period the Traveller makes an Average (8+) EDU check: success counts
the period, failure means nothing was learned and the period is spent. Reaching a level takes as
many successful periods as that level, and level 0 takes one.

Readings taken where the book leaves room:

- The check is EDU alone: no skill applies to learning a new one.
- Choosing another skill drops the one under way, with its weeks and periods. The book's "one
  skill at a time" is read as the study itself, not a ledger kept per skill.
- A level reached by training is held to the creation limits that apply for life (p16): no more
  than 3 x (INT + EDU) levels in all. The level-4 cap is creation's alone, so training may
  reach the engine's highest level.
- A skill with specialities is trained to 0 without one; past 0 the speciality is named when
  the study starts, as a gain from a table names it.

The state lives on the lifepath (`Lifepath.training`), so it is saved with the character, goes
into a game on the seat's sheet, and comes home with it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.characteristics import Characteristics
from jbrain.rpg.traveller.skills import MAX_LEVEL, Skills, label

PERIOD_WEEKS: Final = 8
CHARACTERISTIC: Final = "EDU"
TARGET: Final = 8
# p16: total skill levels at most this many times INT + EDU.
LIMIT_FACTOR: Final = 3
# One call's worth of weeks: a year covers any stretch between adventures.
WEEKS_MAX: Final = 52


def periods_needed(level: int) -> int:
    """Successful periods to reach `level`: the level itself, and one for level 0."""
    return max(1, level)


def total_levels(skills: Skills) -> int:
    return sum(skills.base.values()) + sum(sum(v.values()) for v in skills.specialities.values())


def room(skills: Skills, chars: Characteristics) -> int:
    """Skill levels still open under the lifelong limit (p16)."""
    return LIMIT_FACTOR * (chars.full["INT"] + chars.full["EDU"]) - total_levels(skills)


def next_level(skills: Skills, skill: str, spec: str | None) -> int:
    """The level study of this skill (or speciality) works toward."""
    if spec is None:
        held = skills.base.get(skill)
        if held is None and skills.specialities.get(skill):
            held = 0
        return 0 if held is None else held + 1
    owned = skills.specialities.get(skill, {}).get(spec)
    if owned is not None:
        return owned + 1
    if skills.level(skill) is None:
        raise RuleError(f"Train {skill} to level 0 first; a speciality comes at level 1.")
    return 1


def plan(
    skills: Skills,
    chars: Characteristics,
    skill: str,
    spec: str | None,
    *,
    specialised: bool,
) -> dict[str, Any]:
    """A new course of study, refused if the skill can go no higher."""
    level = next_level(skills, skill, spec)
    if specialised and spec is None and level >= 1:
        raise RuleError(f"Choose a speciality of {skill} to train it past level 0.")
    if level > MAX_LEVEL:
        raise RuleError(f"{label(skill, spec)} is already at the highest level.")
    if level > 0 and room(skills, chars) < 1:
        raise RuleError(
            "The skill limits leave no room: a Traveller holds at most"
            f" {LIMIT_FACTOR} x (INT + EDU) skill levels in all."
        )
    return {
        "skill": label(skill, spec),
        "level": level,
        "weeks": 0,
        "periods": 0,
        "needed": periods_needed(level),
    }


def current(state: Any) -> dict[str, Any]:
    if not isinstance(state, Mapping) or not state.get("skill"):
        raise RuleError("No skill is being studied; choose one to train first.")
    return dict(state)


def due(state: Any) -> bool:
    """Whether the period's eight weeks are in, so its check is owed before more study."""
    return isinstance(state, Mapping) and int(state.get("weeks") or 0) >= PERIOD_WEEKS


def add_weeks(state: Any, weeks: Any) -> tuple[dict[str, Any], int]:
    """Count weeks of study toward the period under way. Weeks past its end don't count: a
    period is judged before the next begins, so the caller says how many were left over.
    Returns the new state and the weeks that counted."""
    if isinstance(weeks, bool) or not isinstance(weeks, int) or not 1 <= weeks <= WEEKS_MAX:
        raise RuleError(f"Weeks of study are a whole number from 1 to {WEEKS_MAX}.")
    got = current(state)
    if due(got):
        raise RuleError("This study period is complete: roll its EDU check first.")
    have = int(got.get("weeks") or 0)
    used = min(weeks, PERIOD_WEEKS - have)
    got["weeks"] = have + used
    return got, used


def settle(state: Any, succeeded: bool) -> tuple[dict[str, Any] | None, bool]:
    """The period's check is in: count it or spend it. Returns the state that goes on (None
    once the level is reached) and whether the level was reached."""
    got = current(state)
    if not due(got):
        raise RuleError(f"A study period is {PERIOD_WEEKS} weeks; it is not over yet.")
    got["weeks"] = 0
    if succeeded:
        got["periods"] = int(got.get("periods") or 0) + 1
    if got["periods"] >= int(got.get("needed") or periods_needed(int(got["level"]))):
        return None, True
    return got, False


def view(state: Any, chars: Characteristics | None, skills: Skills) -> dict[str, Any] | None:
    """What a screen shows of the study under way: the period's weeks, the periods won and
    needed, and the check with this Traveller's EDU DM."""
    if not isinstance(state, Mapping) or not state.get("skill"):
        return None
    dm = chars.dm(CHARACTERISTIC) if chars is not None else 0
    return {
        "skill": str(state["skill"]),
        "level": int(state.get("level") or 0),
        "weeks": int(state.get("weeks") or 0),
        "period_weeks": PERIOD_WEEKS,
        "periods": int(state.get("periods") or 0),
        "needed": int(state.get("needed") or 1),
        "due": due(state),
        "characteristic": CHARACTERISTIC,
        "target": TARGET,
        "dm": dm,
        "room": room(skills, chars) if chars is not None else None,
    }
