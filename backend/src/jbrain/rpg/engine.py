"""The rules of the game, with no model in them.

The plan's one rule (`docs/plans/SCIFI_RPG_PLAN.md` §2): the model never rolls, and narration
never changes state. Every number in a game moves here, through functions that refuse an
illegal move with `RuleError`, so a GM or player agent can only ask for what the rules allow
and the engine decides what happens.

The rules are Forged in the Dark, from the Blades in the Dark SRD (CC BY 3.0; the credit is in
`CREDIT`), with our own action names and setting. Where this module and the plan disagree, the
plan is fixed: this module is the reference.

Dice come from a `random.Random` the caller passes in, so a game's rolls can be seeded and
replayed in tests, and every roll returns the dice it threw for the log.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

CREDIT: Final = (
    "This work is based on Blades in the Dark (found at http://www.bladesinthedark.com/), "
    "product of One Seven Design, developed and authored by John Harper, and licensed for our "
    "use under the Creative Commons Attribution 3.0 Unported license "
    "(http://creativecommons.org/licenses/by/3.0/)."
)

ATTRIBUTES: Final[dict[str, tuple[str, ...]]] = {
    "insight": ("scan", "hack", "patch", "fix"),
    "prowess": ("fly", "sneak", "fight", "wreck"),
    "resolve": ("sense", "lead", "bargain", "charm"),
}
ACTIONS: Final[tuple[str, ...]] = tuple(a for acts in ATTRIBUTES.values() for a in acts)
ATTRIBUTE_OF: Final[dict[str, str]] = {a: attr for attr, acts in ATTRIBUTES.items() for a in acts}

MAX_RATING: Final = 3
START_DOTS: Final = 7
START_MAX: Final = 2
STRESS_MAX: Final = 9
TRAUMA_MAX: Final = 4
PUSH_COST: Final = 2
HELP_COST: Final = 1
CLOCK_SIZES: Final = frozenset({4, 6, 8, 12})
# Harm slots per level, as on the SRD sheet: two lesser, two moderate, one severe.
HARM_SLOTS: Final[dict[int, int]] = {1: 2, 2: 2, 3: 1}
ATTRIBUTE_XP: Final = 6
PLAYBOOK_XP: Final = 8
HEAT_MAX: Final = 9


class RuleError(ValueError):
    """A move the rules do not allow. The message is written for the agent that asked."""


class Position(StrEnum):
    CONTROLLED = "controlled"
    RISKY = "risky"
    DESPERATE = "desperate"


class Effect(StrEnum):
    ZERO = "zero"
    LIMITED = "limited"
    STANDARD = "standard"
    GREAT = "great"


class Outcome(StrEnum):
    CRITICAL = "critical"
    SUCCESS = "success"
    PARTIAL = "partial"
    BAD = "bad"


_POSITIONS: Final = (Position.CONTROLLED, Position.RISKY, Position.DESPERATE)
_EFFECTS: Final = (Effect.ZERO, Effect.LIMITED, Effect.STANDARD, Effect.GREAT)
# The worst a consequence can be at each position: a harm level, or clock ticks.
SEVERITY_CAP: Final[dict[Position, int]] = {
    Position.CONTROLLED: 1,
    Position.RISKY: 2,
    Position.DESPERATE: 3,
}


# ---------- characters ----------


@dataclass
class Character:
    name: str
    playbook: str
    actions: dict[str, int]
    stress: int = 0
    trauma: list[str] = field(default_factory=list)
    harm: dict[int, list[str]] = field(default_factory=lambda: {1: [], 2: [], 3: []})
    xp: dict[str, int] = field(
        default_factory=lambda: {**dict.fromkeys(ATTRIBUTES, 0), "playbook": 0}
    )
    abilities: list[str] = field(default_factory=list)
    dead: bool = False

    @property
    def retired(self) -> bool:
        return len(self.trauma) >= TRAUMA_MAX

    @property
    def out(self) -> bool:
        """Out of play: dead, or retired by trauma. The engine refuses its rolls."""
        return self.dead or self.retired

    def rating(self, action: str) -> int:
        return self.actions.get(_action(action), 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "playbook": self.playbook,
            "actions": dict(self.actions),
            "stress": self.stress,
            "trauma": list(self.trauma),
            "harm": {str(k): list(v) for k, v in self.harm.items()},
            "xp": dict(self.xp),
            "abilities": list(self.abilities),
            "dead": self.dead,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Character:
        harm = {int(k): [str(h) for h in v] for k, v in (raw.get("harm") or {}).items()}
        return cls(
            name=str(raw["name"]),
            playbook=str(raw["playbook"]),
            actions={_action(k): int(v) for k, v in raw["actions"].items()},
            stress=int(raw.get("stress", 0)),
            trauma=[str(t) for t in raw.get("trauma", [])],
            harm={level: harm.get(level, []) for level in HARM_SLOTS},
            xp={**dict.fromkeys(ATTRIBUTES, 0), "playbook": 0, **(raw.get("xp") or {})},
            abilities=[str(a) for a in raw.get("abilities", [])],
            dead=bool(raw.get("dead", False)),
        )


def _action(name: str) -> str:
    key = name.strip().lower()
    if key not in ATTRIBUTE_OF:
        raise RuleError(
            f"There is no action called {name!r}. The actions are: " + ", ".join(ACTIONS) + "."
        )
    return key


def new_character(
    name: str, playbook: str, actions: dict[str, int], playbooks: tuple[str, ...]
) -> Character:
    """A starting character, checked against the creation rules: a playbook the setting has,
    seven action dots in all, none above two."""
    if not name.strip():
        raise RuleError("A character needs a name.")
    if playbook not in playbooks:
        raise RuleError(
            f"{playbook!r} is not a playbook here. Pick one of: " + ", ".join(playbooks) + "."
        )
    dots: dict[str, int] = {}
    for key, value in actions.items():
        action = _action(key)
        if action in dots:
            raise RuleError(f"{action} is given twice.")
        dots[action] = value
    for action, value in dots.items():
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= START_MAX:
            raise RuleError(f"A starting {action} must be 0 to {START_MAX}, not {value!r}.")
    total = sum(dots.values())
    if total != START_DOTS:
        raise RuleError(f"A starting character has {START_DOTS} action dots; this one has {total}.")
    return Character(
        name=name.strip(), playbook=playbook, actions={a: dots.get(a, 0) for a in ACTIONS}
    )


def attribute_rating(character: Character, attribute: str) -> int:
    """How many of the attribute's four actions have at least one dot."""
    if attribute not in ATTRIBUTES:
        raise RuleError(f"There is no attribute called {attribute!r}.")
    return sum(1 for a in ATTRIBUTES[attribute] if character.actions.get(a, 0) > 0)


# ---------- dice ----------


@dataclass(frozen=True)
class Dice:
    dice: tuple[int, ...]
    kept: int
    zero_pool: bool

    @property
    def critical(self) -> bool:
        return not self.zero_pool and self.dice.count(6) >= 2

    @property
    def outcome(self) -> Outcome:
        if self.critical:
            return Outcome.CRITICAL
        if self.kept == 6:
            return Outcome.SUCCESS
        if self.kept >= 4:
            return Outcome.PARTIAL
        return Outcome.BAD


def roll(pool: int, rng: random.Random) -> Dice:
    """Roll `pool` d6 and keep the highest; a pool of zero or less rolls two and keeps the
    lowest, and can never crit."""
    if pool <= 0:
        dice = (rng.randint(1, 6), rng.randint(1, 6))
        return Dice(dice, min(dice), zero_pool=True)
    dice = tuple(rng.randint(1, 6) for _ in range(pool))
    return Dice(dice, max(dice), zero_pool=False)


@dataclass
class HiddenRoll:
    """A roll the owner makes by picking (owner, 2026-12-08): each die is a board of `sides`
    sections hiding a shuffle of its faces, and he taps one section per die. Every face is
    equally likely whichever section he picks, so the roll stays fair while the choice is his.
    The boards are the server's secret: a client is sent only `sides` and how many picks are
    left, never `boards`."""

    boards: list[list[int]]
    zero_pool: bool
    picked: list[int] = field(default_factory=list)

    @property
    def done(self) -> bool:
        return len(self.picked) == len(self.boards)

    def pick(self, section: int) -> int:
        """Reveal the next die's face under `section` (0-based)."""
        if self.done:
            raise RuleError("Every die has been picked.")
        board = self.boards[len(self.picked)]
        if not 0 <= section < len(board):
            raise RuleError(f"Pick a section from 1 to {len(board)}.")
        self.picked.append(board[section])
        return board[section]

    def result(self) -> Dice:
        if not self.done:
            raise RuleError("Pick every die first.")
        faces = tuple(self.picked)
        if self.zero_pool:
            return Dice(faces, min(faces), zero_pool=True)
        return Dice(faces, max(faces), zero_pool=False)


def hidden_roll(pool: int, rng: random.Random, sides: int = 6) -> HiddenRoll:
    """Boards for a roll of `pool` dice, one shuffled board per die; a pool of zero or less
    is two dice keeping the lowest, as `roll` does."""
    if sides < 2:
        raise RuleError("A die needs at least two sides.")
    count = 2 if pool <= 0 else pool
    boards = []
    for _ in range(count):
        faces = list(range(1, sides + 1))
        rng.shuffle(faces)
        boards.append(faces)
    return HiddenRoll(boards, zero_pool=pool <= 0)


# ---------- position and effect ----------


def position(value: str) -> Position:
    try:
        return Position(value.strip().lower())
    except ValueError:
        raise RuleError("Position is controlled, risky or desperate.") from None


def effect(value: str) -> Effect:
    try:
        found = Effect(value.strip().lower())
    except ValueError:
        found = None
    if found is None or found is Effect.ZERO:
        raise RuleError("Effect is limited, standard or great.")
    return found


def trade_for_effect(pos: Position, eff: Effect) -> tuple[Position, Effect]:
    """Take a worse position for one more step of effect."""
    if pos is Position.DESPERATE or eff is Effect.GREAT:
        raise RuleError("There is no worse position or better effect to trade for.")
    return _POSITIONS[_POSITIONS.index(pos) + 1], _EFFECTS[_EFFECTS.index(eff) + 1]


def trade_for_position(pos: Position, eff: Effect) -> tuple[Position, Effect]:
    """Take one step less effect for a better position."""
    if pos is Position.CONTROLLED or eff is Effect.LIMITED:
        raise RuleError("There is no better position or lesser effect to trade for.")
    return _POSITIONS[_POSITIONS.index(pos) - 1], _EFFECTS[_EFFECTS.index(eff) - 1]


def _less_effect(eff: Effect) -> Effect:
    return _EFFECTS[max(0, _EFFECTS.index(eff) - 1)]


# ---------- action rolls ----------


@dataclass(frozen=True)
class ActionRoll:
    action: str
    position: Position
    effect: Effect
    dice: Dice
    pool: int
    pushed: bool
    bargain: bool
    helped: bool
    stress_paid: int
    trauma_marked: bool = False

    @property
    def outcome(self) -> Outcome:
        return self.dice.outcome

    @property
    def max_severity(self) -> int:
        """The worst consequence this roll allows the GM: none on a success."""
        if self.outcome in (Outcome.CRITICAL, Outcome.SUCCESS):
            return 0
        return SEVERITY_CAP[self.position]

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "position": self.position.value,
            "effect": self.effect.value,
            "dice": list(self.dice.dice),
            "kept": self.dice.kept,
            "outcome": self.outcome.value,
            "pool": self.pool,
            "pushed": self.pushed,
            "bargain": self.bargain,
            "helped": self.helped,
            "stress_paid": self.stress_paid,
            "trauma_marked": self.trauma_marked,
        }


def pool_for(
    character: Character,
    action: str,
    *,
    push: bool = False,
    bargain: bool = False,
    helped: bool = False,
) -> int:
    """The dice an action roll throws, before it is made: the rating, +1 each for a push or a
    bargain and for help, -1 for level-2 harm."""
    pool = character.rating(action) + int(push) + int(bargain) + int(helped)
    return pool - 1 if character.harm[2] else pool


def action_roll(
    character: Character,
    action: str,
    pos: Position,
    eff: Effect,
    rng: random.Random,
    *,
    push: bool = False,
    bargain: bool = False,
    helper: Character | None = None,
    picked: Dice | None = None,
) -> ActionRoll:
    """Roll an action, paying its costs first. A push and a bargain are either/or; a helper
    pays 1 stress for +1d; level-2 harm costs 1d, level-1 harm one step of effect, and level-3
    harm means the character cannot act without help. Stress spent here can fill the track and
    mark a trauma, as any stress can. `picked` is the result of a finished `HiddenRoll` the
    owner made (its size from `pool_for`), used in place of the engine's own dice."""
    act = _action(action)
    if character.out:
        raise RuleError(f"{character.name} is out of play.")
    if push and bargain:
        raise RuleError("Push or take the bargain, not both: each gives one extra die.")
    if helper is not None and (helper is character or helper.out):
        raise RuleError("The helper must be another crew member still in play.")
    if character.harm[3] and helper is None:
        raise RuleError(f"{character.name} is too badly hurt to act without help.")
    traumatised = False
    if push:
        traumatised = _stress(character, PUSH_COST, "")
    if helper is not None:
        _stress(helper, HELP_COST, "")
    pool = pool_for(character, act, push=push, bargain=bargain, helped=helper is not None)
    if character.harm[1]:
        eff = _less_effect(eff)
    if picked is not None and (
        picked.zero_pool != (pool <= 0) or len(picked.dice) != (2 if pool <= 0 else pool)
    ):
        raise RuleError(f"This roll is a pool of {pool}; the picked dice do not match it.")
    return ActionRoll(
        act,
        pos,
        eff,
        picked if picked is not None else roll(pool, rng),
        pool,
        push,
        bargain,
        helper is not None,
        PUSH_COST if push else 0,
        traumatised,
    )


def engagement_roll(modifier: int, rng: random.Random) -> tuple[Dice, Position]:
    """The roll that opens a job: 1d plus the plan's and the detail's modifiers (-2 to +2 in
    all). It sets the position the first scene starts at."""
    if not -2 <= modifier <= 2:
        raise RuleError("The engagement modifier is -2 to +2.")
    dice = roll(1 + modifier, rng)
    if dice.outcome in (Outcome.CRITICAL, Outcome.SUCCESS):
        return dice, Position.CONTROLLED
    if dice.outcome is Outcome.PARTIAL:
        return dice, Position.RISKY
    return dice, Position.DESPERATE


# ---------- consequences ----------


def check_severity(severity: int, cap: int) -> None:
    if severity < 1:
        raise RuleError("A consequence needs a severity of at least 1.")
    if severity > cap:
        raise RuleError(f"This roll allows a consequence of at most {cap}; {severity} is too much.")


def inflict_harm(character: Character, level: int, description: str, cap: int) -> int:
    """Harm at `level`, no worse than the roll allows. A full level spills up to the next;
    harm past level 3 is fatal. Returns the level the harm landed at."""
    check_severity(level, cap)
    if character.dead:
        raise RuleError(f"{character.name} is already dead.")
    if not description.strip():
        raise RuleError("Harm needs a description, such as 'cracked ribs'.")
    while level in HARM_SLOTS and len(character.harm[level]) >= HARM_SLOTS[level]:
        level += 1
    if level > 3:
        character.dead = True
        return 4
    character.harm[level].append(description.strip())
    return level


def heal(character: Character) -> None:
    """A filled healing clock: every harm steps down one level, and level 1 clears."""
    character.harm = {1: character.harm[2][: HARM_SLOTS[1]], 2: character.harm[3][:1], 3: []}


@dataclass(frozen=True)
class Resistance:
    dice: Dice
    stress: int
    new_trauma: bool


def _checked(picked: HiddenRoll | None, pool: int, rng: random.Random) -> Dice:
    """The engine's own dice, or the owner's finished `HiddenRoll` when it is the right size
    for `pool`."""
    if picked is None:
        return roll(pool, rng)
    if len(picked.boards) != (2 if pool <= 0 else pool) or picked.zero_pool != (pool <= 0):
        raise RuleError(f"This roll is a pool of {pool}; the picked dice do not match it.")
    return picked.result()


def resist(
    character: Character,
    attribute: str,
    rng: random.Random,
    trauma: str = "",
    *,
    picked: HiddenRoll | None = None,
) -> Resistance:
    """Resist a consequence with an attribute: it costs 6 minus the highest die in stress, and
    a critical clears 1 instead. Filling the track marks a trauma (named by `trauma`, or
    'shaken') and clears the stress. `picked` is the owner's own roll, as in `action_roll`."""
    if character.out:
        raise RuleError(f"{character.name} is out of play.")
    dice = _checked(picked, attribute_rating(character, attribute), rng)
    cost = -1 if dice.critical else 6 - dice.kept
    return Resistance(dice, cost, _stress(character, cost, trauma))


def _stress(character: Character, amount: int, trauma: str) -> bool:
    """Mark or clear stress. Marking the last box is a trauma, as in the SRD, and the track
    clears; returns whether that happened."""
    character.stress = max(0, character.stress + amount)
    if character.stress < STRESS_MAX:
        return False
    character.stress = 0
    character.trauma.append(trauma.strip() or "shaken")
    return True


# ---------- clocks ----------


@dataclass
class Clock:
    name: str
    segments: int
    filled: int = 0

    @property
    def complete(self) -> bool:
        return self.filled >= self.segments

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "segments": self.segments, "filled": self.filled}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Clock:
        return cls(str(raw["name"]), int(raw["segments"]), int(raw.get("filled", 0)))


def new_clock(name: str, segments: int) -> Clock:
    if not name.strip():
        raise RuleError("A clock needs a name.")
    if segments not in CLOCK_SIZES:
        raise RuleError("A clock has 4, 6, 8 or 12 segments.")
    return Clock(name.strip(), segments)


def tick(clock: Clock, ticks: int, cap: int | None = None) -> int:
    """Fill `ticks` segments, no more than `cap` when the ticks are a consequence. Returns how
    many it filled: a clock never overfills, and progress of 0 (a poor roll at limited effect)
    fills nothing."""
    if cap is not None:
        check_severity(ticks, cap)
    elif ticks < 0:
        raise RuleError("A clock cannot be ticked backwards.")
    elif ticks == 0:
        return 0
    if clock.complete:
        raise RuleError(f"The clock {clock.name!r} is already full.")
    filled = min(ticks, clock.segments - clock.filled)
    clock.filled += filled
    return filled


def progress_ticks(dice: Dice, eff: Effect = Effect.STANDARD) -> int:
    """Segments a roll fills on a clock of the crew's own (a project, healing, a job): by
    result, then scaled by effect."""
    base = {Outcome.CRITICAL: 5, Outcome.SUCCESS: 3, Outcome.PARTIAL: 2, Outcome.BAD: 1}
    shift = {Effect.ZERO: -99, Effect.LIMITED: -1, Effect.STANDARD: 0, Effect.GREAT: 1}
    return max(0, base[dice.outcome] + shift[eff])


# ---------- downtime and advancement ----------


class Downtime(StrEnum):
    ACQUIRE = "acquire"
    PROJECT = "project"
    RECOVER = "recover"
    REDUCE_HEAT = "reduce_heat"
    TRAIN = "train"
    VICE = "vice"


DOWNTIME_ACTIONS: Final = 2


def indulge_vice(
    character: Character, rng: random.Random, *, picked: HiddenRoll | None = None
) -> tuple[Dice, int, bool]:
    """Roll the lowest attribute and clear stress equal to the highest die. Clearing more than
    the character has is an overindulgence, which the GM plays out. Returns the dice, the
    stress cleared and whether it overindulged. `picked` is the owner's own roll."""
    lowest = min(attribute_rating(character, a) for a in ATTRIBUTES)
    dice = _checked(picked, lowest, rng)
    over = dice.kept > character.stress
    cleared = min(dice.kept, character.stress)
    character.stress -= cleared
    return dice, cleared, over


def mark_xp(character: Character, track: str, amount: int = 1) -> bool:
    """Mark experience on an attribute's track or the playbook's. Returns whether the track is
    full and an advance is ready."""
    if track not in character.xp:
        raise RuleError("Experience goes on insight, prowess, resolve or playbook.")
    if amount < 1:
        raise RuleError("Mark at least 1 experience.")
    full = PLAYBOOK_XP if track == "playbook" else ATTRIBUTE_XP
    character.xp[track] = min(full, character.xp[track] + amount)
    return character.xp[track] >= full


def train(character: Character, track: str) -> bool:
    """The train downtime action: one experience on the chosen track."""
    return mark_xp(character, track)


def advance_action(character: Character, action: str) -> None:
    """Spend a full attribute track on one dot in one of its actions."""
    act = _action(action)
    attr = ATTRIBUTE_OF[act]
    if character.xp[attr] < ATTRIBUTE_XP:
        raise RuleError(f"{character.name}'s {attr} track is not full yet.")
    if character.actions[act] >= MAX_RATING:
        raise RuleError(f"{act} is already at {MAX_RATING}.")
    character.actions[act] += 1
    character.xp[attr] = 0


def advance_playbook(character: Character, ability: str, allowed: tuple[str, ...]) -> None:
    """Spend a full playbook track on a special ability the playbook offers."""
    if character.xp["playbook"] < PLAYBOOK_XP:
        raise RuleError(f"{character.name}'s playbook track is not full yet.")
    if ability not in allowed:
        raise RuleError(f"{ability!r} is not an ability this playbook offers.")
    if ability in character.abilities:
        raise RuleError(f"{character.name} already has {ability!r}.")
    character.abilities.append(ability)
    character.xp["playbook"] = 0


# ---------- the ship and the crew's purse ----------


@dataclass
class Ship:
    name: str
    hull: Clock
    systems: dict[str, int]
    credits: int = 0
    heat: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "hull": self.hull.to_dict(),
            "systems": dict(self.systems),
            "credits": self.credits,
            "heat": self.heat,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Ship:
        return cls(
            str(raw["name"]),
            Clock.from_dict(raw["hull"]),
            {str(k): int(v) for k, v in raw["systems"].items()},
            int(raw.get("credits", 0)),
            int(raw.get("heat", 0)),
        )


SHIP_SYSTEMS: Final = ("drive", "comms", "weapons")


def new_ship(name: str, systems: dict[str, int]) -> Ship:
    if set(systems) != set(SHIP_SYSTEMS) or any(not 0 <= v <= MAX_RATING for v in systems.values()):
        raise RuleError("A ship has drive, comms and weapons, each 0 to 3.")
    return Ship(name, new_clock("Hull", 6), dict(systems))


def spend(ship: Ship, amount: int) -> None:
    if amount < 1:
        raise RuleError("Spend at least 1 credit.")
    if amount > ship.credits:
        raise RuleError(f"The crew has {ship.credits} credits, not {amount}.")
    ship.credits -= amount


def gain(ship: Ship, amount: int) -> None:
    if amount < 1:
        raise RuleError("Gain at least 1 credit.")
    ship.credits += amount


def add_heat(ship: Ship, amount: int) -> None:
    if amount < 1:
        raise RuleError("Add at least 1 heat.")
    ship.heat = min(HEAT_MAX, ship.heat + amount)


def reduce_heat(ship: Ship, dice: Dice) -> int:
    """The reduce-heat downtime action: the roll's progress comes off the heat track."""
    cut = min(ship.heat, progress_ticks(dice))
    ship.heat -= cut
    return cut
