"""Space combat at ship scale: range bands and the Thrust to cross them, initiative, the attack's
modifiers, damage to the hull, and critical hits by location and severity.

Core Rulebook (2022) "Space Combat": a round is six minutes in three steps (manoeuvre, attack,
actions); initiative is 2D plus the pilot's Pilot skill plus the ship's Thrust, and a captain's
Tactics (naval) Effect (p165); the Thrust to leave a range band, which may be spent over several
rounds (p166); weapon ranges (p167); evasive action, one point of Thrust for each attack dodged
at DM minus the pilot's skill (p171). The model never rolls: callers pass in dice or a check,
and every function here only reads them.

Readings taken where the book leaves room or where this module had to fix a number:

- Range is kept between each other ship and the crew's own: a fight is told from their deck.
- Damage is the weapon's dice plus the attack's Effect, less armour, as in personal combat.
- A hit that does damage with Effect 6+ is a critical hit, of Severity the damage over ten
  rounded up, at least 1. A location hit again at no more than its Severity rises by one, and
  past 6 it becomes 6D more damage to the hull. Every tenth of the hull lost is a Severity 1
  critical at a random location, as sustained damage.
- A critical's one-off effects (Thrust lost, armour lost, a weapon destroyed, damage to the
  hull or the crew) are those of the row its Severity reaches, landing as it does; its lasting
  effects (a DM on the
  pilot's or the sensor operator's checks, how far the sensors still see) read the Severity it
  stands at now. A jury-rigged location (a Mechanic check at DM minus its Severity) has no
  lasting effects until the fight ends.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import dice as d
from jbrain.rpg.traveller.checks import DM, Check, Difficulty
from jbrain.rpg.traveller.checks import check as read_check
from jbrain.rpg.traveller.skills import fold

ROUND_MINUTES: Final = 6
CRITICAL_EFFECT: Final = 6
SEVERITY_MAX: Final = 6
# A starship of under 100 tons is a small craft; 5,000 tons or more is a capital ship (p142's
# hull sizes), which decides the Pilot speciality its pilot rolls.
SMALL_CRAFT_TONS: Final = 100
CAPITAL_TONS: Final = 5000


# ---------- range ----------


class Band(StrEnum):
    ADJACENT = "adjacent"
    CLOSE = "close"
    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"
    VERY_LONG = "very long"
    DISTANT = "distant"


BANDS: Final = tuple(Band)
# The Thrust a ship spends to leave a band, nearer or further (p166).
THRUST_TO_MOVE: Final = {
    Band.ADJACENT: 1,
    Band.CLOSE: 1,
    Band.SHORT: 2,
    Band.MEDIUM: 5,
    Band.LONG: 10,
    Band.VERY_LONG: 25,
    Band.DISTANT: 50,
}
RANGE_DM: Final = {Band.SHORT: 1, Band.LONG: -2, Band.VERY_LONG: -4, Band.DISTANT: -6}
DISTANCE: Final = {
    Band.ADJACENT: "under 1 km",
    Band.CLOSE: "1-10 km",
    Band.SHORT: "11-1,250 km",
    Band.MEDIUM: "1,251-10,000 km",
    Band.LONG: "10,001-25,000 km",
    Band.VERY_LONG: "25,001-50,000 km",
    Band.DISTANT: "over 50,000 km",
}
# A missile rack's range is "special": it reaches a target at any band.
ANY_RANGE: Final = "any"


def band(text: str | Band) -> Band:
    key = fold(str(text)).replace("_", " ").replace("-", " ")
    try:
        return Band(" ".join(key.split()))
    except ValueError:
        raise RuleError(f"A range band is one of {', '.join(b.value for b in Band)}.") from None


def weapon_range(text: str) -> str:
    """A ship weapon's longest band, or "any" for a missile's."""
    if fold(str(text)) in (ANY_RANGE, "special"):
        return ANY_RANGE
    return band(text).value


def in_reach(reach: str, at: Band) -> bool:
    return reach == ANY_RANGE or BANDS.index(at) <= BANDS.index(band(reach))


def range_dm(at: Band) -> DM | None:
    mod = RANGE_DM.get(at)
    return DM(f"{at.value} range", mod) if mod else None


@dataclass(frozen=True)
class Moved:
    band: Band
    progress: int
    crossed: int
    # Opened past Distant: the ship has broken away and is out of the fight.
    escaped: bool = False


def move(at: Band, progress: int, thrust: int, *, closer: bool) -> Moved:
    """Spend `thrust` toward the next band in or out. Thrust short of a whole band is kept as
    `progress` for the next round (p166); turning back loses it, which the caller does by
    passing 0. A ship can close no nearer than Adjacent, and one that opens past Distant
    escapes."""
    thrust = d.whole(thrust, "Thrust")
    progress = d.whole(progress, "Progress")
    if thrust < 0 or progress < 0:
        raise RuleError("Thrust spent is never negative.")
    left, crossed = progress + thrust, 0
    while True:
        need = THRUST_TO_MOVE[at]
        i = BANDS.index(at)
        if closer and i == 0:
            return Moved(at, 0, crossed)
        if left < need:
            return Moved(at, left, crossed)
        left -= need
        crossed += 1
        if not closer and at is Band.DISTANT:
            return Moved(at, 0, crossed, escaped=True)
        at = BANDS[i - 1] if closer else BANDS[i + 1]


# ---------- the crew at their stations ----------


class Station(StrEnum):
    CAPTAIN = "captain"
    PILOT = "pilot"
    GUNNER = "gunner"
    ENGINEER = "engineer"
    SENSORS = "sensors"


def station(text: str) -> Station:
    key = fold(str(text))
    aliases = {"sensor operator": "sensors", "sensor": "sensors", "gunnery": "gunner"}
    try:
        return Station(aliases.get(key, key))
    except ValueError:
        raise RuleError(f"A station is one of {', '.join(s.value for s in Station)}.") from None


def pilot_skill(tons: int | None) -> str:
    if tons is not None and tons < SMALL_CRAFT_TONS:
        return "pilot (small craft)"
    if tons is not None and tons >= CAPITAL_TONS:
        return "pilot (capital ships)"
    return "pilot (spacecraft)"


# The rated sensor suites' DM on every sensor check.
SENSORS: Final = {"basic": -4, "civilian": -2, "military": 0, "improved": 1, "advanced": 2}


def sensors_dm(grade: str | None) -> int:
    # Every hull comes with basic sensors; a ship whose sheet names none has those.
    if grade is None:
        return SENSORS["basic"]
    key = fold(grade).removesuffix(" grade")
    if key not in SENSORS:
        raise RuleError(f"Sensors are {', '.join(SENSORS)}.")
    return SENSORS[key]


def initiative(
    faces: Sequence[int], pilot_dm: int, thrust: int, *, tactics_effect: int = 0
) -> Check:
    """2D plus the pilot's Pilot skill and the ship's Thrust, plus a captain's Tactics (naval)
    Effect (p165). The check's total is the initiative."""
    dms = [DM("Pilot", pilot_dm), DM("Thrust", thrust)]
    if tactics_effect:
        dms.append(DM("Tactics (naval)", tactics_effect))
    return read_check(faces, [x for x in dms if x.value], Difficulty.AVERAGE)


def evade_dm(pilot_level: int) -> DM | None:
    """Evasive action: a point of the target's unspent Thrust gives one attack DM minus its
    pilot's Pilot skill (p171); an unskilled pilot only wastes it."""
    level = max(0, pilot_level)
    return DM("target evading", -level) if level else None


# ---------- damage ----------


@dataclass(frozen=True)
class Hit:
    rolled: d.Rolled
    effect: int
    armour: int
    points: int
    critical: bool

    @property
    def raw(self) -> int:
        return max(0, self.rolled.total + self.effect)


def hit(weapon_damage: str, faces: Sequence[int], attack: Check, armour: int) -> Hit:
    """The hull points a hit takes: the weapon's dice plus the Effect, less armour."""
    if not attack.succeeded:
        raise RuleError("A missed attack deals no damage.")
    if armour < 0:
        raise RuleError("Armour is never negative.")
    rolled = d.read(weapon_damage, faces)
    points = max(0, rolled.total + attack.effect - armour)
    return Hit(
        rolled, attack.effect, armour, points, attack.effect >= CRITICAL_EFFECT and points > 0
    )


def severity(points: int) -> int:
    return max(1, min(SEVERITY_MAX, math.ceil(points / 10)))


def sustained(full: int, before: int, after: int) -> int:
    """How many tenths of the full hull a hit crossed: each is a Severity 1 critical."""
    if full <= 0:
        return 0

    def tenths(now: int) -> int:
        return (full - min(full, max(0, now))) * 10 // full

    return max(0, tenths(after) - tenths(before))


# ---------- critical hits ----------


# 2D, rolled for the location a critical hit strikes.
LOCATIONS: Final = {
    2: "sensors",
    3: "power plant",
    4: "fuel",
    5: "weapon",
    6: "armour",
    7: "hull",
    8: "m-drive",
    9: "cargo",
    10: "j-drive",
    11: "crew",
    12: "computer",
}


def location_named(text: str) -> str | None:
    """A location as a model or a player writes it ("M-Drive", "power_plant"), or None."""
    key = fold(str(text))
    return next((loc for loc in LOCATIONS.values() if fold(loc) == key), None)


def location(faces: Sequence[int]) -> str:
    if len(faces) != 2:
        raise RuleError("A critical's location is rolled on 2D.")
    return LOCATIONS[sum(d.check_face(f) for f in faces)]


# Each location's effect at Severity 1 to 6, in the referee's and the players' words.
EFFECTS: Final[dict[str, tuple[str, ...]]] = {
    "sensors": (
        "DM-2 on all sensor checks",
        "sensors blind beyond Medium",
        "sensors blind beyond Short",
        "sensors blind beyond Close",
        "sensors blind beyond Adjacent",
        "sensors out",
    ),
    "power plant": (
        "Thrust -1, power down a tenth",
        "Thrust -1, power down a tenth",
        "Thrust -1, power halved",
        "Thrust -1, no power",
        "no power; the hull takes a critical",
        "no power; the hull takes a critical",
    ),
    "fuel": (
        "fuel leaking, 1D tons an hour",
        "fuel leaking, 1D tons a round",
        "1D x 10% of the fuel lost",
        "fuel tank destroyed",
        "fuel tank destroyed; the hull takes a critical",
        "fuel tank destroyed; the hull takes a critical",
    ),
    "weapon": (
        "a weapon fires with a bane",
        "a weapon disabled",
        "a weapon destroyed",
        "a weapon explodes; the hull takes a critical",
        "a weapon explodes; the hull takes a critical",
        "a weapon explodes; the hull takes a critical",
    ),
    "armour": (
        "armour -1",
        "armour -D3",
        "armour -1D",
        "armour -1D",
        "armour -2D; the hull takes a critical",
        "armour -2D; the hull takes a critical",
    ),
    "hull": tuple(f"{n}D more damage to the hull" for n in range(1, 7)),
    "m-drive": (
        "DM-1 on the pilot's checks",
        "DM-2 on the pilot's checks, Thrust -1",
        "DM-3 on the pilot's checks, Thrust -1",
        "DM-4 on the pilot's checks, Thrust -1",
        "Thrust 0",
        "Thrust 0; the hull takes a critical",
    ),
    "cargo": (
        "a tenth of the cargo destroyed",
        "1D x 10% of the cargo destroyed",
        "2D x 10% of the cargo destroyed",
        "all the cargo destroyed",
        "all the cargo destroyed; the hull takes a critical",
        "all the cargo destroyed; the hull takes a critical",
    ),
    "j-drive": (
        "DM-2 on jump checks",
        "jump drive disabled",
        "jump drive destroyed",
        "jump drive destroyed; the hull takes a critical",
        "jump drive destroyed; the hull takes a critical",
        "jump drive destroyed; the hull takes a critical",
    ),
    "crew": (
        "a random crew member takes 1D damage",
        "life support fails within 1D hours",
        "1D crew take 2D damage each",
        "life support fails within 1D rounds",
        "all the crew take 3D damage",
        "life support fails",
    ),
    "computer": (
        "DM-2 on checks that use the computer",
        "computer rating -1",
        "computer rating -1",
        "computer rating -1",
        "computer disabled",
        "computer destroyed",
    ),
}


@dataclass(frozen=True)
class Step:
    """One row a critical's Severity rose through, and what it does once, as it lands."""

    location: str
    severity: int
    text: str
    thrust: int = 0  # Thrust lost; THRUST_ZERO for none left
    armour_lost: int = 0
    armour_dice: str = ""
    hull_dice: str = ""
    crew_dice: str = ""
    crew_hit: str = ""  # "one", "1D" or "all" of the crew
    weapon: str = ""  # "bane", "disabled" or "destroyed"
    fuel: str = ""  # "tenths" (1D x 10% lost) or "all"
    hull_critical: bool = False


THRUST_ZERO: Final = -99


def _step(loc: str, sev: int) -> Step:
    text = EFFECTS[loc][sev - 1]
    hull_crit = "the hull takes a critical" in text
    if loc == "power plant":
        return Step(loc, sev, text, thrust=-1 if sev <= 4 else 0, hull_critical=hull_crit)
    if loc == "m-drive":
        thrust = {2: -1, 3: -1, 4: -1, 5: THRUST_ZERO, 6: THRUST_ZERO}.get(sev, 0)
        return Step(loc, sev, text, thrust=thrust, hull_critical=hull_crit)
    if loc == "armour":
        if sev == 1:
            return Step(loc, sev, text, armour_lost=1)
        dice = {2: "D3", 3: "1D", 4: "1D", 5: "2D", 6: "2D"}[sev]
        return Step(loc, sev, text, armour_dice=dice, hull_critical=hull_crit)
    if loc == "hull":
        return Step(loc, sev, text, hull_dice=f"{sev}D")
    if loc == "weapon":
        what = {1: "bane", 2: "disabled"}.get(sev, "destroyed")
        return Step(loc, sev, text, weapon=what, hull_critical=hull_crit)
    if loc == "fuel":
        what = {3: "tenths"}.get(sev, "all" if sev >= 4 else "")
        return Step(loc, sev, text, fuel=what, hull_critical=hull_crit)
    if loc == "crew":
        hurt = {1: ("one", "1D"), 3: ("1D", "2D"), 5: ("all", "3D")}.get(sev)
        if hurt:
            return Step(loc, sev, text, crew_hit=hurt[0], crew_dice=hurt[1])
        return Step(loc, sev, text)
    return Step(loc, sev, text, hull_critical=hull_crit)


@dataclass(frozen=True)
class Critical:
    location: str
    severity: int
    steps: tuple[Step, ...]  # the row reached, or none past 6
    # Past Severity 6 a location can take no more: the blow goes into the hull as 6D.
    overflow: bool = False


def critical(crits: Mapping[str, Any], loc: str, sev: int) -> Critical:
    """The Severity `loc` rises to, and its row. A hit no worse than the Severity already there
    raises it by one."""
    if loc not in EFFECTS:
        raise RuleError(f"{loc!r} is not a critical-hit location.")
    if not 1 <= sev <= SEVERITY_MAX:
        raise RuleError("A critical's Severity is 1 to 6.")
    have = held(crits, loc)
    new = sev if sev > have else have + 1
    if new > SEVERITY_MAX:
        return Critical(loc, SEVERITY_MAX, (), overflow=True)
    return Critical(loc, new, (_step(loc, new),))


def held(crits: Mapping[str, Any], loc: str) -> int:
    """A location's Severity as a saved game holds it, kept to 0 to 6."""
    got = crits.get(loc, 0)
    if isinstance(got, bool) or not isinstance(got, int):
        return 0
    return max(0, min(SEVERITY_MAX, got))


def pilot_dm(crits: Mapping[str, Any], repaired: Sequence[str] = ()) -> DM | None:
    sev = 0 if "m-drive" in repaired else min(4, held(crits, "m-drive"))
    return DM("damaged M-drive", -sev) if sev else None


def sensor_dm(crits: Mapping[str, Any], repaired: Sequence[str] = ()) -> DM | None:
    hurt = held(crits, "sensors") and "sensors" not in repaired
    return DM("damaged sensors", -2) if hurt else None


def sensor_reach(crits: Mapping[str, Any], repaired: Sequence[str] = ()) -> Band | None:
    """The furthest band the sensors still see, or None when they are out."""
    sev = 0 if "sensors" in repaired else held(crits, "sensors")
    if sev >= SEVERITY_MAX:
        return None
    caps = {2: Band.MEDIUM, 3: Band.SHORT, 4: Band.CLOSE, 5: Band.ADJACENT}
    return caps.get(sev, Band.DISTANT)


def repair_dm(sev: int) -> DM:
    """Jury-rigging a damaged system in the fight: Mechanic at DM minus its Severity."""
    return DM(f"Severity {sev}", -sev)


# ---------- a ship's weapons ----------

WEAPON_NAME_MAX: Final = 60
WEAPONS_MAX: Final = 12
DAMAGE_TEXT_MAX: Final = 24
DAMAGE_MOD_MAX: Final = 20
MOUNTS: Final = ("turret", "barbette", "bay", "screen", "capital")
_GUNNER: Final = {"turret": "turret", "barbette": "turret", "screen": "screen"}


def gunner_skill(mount: str) -> str:
    return f"gunner ({_GUNNER.get(mount, 'capital')})"


def weapon(raw: Any) -> dict[str, Any]:
    """A ship weapon as a setting, a pack or the referee gives it: a name, its damage dice and
    its longest band (`any` for a missile), and the mount it sits in (default a turret)."""
    if not isinstance(raw, Mapping):
        raise RuleError("A ship weapon is {name, damage, range, mount}.")
    # Read back into every later prompt from the ship sheet: one line that can't open a tag.
    name = " ".join(str(raw.get("name") or "").split())[:WEAPON_NAME_MAX]
    name = name.replace("<", "‹").replace(">", "›")
    if not name:
        raise RuleError("A ship weapon needs a name.")
    dmg = str(raw.get("damage") or "").strip()[:DAMAGE_TEXT_MAX]
    try:
        expr = d.parse(dmg)
    except RuleError:
        raise RuleError(f"{name}'s damage is dice such as 2D or 4D.") from None
    if (
        expr.multiplier != 1
        or expr.d66
        or expr.destructive
        or expr.count > 10
        or abs(expr.modifier) > DAMAGE_MOD_MAX
    ):
        raise RuleError(f"{name}'s damage is up to 10D{DAMAGE_MOD_MAX:+d}, with no multiplier.")
    mount = fold(str(raw.get("mount") or "turret"))
    if mount not in MOUNTS:
        raise RuleError(f"A weapon's mount is one of {', '.join(MOUNTS)}.")
    return {
        "name": name,
        "damage": str(expr),
        "range": weapon_range(str(raw.get("range") or "")),
        "mount": mount,
    }


def weapons(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise RuleError("A ship's weapons are a list.")
    if len(raw) > WEAPONS_MAX:
        raise RuleError(f"A ship has at most {WEAPONS_MAX} weapons here; group the rest.")
    return [weapon(w) for w in raw]
