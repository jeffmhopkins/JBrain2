"""Personal combat: initiative, the attack's modifiers, range, damage, armour and its effect on
the body.

Core Rulebook p70 for initiative and the round; p71 for attacks and the common modifiers;
p72 for reactions; p73 for close combat and range; p74 for damage, armour, cover and
destructive weapons; p75 for grappling, dual weapons and weapon traits; p79 for the
encounter range bands. The model never rolls: callers pass in dice or a check, and every
function here only reads them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import dice as d
from jbrain.rpg.traveller.characteristics import Characteristics, dm, name
from jbrain.rpg.traveller.checks import DM, Check
from jbrain.rpg.traveller.dice import whole
from jbrain.rpg.traveller.skills import fold

ROUND_SECONDS: Final = 6
MOVEMENT_M: Final = 6
SQUARE_M: Final = 1.5
CLOSE_COMBAT_M: Final = 2
AMBUSH_DM: Final = 6
AIM_MAX: Final = 6
DUAL_WEAPONS_DM: Final = -2
COVER_DM: Final = -2
PRONE_DM: Final = -1
DIVE_DM: Final = -2
BREAK_AWAY_DM: Final = 2
REACTION_DM: Final = -1
# Beyond this many meters, under the stress of a fight, every shot is at extreme range unless
# the weapon has a scope and the shooter aimed; out of a fight the referee may allow 300 (p73).
NO_SCOPE_LIMIT_M: Final = 100
NO_STRESS_LIMIT_M: Final = 300
# p74: armor each kind of cover adds, the referee judging others by these.
COVER_ARMOUR: Final = {
    "vegetation": 2,
    "tree trunk": 6,
    "stone wall": 8,
    "civilian vehicle": 10,
    "armored vehicle": 15,
    "fortifications": 20,
}


# ---------- initiative ----------


def initiative_dms(*, ambush: str | None = None, tactics_effect: int = 0) -> tuple[DM, ...]:
    """DMs on a side's initiative check: +6 for the side springing an ambush and -6 for the side
    caught, first round only, and the Effect of one Tactics check for the whole side (p70)."""
    dms = []
    if ambush == "ambusher":
        dms.append(DM("ambush", AMBUSH_DM))
    elif ambush == "ambushed":
        dms.append(DM("ambushed", -AMBUSH_DM))
    elif ambush is not None:
        raise RuleError("Ambush is 'ambusher' or 'ambushed'.")
    if tactics_effect:
        dms.append(DM("Tactics", tactics_effect))
    return tuple(dms)


@dataclass(frozen=True)
class Combatant:
    id: str
    initiative: int
    dex: int


def turn_order(combatants: Iterable[Combatant]) -> list[list[str]]:
    """Highest initiative acts first, ties to the higher DEX; still tied, they act together.
    Initiative is the Effect of the opening DEX or INT check and holds for the whole fight."""
    groups: dict[tuple[int, int], list[str]] = {}
    for c in combatants:
        groups.setdefault((c.initiative, c.dex), []).append(c.id)
    return [groups[k] for k in sorted(groups, reverse=True)]


# ---------- range ----------


class Range(StrEnum):
    CLOSE_COMBAT = "close combat"
    SHORT = "short"
    NORMAL = "normal"
    LONG = "long"
    EXTREME = "extreme"
    OUT_OF_RANGE = "out of range"


RANGE_DM: Final = {Range.SHORT: 1, Range.LONG: -2, Range.EXTREME: -4}


def range_dm(band: Range | str) -> DM | None:
    """The attack DM for a range band (p71, p73); a target out of range cannot be attacked."""
    try:
        band = Range(fold(str(band)))
    except ValueError:
        raise RuleError(f"Range is one of {', '.join(r.value for r in Range)}.") from None
    if band is Range.OUT_OF_RANGE:
        raise RuleError("The target is out of range.")
    mod = RANGE_DM.get(band)
    return DM(f"{band.value} range", mod) if mod else None


def weapon_range(
    weapon_m: int | None,
    distance_m: float,
    *,
    scope: bool = False,
    aimed: bool = False,
    under_stress: bool = True,
) -> Range:
    """Where a target sits for a weapon whose range is `weapon_m` (None for a melee weapon)."""
    if distance_m < 0:
        raise RuleError("A distance is never negative.")
    if weapon_m is None:
        return Range.CLOSE_COMBAT if distance_m <= CLOSE_COMBAT_M else Range.OUT_OF_RANGE
    if weapon_m <= 0:
        raise RuleError("A ranged weapon's range is above 0 meters.")
    # p73 bounds Long and Extreme as "less than" twice and four times the Range, so a target at
    # exactly twice is Extreme and one at exactly four times is out of reach.
    if distance_m >= 4 * weapon_m:
        return Range.OUT_OF_RANGE
    limit = NO_SCOPE_LIMIT_M if under_stress else NO_STRESS_LIMIT_M
    if distance_m > limit and not (scope and aimed):
        return Range.EXTREME
    if distance_m <= weapon_m / 4:
        return Range.SHORT
    if distance_m <= weapon_m:
        return Range.NORMAL
    if distance_m < 2 * weapon_m:
        return Range.LONG
    return Range.EXTREME


ENCOUNTER_BANDS: Final = (
    (5, "Close"),
    (10, "Short"),
    (50, "Medium"),
    (250, "Long"),
    (500, "Very Long"),
    (5000, "Distant"),
)


def encounter_band(distance_m: float) -> str:
    """The range band an encounter is described in (p79)."""
    if distance_m < 0:
        raise RuleError("A distance is never negative.")
    for top, band in ENCOUNTER_BANDS:
        if distance_m <= top:
            return band
    return "Very Distant"


# ---------- the attack roll ----------


def aim_dm(minor_actions: int, *, laser_sight: bool = False, auto_fire: bool = False) -> DM | None:
    """+1 per Minor Action spent aiming, to +6, and +1 more with a laser sight; firing on Auto
    throws away any aim (p71, p75)."""
    if minor_actions < 0:
        raise RuleError("Aiming takes a whole number of Minor Actions.")
    if auto_fire or minor_actions == 0:
        return None
    return DM("aiming", min(AIM_MAX, minor_actions) + (1 if laser_sight else 0))


def fast_target_dm(metres_moved: float) -> DM | None:
    """-1 for every full 10 meters the target moved relative to the attacker this round."""
    steps = int(max(0.0, metres_moved) // 10)
    return DM("fast-moving target", -steps) if steps else None


def dodge_dm(dex: int, athletics_dex: int | None) -> DM:
    """A dodging target subtracts its DEX DM or Athletics (dexterity), whichever is higher (p72).
    Each Reaction costs the defender DM-1 on their next actions."""
    return DM("target dodging", -max(0, dm(dex), athletics_dex or 0))


def parry_dm(melee_level: int | None) -> DM:
    return DM("target parrying", -max(0, melee_level or 0))


def cover_dm() -> DM:
    """A target fighting from cover is DM-2 to hit with ranged attacks (p74)."""
    return DM("target in cover", COVER_DM)


def prone_dm() -> DM:
    return DM("prone target", PRONE_DM)


def dual_weapons_dm() -> DM:
    """Attacking with a weapon in each hand is DM-2 on both, and neither can aim (p75)."""
    return DM("two weapons", DUAL_WEAPONS_DM)


def break_away_dm() -> DM:
    """A free attack, at DM+2, on a foe who moves away while locked in close combat (p73)."""
    return DM("foe breaking away", BREAK_AWAY_DM)


def dive_dm(cover_nearby: bool) -> DM:
    """Diving for cover is DM-2 against every ranged attacker this round, or only the prone DM-1
    with nothing to dive behind; the diver loses their next actions (p73)."""
    return DM("target diving for cover", DIVE_DM if cover_nearby else PRONE_DM)


def bulky_dm(strength: int, *, very_bulky: bool = False) -> DM | None:
    """Bulky needs STR 9 and Very Bulky STR 12; below that the attack takes the gap between the
    wielder's STR DM and +1 (or +2) as a penalty (p75)."""
    need = 2 if very_bulky else 1
    gap = dm(strength) - need
    if gap >= 0:
        return None
    return DM("very bulky weapon" if very_bulky else "bulky weapon", gap)


def smart_dm(weapon_tl: int, target_tl: int) -> DM:
    """Smart rounds gain the TL gap, at least +1 and at most +6 (p75)."""
    return DM("smart rounds", max(1, min(6, weapon_tl - target_tl)))


def reactions_dm(reactions: int) -> DM | None:
    return DM("reactions taken", REACTION_DM * reactions) if reactions > 0 else None


# ---------- automatic fire ----------


class FireMode(StrEnum):
    SINGLE = "single"
    BURST = "burst"
    FULL_AUTO = "full auto"


@dataclass(frozen=True)
class Fire:
    attacks: int
    rounds_used: int
    damage_bonus: int


def fire(mode: FireMode | str, auto: int = 0) -> Fire:
    """p75's Auto X: a burst adds X damage for X rounds; full auto is X attacks (targets within
    six meters of each other) for 3X rounds."""
    try:
        mode = FireMode(fold(str(mode)))
    except ValueError:
        raise RuleError("Fire is single, burst or full auto.") from None
    auto = whole(auto, "Auto")
    if mode is FireMode.SINGLE:
        return Fire(1, 1, 0)
    if auto < 1:
        raise RuleError("Only a weapon with the Auto trait fires bursts or full auto.")
    if mode is FireMode.BURST:
        return Fire(1, auto, auto)
    return Fire(auto, 3 * auto, 0)


# ---------- damage ----------


@dataclass(frozen=True)
class Damage:
    rolled: d.Rolled
    bonuses: tuple[DM, ...]
    total: int


def damage(
    weapon: str,
    faces: Sequence[int],
    attack: Check,
    *,
    melee_str: int | None = None,
    burst: int = 0,
) -> Damage:
    """A hit's damage before armor: the weapon's dice plus the attack's Effect, plus the
    attacker's STR DM in melee, plus any burst. A destructive (DD) weapon is ten times its dice
    and never adds the Effect (p74)."""
    if not attack.succeeded:
        raise RuleError("A missed attack deals no damage.")
    expr = d.parse(weapon)
    rolled = d.read(expr, faces)
    bonuses = []
    if not expr.destructive:
        bonuses.append(DM("attack Effect", attack.effect))
    if melee_str is not None:
        bonuses.append(DM("STR DM (melee)", dm(melee_str)))
    if burst:
        bonuses.append(DM("burst fire", burst))
    return Damage(rolled, tuple(bonuses), max(0, rolled.total + sum(b.value for b in bonuses)))


def cover_armour(covers: Iterable[str]) -> int:
    """Only the best cover counts (p74)."""
    best = 0
    for c in covers:
        # The British spelling is what the table read before it went American, and a model
        # may still write it.
        key = c.strip().lower().replace("armoured", "armored")
        if key not in COVER_ARMOUR:
            raise RuleError(f"{c!r} is not a kind of cover; use {', '.join(COVER_ARMOUR)}.")
        best = max(best, COVER_ARMOUR[key])
    return best


def after_armour(raw: int, armour: int, *, ap: int = 0, effect: int = 0) -> int:
    """Armor, less the weapon's AP, comes off the damage; an attack with Effect 6+ always does
    at least 1 (p74)."""
    left = max(0, raw - max(0, armour - max(0, ap)))
    return max(1, left) if effect >= 6 else left


@dataclass(frozen=True)
class Wound:
    taken: dict[str, int]
    unconscious: bool
    dead: bool
    stunned_rounds: int = 0


def wound(body: Characteristics, points: int, *, second: str = "STR") -> Wound:
    """Damage comes off END first; what is left comes off STR or DEX, the target's choice
    (`second`), then the other. STR or DEX at 0 is unconscious; all three at 0 is dead (p74)."""
    second = name(second)
    if second not in ("STR", "DEX"):
        raise RuleError("The second characteristic to take damage is STR or DEX.")
    third = "DEX" if second == "STR" else "STR"
    taken: dict[str, int] = {}
    left = points
    for key in ("END", second, third):
        got = body.lose(key, left)
        if got:
            taken[key] = got
        left -= got
    return Wound(taken, unconscious(body), dead(body))


def stun(body: Characteristics, points: int) -> Wound:
    """Stun damage, already past armor, only comes off END. Taken to 0, the target can do
    nothing for as many rounds as the damage went past END; an hour's rest heals all of it
    (p75), through `Characteristics.recover_stun`."""
    end = body.current("END")
    got = body.lose("END", points, stun=True)
    rounds = max(0, points - end)
    return Wound({"END": got} if got else {}, unconscious(body), dead(body), rounds)


def unconscious(body: Characteristics) -> bool:
    return body.current("STR") == 0 or body.current("DEX") == 0


def dead(body: Characteristics) -> bool:
    """Stun never kills: END counts only its wounds here, so a stunned body at 0 is out cold."""
    wounded_end = body.full["END"] - body.wounded("END")
    return body.current("STR") == 0 and body.current("DEX") == 0 and wounded_end == 0


def grapple_damage(effect: int) -> int:
    """A grapple's winner may deal 2 plus the Effect, ignoring armor (p75)."""
    return max(0, 2 + effect)


# ---------- armor ----------

# A required skill is written as the skill's name then the level, such as "Vacc Suit 1".
_REQUIRED = re.compile(r"^\s*(.*?)\s+(\d+)\s*$")
UNSKILLED_DM: Final = -3


def required_skill(text: str | None) -> tuple[str, int] | None:
    """The skill and level a suit of armor asks for, read from its pack entry."""
    found = _REQUIRED.match(str(text or ""))
    if not found or not found.group(1):
        return None
    return fold(found.group(1)), int(found.group(2))


def armour_skill_dm(
    required: tuple[str, int] | None, held: int | None, *, unskilled: int = UNSKILLED_DM
) -> DM | None:
    """p94: DM-1 on every check in the armor per missing level of its skill, or the usual
    unskilled penalty without the skill at all. `unskilled` is that penalty as the wearer has
    it, since Jack-of-all-Trades cuts it like any other (p66)."""
    if required is None:
        return None
    skill, need = required
    if held is None:
        return DM(f"armor without {skill}", unskilled) if unskilled else None
    gap = need - held
    return DM(f"armor needs {skill} {need}", -gap) if gap > 0 else None


@dataclass(frozen=True)
class Suit:
    name: str
    protection: int
    vs_lasers: int | None = None
    stacks: bool = False


def worn_armour(suits: Iterable[Suit], *, laser: bool = False) -> int:
    """Only one suit counts, the best, except armor made to be worn over another (Reflec) adds
    its own; against a laser a suit with a laser value uses that (p94-95)."""
    best, extra = 0, 0
    for s in suits:
        value = s.vs_lasers if laser and s.vs_lasers is not None else s.protection
        if s.stacks:
            extra += value
        else:
            best = max(best, value)
    return best + extra


# ---------- animals ----------


@dataclass(frozen=True)
class Hits:
    """An animal's state from its Hits (p80): all damage comes off Hits; at half or less it may
    be driven off, at a tenth or less it is unconscious, at 0 or less dead, and at minus its
    starting Hits its body is destroyed."""

    start: int
    now: int

    @property
    def driven_off(self) -> bool:
        return 2 * self.now <= self.start

    @property
    def unconscious(self) -> bool:
        return 10 * self.now <= self.start

    @property
    def dead(self) -> bool:
        return self.now <= 0

    @property
    def destroyed(self) -> bool:
        return self.now <= -self.start


# ---------- radiation ----------

# p77: the damage one exposure does, by the rads in it (upper bound, dice), and the permanent
# END a lifetime's total takes. Past the last band both are the last one's.
RAD_IMMEDIATE: Final = ((50, 0), (150, 1), (300, 2), (500, 4), (800, 6))
RAD_IMMEDIATE_TOP: Final = 8
# p77: only the 51-150 rads band of a single exposure brings nausea.
RAD_NAUSEA_LOW: Final = 51
RAD_NAUSEA_HIGH: Final = 150
RAD_CUMULATIVE: Final = ((150, 0), (300, 1), (500, 2), (800, 3))
RAD_CUMULATIVE_TOP: Final = 4


def rad_dice(dose: int) -> int:
    """The dice of damage one exposure of `dose` rads does at once (p77)."""
    for top, dice in RAD_IMMEDIATE:
        if dose <= top:
            return dice
    return RAD_IMMEDIATE_TOP


def rad_end_loss(total: int) -> int:
    """The END a lifetime's total rads has taken for good (p77)."""
    for top, loss in RAD_CUMULATIVE:
        if total <= top:
            return loss
    return RAD_CUMULATIVE_TOP
