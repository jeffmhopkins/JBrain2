"""Space combat at ship scale: range bands and the Thrust to cross them, initiative, the attack's
modifiers, damage to the hull, and critical hits by location and Severity.

Core Rulebook, "Space Combat": a round is six minutes in three steps, maneuver, attack and
actions (p154); initiative is 2D plus the pilot's Pilot skill plus the ship's Thrust, and the
captain's Tactics (naval) Effect (p155); the Thrust to leave a range band, which may be spent
over several rounds (p155-156); the attack, 2D + Gunner + DEX DM against 8, with the range and
laser DMs (p156); damage less armor off the hull, critical hits by location and Severity, and
sustained damage (p158-159); evasive action, a point of Thrust for each attack dodged at DM
minus the pilot's skill (p160); a sensor lock's boon (p161); missile salvos, their flight and
impact (p161-162); point defense and sand (p160); boarding actions (p163). The model never
rolls: callers pass in dice or a check, and every function here only reads them.

Readings taken where the book leaves room or where this module had to fix a number:

- Range is kept between each other ship and the crew's own: a fight is told from their deck.
- A critical's one-off effects (Thrust lost, armor lost, a weapon hit, damage to the hull or
  the crew, the hull's own Severity rising) are those of the row its Severity reaches, landing
  as it does; its lasting effects (a DM on the pilot's or the sensor operator's checks, how far
  the sensors still see, the power plant's output) read the Severity it stands at now. A
  jury-rigged location (an Engineer check at DM minus its Severity) has none of its effects but
  the hull damage and what was destroyed, for 1D hours of fight rounds or until the fight
  ends.
- A ship whose sheet names no sensors has basic ones.
- The hull's Severity rising past 6 from a +1D stops at 6; only a hull already at 6 turns the
  rise into 6D more damage, as any location past Severity 6 does.
- A power plant critical cuts the plant's output cumulatively (90%, 80%, 30%, then none) for a
  ship whose Power is known; for one without, Severity 4 or more is kept as Thrust 0 alone and
  the referee rules what else it can still do.
- A missile salvo hit at Effect 0 deals its damage once: "multiplied by the Effect" read
  literally would make it a hit that does nothing. A Smart missile against a target whose TL
  nobody gave gets the trait's minimum, DM+1.
- The Boarding Actions table's "fighting continues" gives its DM+2 to the next roll only.
- A j-drive critical carries out of the fight on the ship sheet: Severity 1 is DM-2 on the
  engineer's jump check, 2 and up keeps the ship from jumping until it is repaired. A ship that
  jumps mid-fight leaves it.
"""

from __future__ import annotations

import math
import re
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
# A starship of under 100 tons is a small craft; one of more than 5,000 tons is a capital ship
# (p142, p226: a 5,000-ton hull is still a spacecraft), which decides the Pilot specialty its
# pilot rolls.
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
# The Thrust a ship spends to leave a band, nearer or further (p156).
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
    `progress` for the next round (p155); the caller nets Thrust the other way against it
    first (p156). A ship can close no nearer than Adjacent, and one that opens past Distant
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
    MARINE = "marine"


def station(text: str) -> Station:
    key = fold(str(text))
    aliases = {
        "sensor operator": "sensors",
        "sensor": "sensors",
        "gunnery": "gunner",
        "marines": "marine",
    }
    try:
        return Station(aliases.get(key, key))
    except ValueError:
        raise RuleError(f"A station is one of {', '.join(s.value for s in Station)}.") from None


def pilot_skill(tons: int | None) -> str:
    if tons is not None and tons < SMALL_CRAFT_TONS:
        return "pilot (small craft)"
    if tons is not None and tons > CAPITAL_TONS:
        return "pilot (capital ships)"
    return "pilot (spacecraft)"


# The rated sensor suites' DM on every sensor check.
SENSORS: Final = {"basic": -4, "civilian": -2, "military": 0, "improved": 1, "advanced": 2}


def sensors_dm(grade: str | None) -> int:
    # Every hull comes with basic sensors; a ship whose sheet names none has those.
    if grade is None:
        return SENSORS["basic"]
    key = grade_name(grade)
    if key not in SENSORS:
        raise RuleError(f"Sensors are {', '.join(SENSORS)}.")
    return SENSORS[key]


def grade_name(grade: str) -> str:
    """A sensor grade as a spacecraft entry writes it ("Civilian Grade (DM-2)"): "civilian"."""
    return fold(re.sub(r"\(.*\)", "", str(grade))).removesuffix(" grade").strip()


def initiative(
    faces: Sequence[int], pilot_dm: int, thrust: int, *, tactics_effect: int = 0
) -> Check:
    """2D plus the pilot's Pilot skill and the ship's Thrust, plus a captain's Tactics (naval)
    Effect (p155). The check's total is the initiative."""
    dms = [DM("Pilot", pilot_dm), DM("Thrust", thrust)]
    if tactics_effect:
        dms.append(DM("Tactics (naval)", tactics_effect))
    return read_check(faces, [x for x in dms if x.value], Difficulty.AVERAGE)


def evade_dm(pilot_level: int) -> DM | None:
    """Evasive action: a point of the target's unspent Thrust gives one attack DM minus its
    pilot's Pilot skill (p160); an unskilled pilot only wastes it."""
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
    linked: int = 0

    @property
    def raw(self) -> int:
        return max(0, self.rolled.total + self.effect + self.linked)


def hit(
    weapon_damage: str, faces: Sequence[int], attack: Check, armour: int, *, linked: int = 0
) -> Hit:
    """The hull points a hit takes: the weapon's dice plus the Effect and any linked weapons'
    bonus (p158), less armor."""
    if not attack.succeeded:
        raise RuleError("A missed attack deals no damage.")
    if armour < 0:
        raise RuleError("Armor is never negative.")
    rolled = d.read(weapon_damage, faces)
    points = max(0, rolled.total + attack.effect + linked - armour)
    return Hit(
        rolled,
        attack.effect,
        armour,
        points,
        attack.effect >= CRITICAL_EFFECT and points > 0,
        linked,
    )


def severity(points: int) -> int:
    return max(1, min(SEVERITY_MAX, math.ceil(points / 10)))


def sustained(full: int, before: int, after: int) -> int:
    """How many steps of 10% of the full hull, rounded up (p158), a hit crossed: each is a
    Severity 1 critical."""
    if full <= 0:
        return 0
    step = math.ceil(full / 10)

    def steps(now: int) -> int:
        return (full - min(full, max(0, now))) // step

    return max(0, steps(after) - steps(before))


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


# Each location's effect at Severity 1 to 6 (p159's Critical Hit Effects), in our own words.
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
        "Thrust 0, no power",
        "Thrust 0, no power, Hull Severity +1",
        "Thrust 0, no power, Hull Severity +1D",
    ),
    "fuel": (
        "fuel leaking, 1D tons an hour",
        "fuel leaking, 1D tons a round",
        "1D x 10% of the fuel lost",
        "fuel tank destroyed",
        "fuel tank destroyed, Hull Severity +1",
        "fuel tank destroyed, Hull Severity +1D",
    ),
    "weapon": (
        "a weapon fires with a bane",
        "a weapon disabled",
        "a weapon destroyed",
        "a weapon explodes, Hull Severity +1",
        "a weapon explodes, Hull Severity +1",
        "a weapon explodes, Hull Severity +1",
    ),
    "armour": (
        "armor -1",
        "armor -D3",
        "armor -1D",
        "armor -1D",
        "armor -2D, Hull Severity +1",
        "armor -2D, Hull Severity +1",
    ),
    "hull": tuple(f"{n}D more damage to the hull" for n in range(1, 7)),
    "m-drive": (
        "DM-1 on the pilot's checks",
        "DM-2 on the pilot's checks, Thrust -1",
        "DM-3 on the pilot's checks, Thrust -1",
        "DM-4 on the pilot's checks, Thrust -1",
        "Thrust 0",
        "Thrust 0, Hull Severity +1",
    ),
    "cargo": (
        "a tenth of the cargo destroyed",
        "1D x 10% of the cargo destroyed",
        "2D x 10% of the cargo destroyed",
        "all the cargo destroyed",
        "all the cargo destroyed, Hull Severity +1",
        "all the cargo destroyed, Hull Severity +1",
    ),
    "j-drive": (
        "DM-2 on jump checks",
        "jump drive disabled",
        "jump drive destroyed",
        "jump drive destroyed, Hull Severity +1",
        "jump drive destroyed, Hull Severity +1",
        "jump drive destroyed, Hull Severity +1",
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
    # How far the hull's own Severity rises with it: "1", "1D", or "" for not at all.
    hull_critical: str = ""


THRUST_ZERO: Final = -99


def _step(loc: str, sev: int) -> Step:
    text = EFFECTS[loc][sev - 1]
    hull_crit = "1D" if "Hull Severity +1D" in text else "1" if "Hull Severity +1" in text else ""
    if loc == "power plant":
        thrust = -1 if sev <= 3 else THRUST_ZERO
        return Step(loc, sev, text, thrust=thrust, hull_critical=hull_crit)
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
    """Jury-rigging a damaged system in the fight (p161): Engineer at DM minus its Severity."""
    return DM(f"Severity {sev}", -sev)


def repair_work_dm(rounds: int) -> DM | None:
    """DM+1 for each earlier round spent on the same critical (p161)."""
    return DM("rounds already worked", rounds) if rounds > 0 else None


# What a jury-rig can't bring back (p161): hull damage and what was destroyed. A location here
# is wholly that; one in `REPAIR_DESTROYED` is from that Severity on.
REPAIR_NEVER: Final = ("hull", "armour", "cargo")
REPAIR_DESTROYED: Final = {"j-drive": 3, "fuel": 4, "computer": 6}
# 1D hours of six-minute rounds.
REPAIR_HOUR_ROUNDS: Final = 60 // ROUND_MINUTES


def repairable(loc: str, sev: int) -> bool:
    if loc in REPAIR_NEVER:
        return False
    return sev < REPAIR_DESTROYED.get(loc, SEVERITY_MAX + 1)


# ---------- a ship's weapons ----------

WEAPON_NAME_MAX: Final = 60
WEAPONS_MAX: Final = 12
DAMAGE_TEXT_MAX: Final = 24
DAMAGE_MOD_MAX: Final = 20
MOUNTS: Final = ("turret", "barbette", "bay", "screen", "capital", "fixed")
# A fixed mount fires forward on small craft, by the pilot or a gunner alike (p157).
_GUNNER: Final = {"turret": "turret", "barbette": "turret", "screen": "screen", "fixed": "turret"}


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
    kind = _kind(raw.get("kind"), name)
    out: dict[str, Any] = {"name": name}
    count = _count(raw, name)
    if count > 1:
        out["count"] = count
    if kind == "sand":
        # A sandcaster deals no damage of its own (p158's "Special"): it only adds armor.
        out.update(damage="", range=ANY_RANGE, mount=_mount(raw), kind=kind)
        return out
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
    out.update(
        damage=str(expr),
        range=ANY_RANGE if kind == "missile" else weapon_range(str(raw.get("range") or "")),
        mount=_mount(raw),
    )
    if raw.get("kind"):
        out["kind"] = kind
    if raw.get("tl") is not None:
        out["tl"] = tech_level(raw["tl"], f"{name}'s tl")
    if raw.get("dm") is not None:
        value = d.whole(raw["dm"], f"{name}'s dm")
        if not -6 <= value <= 6:
            raise RuleError(f"{name}'s dm is -6 to +6.")
        out["dm"] = value
    return out


# A double or triple turret holds two or three weapons (p158).
TURRET_MAX: Final = 3


def _count(raw: Mapping[str, Any], name: str) -> int:
    if raw.get("count") in (None, ""):
        return 1
    count = d.whole(raw["count"], f"{name}'s count")
    if not 1 <= count <= TURRET_MAX:
        raise RuleError(f"{name}'s count is the weapons in one turret, 1 to {TURRET_MAX}.")
    if count > 1 and fold(str(raw.get("mount") or "turret")) != "turret":
        raise RuleError(f"Only a turret holds more than one weapon; {name} is not in one.")
    return count


def linked(gun: Mapping[str, Any]) -> int:
    """The weapons past the first in a double or triple turret, fired as one (p158)."""
    return max(0, int(gun.get("count") or 1) - 1)


def linked_damage(gun: Mapping[str, Any]) -> int:
    """+1 a damage die for each linked weapon past the first (p158): a triple pulse laser deals
    2D+4. Missiles fly one by one and get none."""
    if weapon_kind(gun) != "gun" or not gun.get("damage"):
        return 0
    return linked(gun) * d.parse(str(gun["damage"])).count


def point_defence_dm(gun: Mapping[str, Any]) -> DM | None:
    """A double laser turret gives DM+1 on point defense, a triple DM+2 (p160)."""
    extra = linked(gun)
    return DM(f"{gun['count']} linked lasers", extra) if extra else None


# A pack's spacecraft entry writes its weapons in words, as in these invented ones: "Three
# Double Turrets (Arc Projectors)", "Single Turret (Flare Pods)", "Fixed Mount (Ion Lance)".
_PACK_MOUNT: Final = re.compile(
    r"^(?:(?P<many>one|two|three|four|five|six|seven|eight|\d+)\s+)?"
    r"(?:(?P<size>single|double|triple)\s+turrets?|(?P<fixed>fixed\s+mounts?))"
    r"(?:\s*x\s*(?P<times>\d+))?(?:\s*\((?P<what>[^)]*)\))?\s*$"
)
_NUMBERS: Final = {
    w: i + 1 for i, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight"))
}
_SIZES: Final = {"single": 1, "double": 2, "triple": 3}


def pack_weapons(raw: Any, catalog: Mapping[str, Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """A pack spacecraft entry's weapons, each a string naming its mounts and what is in them,
    with each weapon's damage and range from the pack's own ship weapons in `catalog`. A mount
    with no weapons listed is passed over; a weapon the catalog doesn't hold is refused."""
    if not isinstance(raw, list):
        raise RuleError("A ship's weapons are a list.")
    if not all(isinstance(x, str) for x in raw):
        return weapons(raw)
    arms = {
        fold(str(e.get("name") or "")): e
        for e in (catalog or {}).values()
        if isinstance(e, Mapping) and fold(str(e.get("category") or "")) == "spacecraft"
    }
    out: list[dict[str, Any]] = []
    for text in raw:
        found = _PACK_MOUNT.match(fold(text))
        if not found:
            raise RuleError(f"{text!r} is not a mount this engine reads.")
        what = (found["what"] or "").strip()
        if not what or what.startswith("no weapon"):
            continue
        entry = arms.get(what) or arms.get(what.removesuffix("s"))
        if entry is None:
            raise RuleError(f"The pack has no ship weapon {what!r}.")
        many = found["many"] or found["times"] or "1"
        mounts = int(many) if many.isdigit() else _NUMBERS[many]
        size = 1 if found["fixed"] else _SIZES[str(found["size"])]
        label = str(entry["name"])
        for n in range(mounts):
            mount = "fixed" if found["fixed"] else "turret"
            name = label if size == 1 else f"{('', '', 'Double', 'Triple')[size]} {label}"
            if mounts > 1:
                name = f"{name} {n + 1}"
            out.append(
                weapon(
                    {
                        "name": name,
                        "damage": entry.get("damage"),
                        "range": entry.get("range"),
                        "mount": mount,
                        "count": size,
                    }
                )
            )
    if len(out) > WEAPONS_MAX:
        raise RuleError(f"A ship has at most {WEAPONS_MAX} weapons here; group the rest.")
    return out


def _mount(raw: Mapping[str, Any]) -> str:
    mount = fold(str(raw.get("mount") or "turret"))
    if mount not in MOUNTS:
        raise RuleError(f"A weapon's mount is one of {', '.join(MOUNTS)}.")
    return mount


TL_MAX: Final = 20


def tech_level(value: Any, label: str) -> int:
    level = d.whole(value, label)
    if not 0 <= level <= TL_MAX:
        raise RuleError(f"{label} is a tech level 0 to {TL_MAX}.")
    return level


KINDS: Final = ("gun", "missile", "sand")


def _kind(given: Any, name: str) -> str:
    if given:
        key = fold(str(given))
        if key not in KINDS:
            raise RuleError(f"A weapon's kind is one of {', '.join(KINDS)}.")
        return key
    return weapon_kind({"name": name})


def weapon_kind(gun: Mapping[str, Any]) -> str:
    """A missile rack launches salvos and a sandcaster only defends (p157); the rest fire.
    A weapon's entry may say which; otherwise its name does."""
    if gun.get("kind") in KINDS:
        return str(gun["kind"])
    name = fold(str(gun.get("name") or ""))
    if "missile" in name or "torpedo" in name:
        return "missile"
    if re.search(r"\bsand", name):
        return "sand"
    return "gun"


def is_laser(gun: Mapping[str, Any]) -> bool:
    return weapon_kind(gun) == "gun" and "laser" in fold(str(gun.get("name") or ""))


# What a turret holds before it must be reloaded (p157): 12 missiles, 20 sand canisters.
MAGAZINE: Final = {"missile": 12, "sand": 20}


# The attack DM each kind of laser brings (p156): a beam tracks its target, a pulse less so.
WEAPON_DM: Final = {"beam laser": 4, "pulse laser": 2}


def weapon_dm(gun: Mapping[str, Any]) -> DM | None:
    """A weapon's own attack DM: the one its entry gives, else the book's for its kind."""
    if gun.get("dm") is not None:
        value = int(gun["dm"])
    else:
        name = fold(str(gun.get("name") or ""))
        value = next((v for k, v in WEAPON_DM.items() if k in name), 0)
    return DM(str(gun.get("name") or "weapon"), value) if value else None


def weapons(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise RuleError("A ship's weapons are a list.")
    if len(raw) > WEAPONS_MAX:
        raise RuleError(f"A ship has at most {WEAPONS_MAX} weapons here; group the rest.")
    return [weapon(w) for w in raw]


# ---------- missiles (p161-162) ----------

# Rounds from launch to impact by the band the salvo was launched at: Medium or nearer strikes
# in the same attack step.
FLIGHT: Final = {Band.LONG: 1, Band.VERY_LONG: 4, Band.DISTANT: 10}
# A missile that has not reached its target in 10 rounds runs out of fuel and goes inert.
MISSILE_FUEL_ROUNDS: Final = 10
MISSILE_TL: Final = 7
SMART_MIN: Final = 1
SMART_MAX: Final = 6
DISTANT_LAUNCH_DM: Final = -6
# Electronic warfare against a salvo is Difficult (p162); point defense and sand are Average.
JAM_MISSILES: Final = Difficulty.DIFFICULT


def flight(at: Band) -> int:
    return FLIGHT.get(at, 0)


def keeps_smart(at: Band) -> bool:
    """A missile launched at Adjacent or Close has no time to lock on and loses Smart."""
    return BANDS.index(at) > BANDS.index(Band.CLOSE)


def smart_dm(missile_tl: int | None, target_tl: int | None) -> int:
    """Smart (p75): the missile's TL less the target's, kept to +1 to +6. A target whose TL
    nobody gave reads as the minimum."""
    if missile_tl is None or target_tl is None:
        return SMART_MIN
    return max(SMART_MIN, min(SMART_MAX, missile_tl - target_tl))


def salvo_dms(missiles: int, *, smart: int, distant: bool) -> list[DM]:
    """A salvo's attack DMs (p162): +1 a missile left in it instead of any Gunner skill, its
    Smart DM, and -6 for one launched at Distant."""
    if missiles < 1:
        raise RuleError("A salvo with no missiles left makes no attack.")
    out = [DM(f"{missiles} missile{'s' if missiles != 1 else ''}", missiles)]
    if smart:
        out.append(DM("Smart", smart))
    if distant:
        out.append(DM("launched at Distant", DISTANT_LAUNCH_DM))
    return out


def salvo_hit(damage: str, faces: Sequence[int], attack: Check, armour: int) -> Hit:
    """A salvo's impact (p162): one missile's damage less armor, multiplied by the attack's
    Effect rather than adding it. A hit at Effect 0 counts once, as a hit that did nothing
    would not be a hit."""
    if not attack.succeeded:
        raise RuleError("A missed salvo deals no damage.")
    if armour < 0:
        raise RuleError("Armor is never negative.")
    rolled = d.read(damage, faces)
    points = max(0, rolled.total - armour) * max(1, attack.effect)
    return Hit(
        rolled, attack.effect, armour, points, attack.effect >= CRITICAL_EFFECT and points > 0
    )


# ---------- boarding (p163) ----------

# Each side's 2D gets these for what it has over the other.
BOARDING_DMS: Final = {
    "armour": ("superior armor", 1),
    "weapons": ("superior weaponry", 1),
    "tactics": ("superior skills and tactics", 2),
    "numbers": ("superior numbers", 1),
    "vastly outnumbers": ("vastly superior numbers", 3),
}
NO_MARINES_DM: Final = -2
# Sand thrown at boarders as they cross: each takes this, at personal scale (p160).
SAND_BOARDERS: Final = "8D"
COUNTER_BOARDING_DM: Final = 4
FIGHTING_ON_DM: Final = 2


def boarding_dms(edges: Sequence[str]) -> list[DM]:
    out = []
    for raw in edges:
        key = fold(str(raw)).replace("armor", "armour").replace("weaponry", "weapons")
        key = {"skills": "tactics", "vastly superior numbers": "vastly outnumbers"}.get(key, key)
        if key in ("no marines", "no marines on duty"):
            label, value = "no marines on duty", NO_MARINES_DM
        elif key not in BOARDING_DMS:
            raise RuleError(f"A boarding edge is one of {', '.join(BOARDING_DMS)}, or no marines.")
        else:
            label, value = BOARDING_DMS[key]
        if all(x.source != label for x in out):
            out.append(DM(label, value))
    return out


@dataclass(frozen=True)
class Boarded:
    """A row of the Boarding Actions table, read from the attacker's total less the
    defender's."""

    margin: int
    outcome: str  # "routed", "repelled", "fighting", "taking", "taken"
    text: str
    hull_dice: str = ""  # damage the boarded ship takes
    again: str = ""  # dice for the rounds until it is resolved again
    dm_side: str = ""  # who gains DM+2 on that next roll: "attacker" or "defender"


def boarding(margin: int) -> Boarded:
    if margin <= -7:
        return Boarded(
            margin,
            "routed",
            "The attackers are defeated; the defenders may board back at DM+4.",
        )
    if margin <= -4:
        return Boarded(
            margin, "repelled", "The boarding is beaten back; the attackers retreat or are lost."
        )
    if margin <= -1:
        return Boarded(
            margin,
            "fighting",
            "Fighting goes on, the defenders gaining ground.",
            hull_dice="2D",
            again="1D",
            dm_side="defender",
        )
    if margin == 0:
        return Boarded(margin, "fighting", "Fighting goes on.", again="1D")
    if margin <= 3:
        return Boarded(
            margin,
            "fighting",
            "Fighting goes on, the attackers gaining ground.",
            hull_dice="2D",
            again="1D",
            dm_side="attacker",
        )
    if margin <= 6:
        return Boarded(
            margin,
            "taking",
            "The boarders win through; the ship is theirs after 2D rounds of pacification.",
            hull_dice="1D",
            again="2D",
        )
    return Boarded(margin, "taken", "The boarders storm the ship and take it at once.")


# ---------- dogfights (p162-163) ----------

# Docking is a Routine (6+) Pilot check (p143); p156's combat docking names no other.
DOCK: Final = Difficulty.ROUTINE
DOGFIGHT_WIN_DM: Final = 2
# A ship of 100 tons or more is no knife-fighter: DM-6 on every attack it makes in a dogfight.
DOGFIGHT_BIG_DM: Final = -6


def dogfight_dms(tons: int | None, *, others: int = 0, thrust: int = 0, lead: int = 0) -> list[DM]:
    """A pilot's DMs on the opposed Pilot check that opens each dogfight round: -1 at 50 tons,
    -2 at 100 and -1 more each 100 past it; -1 for each enemy past the first in the dogfight;
    +1 for each point of Thrust put into it; and the last round's winner's margin."""
    out: list[DM] = []
    if tons is not None and tons >= SMALL_CRAFT_TONS:
        out.append(DM(f"{tons} tons", -2 - (tons - SMALL_CRAFT_TONS) // 100))
    elif tons is not None and tons >= 50:
        out.append(DM(f"{tons} tons", -1))
    if others > 0:
        out.append(DM("more enemies in the dogfight", -others))
    if thrust > 0:
        out.append(DM("Thrust into the dogfight", thrust))
    if lead > 0:
        out.append(DM("won the last round", lead))
    return out


def big_ship(tons: int | None) -> bool:
    return tons is not None and tons >= SMALL_CRAFT_TONS


# ---------- the engineer and the captain (p160-161) ----------

OVERLOAD: Final = Difficulty.DIFFICULT
OVERLOAD_REPEAT_DM: Final = -2
# A failed overload at Effect -6 or worse is a Severity 1 critical to what was overloaded.
OVERLOAD_BREAKS: Final = -6
OVERLOADS: Final = {"overload_drive": "m-drive", "overload_plant": "power plant"}


def overload_dm(tries: int) -> DM | None:
    """Each overload after the first takes a cumulative DM-2 until the system is maintained."""
    return DM("overloaded before", OVERLOAD_REPEAT_DM * tries) if tries > 0 else None


# ---------- power (p143-144) ----------

# What each weapon draws (p144's Weapons and Systems): a laser 4, a particle beam 8, a missile
# rack or sandcaster nothing; each turret 1 more.
WEAPON_POWER: Final = {"particle beam": 8, "laser": 4}
TURRET_POWER: Final = 1
# A power plant critical's lasting cut to the plant's output, by the Severity it stands at.
# p159's effects are cumulative, as the engine takes Thrust -1 at each step: a tenth at 1,
# another at 2, half more at 3 (30% left), nothing from 4.
POWER_LEFT: Final = {0: 1.0, 1: 0.9, 2: 0.8, 3: 0.3}
OVERLOAD_POWER: Final = 1.1


def basic_power(tons: int) -> int:
    """Life support, gravity, heat and light: 20% of the hull's tonnage."""
    return -(-tons // 5)


def drive_power(tons: int, rating: int) -> int:
    """A drive's draw: 10% of the hull's tonnage times its rating (Thrust, or jump number)."""
    return -(-tons * rating // 10)


def thrust_power(tons: int) -> int:
    """The Power each point of Thrust takes."""
    return max(1, -(-tons // 10))


def weapon_power(gun: Mapping[str, Any]) -> int:
    """Each weapon in a turret draws its own, and the turret 1 more."""
    name = fold(str(gun.get("name") or ""))
    draw = next((v for k, v in WEAPON_POWER.items() if k in name), 0) * int(gun.get("count") or 1)
    return draw + (TURRET_POWER if gun.get("mount", "turret") == "turret" else 0)


def power_now(power: int, plant_severity: int, *, overloaded: bool = False) -> int:
    """The Power a plant gives as its critical stands, and +10% on an overloaded round."""
    left = POWER_LEFT.get(plant_severity, 0.0)
    return math.floor(power * left * (OVERLOAD_POWER if overloaded else 1.0))
