"""Travel: the jump between systems and the burn within one (Core Rulebook, Spacecraft
Operations: jump travel and interplanetary travel times).

A jump is two checks and a week. The astrogator plots it (an Easy Astrogation check, EDU,
DM-1 per parsec); a failed plot is plotted again. The engineer fires the drive (an Easy
Engineer (j-drive) check, EDU), with the plot's Effect carried in as a task chain and DM-4
inside the 100-diameter limit, DM-2 on unrefined fuel, DM-1 per month the drive is behind on
maintenance; a failed one misjumps. The drive burns a tenth of the hull's tonnage in fuel per
parsec, and the ship spends 148+6D hours in jump space. A misjump by Effect -1 arrives 1D days
late; by -2, at the target system but 1D x 100 diameters from the world; anything worse is the
referee's, from the book's range of outcomes.

In-system, a ship accelerates to the halfway point and turns over to brake the rest of the
way: time = 2 * sqrt(distance / acceleration), with 1G taken as 10 m/s^2, as the book's
transit table reads. A world's diameter is its UWP size digit times 1,600 km.

Readings taken where the book leaves room: fuel is whole tons, rounded up, since the sheet
keeps whole tons; a misjump worse than -2 is left to the referee (where the ship comes out,
or whether it does), as the book leaves it; the optional extra subjective days of a late
arrival are the referee's to narrate.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.checks import DM, Difficulty, task_chain_dm
from jbrain.rpg.traveller.dice import check_face

PLOT_DIFFICULTY: Final = Difficulty.EASY
PLOT_SKILL: Final = "astrogation"
ENGAGE_DIFFICULTY: Final = Difficulty.EASY
ENGAGE_SKILL: Final = "engineer (j-drive)"
CHARACTERISTIC: Final = "EDU"
INSIDE_LIMIT_DM: Final = -4
UNREFINED_DM: Final = -2
MAINTENANCE_DM_PER_MONTH: Final = -1
MAINTENANCE_MONTHS_MAX: Final = 60
JUMP_HOURS_BASE: Final = 148
JUMP_DICE: Final = 6
FUEL_TONS_PER_PARSEC_PER_TON: Final = 0.1
LIMIT_DIAMETERS: Final = 100
KM_PER_SIZE: Final = 1_600
KM_PER_AU: Final = 149_597_870
METRES_PER_SECOND_SQUARED_PER_G: Final = 10
DIAMETER_KM_MAX: Final = 1_000_000
# Out to the edge of a system's planets at 1G is about a fortnight; past that a ship jumps.
DISTANCE_KM_MAX: Final = 100 * KM_PER_AU


def jump_fuel(tons: int, parsecs: int) -> int:
    """Tons of fuel a jump of `parsecs` burns in a hull of `tons`: a tenth of the hull per
    parsec, in whole tons."""
    if tons < 1 or parsecs < 1:
        raise RuleError("A jump needs a hull's tonnage and at least one parsec.")
    return math.ceil(tons * parsecs * FUEL_TONS_PER_PARSEC_PER_TON - 1e-9)


def misjump_kind(effect: int) -> str | None:
    """None for a clean jump; "late" (Effect -1), "off" (-2) or "lost" (worse)."""
    if effect >= 0:
        return None
    return {-1: "late", -2: "off"}.get(effect, "lost")


def plot_dms(parsecs: int) -> list[DM]:
    return [DM(f"jump-{parsecs}", -parsecs)]


def engage_dms(
    plot_effect: int, *, inside_limit: bool, unrefined: bool, overdue_months: int
) -> list[DM]:
    """The engineer's DMs besides EDU and skill: the plot's Effect as a chain, then the book's
    hazards. A zero DM is left out, as a check's parts list only what moved it."""
    if not 0 <= overdue_months <= MAINTENANCE_MONTHS_MAX:
        raise RuleError(f"maintenance_overdue is 0 to {MAINTENANCE_MONTHS_MAX} months.")
    out = [DM(f"plot, Effect {plot_effect:+d}", task_chain_dm(plot_effect))]
    if inside_limit:
        out.append(DM("inside the 100-diameter limit", INSIDE_LIMIT_DM))
    if unrefined:
        out.append(DM("unrefined fuel", UNREFINED_DM))
    if overdue_months:
        months = "month" if overdue_months == 1 else "months"
        out.append(
            DM(
                f"maintenance {overdue_months} {months} overdue",
                MAINTENANCE_DM_PER_MONTH * overdue_months,
            )
        )
    return [p for p in out if p.value]


def jump_hours(faces: Sequence[int]) -> int:
    """148+6D hours in jump space: about a week."""
    if len(faces) != JUMP_DICE:
        raise RuleError(f"A jump's length takes {JUMP_DICE} dice.")
    return JUMP_HOURS_BASE + sum(check_face(f) for f in faces)


def size_diameter_km(size: str) -> int:
    """A world's diameter from its UWP size digit (0-9, A for 10). Size 0 is an asteroid or a
    belt, with no world-sized body to measure a limit from."""
    code = str(size).strip().upper()
    if len(code) != 1 or code not in "0123456789A":
        raise RuleError("size is a world's UWP size digit, 0 to 9 or A.")
    value = int(code, 16)
    if value == 0:
        raise RuleError("A size 0 world is an asteroid or a belt: it has no 100-diameter limit.")
    return value * KM_PER_SIZE


def limit_km(diameter_km: int) -> int:
    """How far out the 100-diameter limit lies, from the body's centre outwards."""
    if not 1 <= diameter_km <= DIAMETER_KM_MAX:
        raise RuleError(f"diameter_km is 1 to {DIAMETER_KM_MAX:,}.")
    return diameter_km * LIMIT_DIAMETERS


def transit_seconds(distance_km: float, thrust_g: int) -> int:
    """Accelerate to the midpoint, turn over, brake: 2 * sqrt(d / a), whole seconds."""
    if thrust_g < 1:
        raise RuleError("A ship needs at least 1G of thrust to make a transit.")
    if not 0 < distance_km <= DISTANCE_KM_MAX:
        raise RuleError(f"A transit is more than 0 and at most {DISTANCE_KM_MAX:,} km.")
    metres = distance_km * 1_000
    return math.ceil(2 * math.sqrt(metres / (thrust_g * METRES_PER_SECOND_SQUARED_PER_G)))


def to_km(distance: float, unit: str, *, diameter_km: int | None = None) -> float:
    """A distance the referee gives in km, AU, or a body's diameters, in km."""
    if isinstance(distance, bool) or not isinstance(distance, int | float) or distance <= 0:
        raise RuleError("distance is a number above 0.")
    if not distance <= DISTANCE_KM_MAX:
        # A bound before float(): an integer past a float's range raises OverflowError.
        raise RuleError(f"distance is at most {DISTANCE_KM_MAX:,}.")
    key = str(unit).strip().lower().rstrip("s")
    if key in ("km", "kilometre", "kilometer"):
        return float(distance)
    if key == "au":
        return float(distance) * KM_PER_AU
    if key == "diameter":
        if diameter_km is None:
            raise RuleError("Diameters of what? Give the world's size digit or diameter_km.")
        return float(distance) * limit_km(diameter_km) / LIMIT_DIAMETERS
    raise RuleError("unit is km, AU or diameters.")
