"""Traveller at the table: checks, combat, damage, healing, money and time, changed only through
the engine (`docs/plans/TRAVELLER_PLAN.md` §5, wave T3).

`TravellerTable` is the dice-pool `Table` with Traveller's rules in place of Forged in the
Dark's: the transcript, seats, scenes, spotlight, owner's moves and seat handovers are shared,
and the referee's tools call the methods here. As there, the model only chooses: the engine
rolls (or the owner picks his own dice through hidden boards) and code applies every number.

A seat's sheet is the roster character as creation finished it (`creation.new_sheet`): its
`lifepath` holds the characteristics with their damage, the skills and the credits, so play
changes the same record the character sheet shows, and the game's write-back saves it.

Readings taken where the book leaves room, beside those of the engine modules:

- Initiative is rolled by the engine for everyone, the owner's Traveller included: it is one
  roll for the whole fight, made as the fight starts, before anyone has a turn to pick on.
- Damage dice are the engine's. The owner picks the attack's dice; the weapon's dice follow
  from a hit, as a referee rolls them at a real table.
- A non-player character in a fight has the six characteristics (unnamed ones are 7, an average
  person) and one attack DM that the referee sets: its skill and characteristic together.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from jbrain.rpg.engine import HiddenRoll, RuleError
from jbrain.rpg.table import StalePendingError, Table, TableError
from jbrain.rpg.traveller import (
    checks,
    encounters,
    healing,
    inventory,
    space_play,
    training,
    travel,
)
from jbrain.rpg.traveller import combat as fight
from jbrain.rpg.traveller import dice as d
from jbrain.rpg.traveller import ship as ship_rules
from jbrain.rpg.traveller import terms as term_bound
from jbrain.rpg.traveller.careers import rules_from_rules_pack
from jbrain.rpg.traveller.characteristics import NAMES, PHYSICAL, Characteristics
from jbrain.rpg.traveller.characteristics import dm as char_dm
from jbrain.rpg.traveller.characteristics import name as char_name
from jbrain.rpg.traveller.checks import DM, Check, Difficulty
from jbrain.rpg.traveller.lifepath import Lifepath
from jbrain.rpg.traveller.lifepath import from_dict as path_from_dict
from jbrain.rpg.traveller.lifepath import to_dict as path_to_dict
from jbrain.rpg.traveller.pack import RulesPack
from jbrain.rpg.traveller.skills import Skills, fold, split

SIDES: Final = 6
SKILL_MAX: Final = 80
# A personal weapon's damage is a few dice with a small modifier (p118's tables); a bound keeps
# a confused or steered model from dealing a billion points.
DAMAGE_TEXT_MAX: Final = 24
DAMAGE_MOD_MAX: Final = 20
DAMAGE_DICE_MAX: Final = 10
# The man-portable destructive weapons are a few DD (p125's plasma and fusion guns).
DD_DICE_MAX: Final = 3
BLAST_MAX_M: Final = 100
DISTANCE_MAX_M: Final = 100_000
RADS_MAX: Final = 10_000
HITS_MAX: Final = 500
ARMOUR_MAX: Final = 30
AP_MAX: Final = 50
DMS_MAX: Final = 4
# Doing more than this many other things at once already makes any check Impossible.
ALSO_DOING_MAX: Final = 7
DM_LIMIT: Final = 8
NPCS_MAX: Final = 12
NPC_DEFAULT: Final = 7
CREDITS_MAX: Final = 1_000_000_000
# The longest single stretch pass_time moves the clock: a jump is about a week, a voyage
# several, so a quarter of a year covers any one step of play.
TIME_MAX_SECONDS: Final = 90 * 86_400
_UNITS: Final = {
    "rounds": fight.ROUND_SECONDS,
    "seconds": 1,
    "minutes": 60,
    "hours": 3_600,
    "days": 86_400,
    "weeks": 7 * 86_400,
}
WEAR_CHANGES: Final = ("wear", "take off")
HEAL_METHODS: Final = ("first aid", "surgery", "medical care", "rest", "stun", "wake")
MEDIC_SKILL: Final = "Medic"
# Tech Levels run as one ehex digit; the cap only bounds what a tool call may say.
TL_MAX: Final = 33
# A stay in a sickbay or a long rest is reported a month at a time.
CARE_DAYS_MAX: Final = 30
# p79's +1 a failed try wakes anyone within ten minutes; the cap only bounds the loop.
WAKE_MINUTES_MAX: Final = 60
AUTO_MAX: Final = 12
JUMP_SPACE: Final = "In jump space"
_NPC_ID = re.compile(r"[^a-z0-9]+")


class NotPlayableError(ValueError):
    """A roster character that cannot sit at a Traveller table yet."""


# ---------- the seat's character ----------


def playable(sheet: Mapping[str, Any]) -> None:
    """Refuse a sheet that is not a finished Traveller: creation must have reached its end."""
    path = sheet.get("lifepath")
    if not isinstance(path, Mapping) or not path.get("chars"):
        raise NotPlayableError(f"{sheet.get('name', 'This character')} is not a Traveller.")
    if path.get("step") == "dead":
        raise NotPlayableError(f"{sheet.get('name')} died in creation.")
    if sheet.get("dead"):
        raise NotPlayableError(f"{sheet.get('name')} is dead.")
    if path.get("step") != "done":
        raise NotPlayableError(f"{sheet.get('name')} is still being made; finish creation first.")
    try:
        Characteristics.from_dict(path["chars"])
        Skills.from_dict(path.get("skills") or {})
    except (RuleError, TypeError, KeyError, ValueError):
        raise NotPlayableError(f"{sheet.get('name')}'s sheet is unreadable.") from None


def body_of(sheet: Mapping[str, Any]) -> Characteristics:
    return Characteristics.from_dict(sheet["lifepath"]["chars"])


def skills_of(sheet: Mapping[str, Any]) -> Skills:
    return Skills.from_dict(sheet["lifepath"].get("skills") or {})


def skill_label(key: str) -> str:
    """`"gun combat (slug)"` as `"Gun Combat (slug)"`."""
    skill, spec = split(key)
    shown = " ".join(w.capitalize() for w in skill.split())
    return f"{shown} ({spec})" if spec else shown


def skill_list(skills: Skills) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for skill, level in sorted(skills.base.items()):
        out.append((skill_label(skill), level))
        for spec, lvl in sorted(skills.specialities.get(skill, {}).items()):
            out.append((skill_label(f"{skill} ({spec})"), lvl))
    for skill, specs in sorted(skills.specialities.items()):
        if skill not in skills.base:
            out += [(skill_label(f"{skill} ({s})"), lvl) for s, lvl in sorted(specs.items())]
    return out


def condition(body: Characteristics, *, dead: bool = False, awake: bool = False) -> str:
    """`awake`: came round (p79) with STR or DEX still at 0, so conscious though badly hurt."""
    if dead or fight.dead(body):
        return "dead"
    if fight.unconscious(body):
        return "awake, badly hurt" if awake else "unconscious"
    if body.stunned and body.current("END") == 0:
        return "stunned"
    return "wounded" if body.damaged() or body.stunned else "fit"


def _dms(raw: Any) -> list[DM]:
    """The referee's own DMs on a roll: at most four, each named, each within ±8."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise TableError("dms is a list of {source, value}.")
    if all(isinstance(item, DM) for item in raw):
        # Already checked: the referee's own, plus what the engine added (a range DM).
        return list(raw)
    if len(raw) > DMS_MAX:
        raise TableError(f"Give at most {DMS_MAX} extra DMs; fold the rest into the difficulty.")
    out = []
    for item in raw:
        if isinstance(item, DM):
            out.append(item)
            continue
        if not isinstance(item, Mapping):
            raise TableError("Each DM is {source, value}.")
        source = " ".join(str(item.get("source", "")).split())[:80]
        value = item.get("value")
        if isinstance(value, str) and re.fullmatch(r"[+-]?\d+", value.strip()):
            value = int(value)
        if not source or isinstance(value, bool) or not isinstance(value, int):
            raise TableError("Each DM needs a source and a whole-number value.")
        if not -DM_LIMIT <= value <= DM_LIMIT:
            raise TableError(f"A DM is between -{DM_LIMIT} and +{DM_LIMIT}.")
        if value:
            out.append(DM(source, value))
    return out


def _count(value: Any, name: str, top: int) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= top:
        raise TableError(f"{name} is a whole number 0 to {top}.")
    return value


def _timeframe(raw: Any, haste: Any) -> tuple[int | None, DM | None]:
    """The timeframe step a task is rolled on, and the DM for hurrying or taking care."""
    if isinstance(haste, str) and re.fullmatch(r"[+-]?\d+", haste.strip()):
        haste = int(haste)
    if haste in (None, ""):
        haste = 0
    if isinstance(haste, bool) or not isinstance(haste, int):
        raise TableError("haste is a whole number: levels faster (+) or slower (-).")
    if raw in (None, ""):
        if haste:
            raise TableError("Name the task's timeframe to go faster or slower than it.")
        return None, None
    names = ", ".join(t.label for t in checks.TIMEFRAMES)
    try:
        base = checks.timeframe(str(raw))
        _frame, dm = checks.hurry(base, haste)
    except RuleError as exc:
        raise TableError(f"{exc} The ladder: {names}.") from None
    return base - haste, dm


def _tl(value: Any, name: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= TL_MAX:
        raise TableError(f"{name} is a Tech Level, 0 to {TL_MAX}.")
    return value


def _span(seconds: int) -> str:
    for unit, size in (("day", 86_400), ("hour", 3_600), ("minute", 60)):
        if seconds >= size and seconds % size == 0:
            n = seconds // size
            return f"{n} {unit}{'s' if n != 1 else ''}"
    return f"{seconds} seconds"


def _damage_dice(damage: Any) -> d.DiceExpr:
    text = str(damage).strip()
    if not text or len(text) > DAMAGE_TEXT_MAX:
        raise TableError("damage is a weapon's dice, such as 3D or 2D+2.")
    try:
        expr = d.parse(text)
    except RuleError as exc:
        raise TableError(f"damage: {exc}") from None
    if (
        expr.multiplier != 1
        or expr.d66
        or expr.count > (DD_DICE_MAX if expr.destructive else DAMAGE_DICE_MAX)
        or abs(expr.modifier) > DAMAGE_MOD_MAX
    ):
        raise TableError(
            f"damage is a personal weapon's dice, such as 3D, 2D+2 or 2DD: up to"
            f" {DAMAGE_DICE_MAX}D or {DD_DICE_MAX}DD, with no multiplier."
        )
    return expr


def _armour(armour: Any, ap: Any) -> None:
    for label, v, top in (("armour", armour, ARMOUR_MAX), ("ap", ap, AP_MAX)):
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= top:
            raise TableError(f"{label} is a whole number 0 to {top}.")


def _flag(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _second(raw: Any) -> str:
    """Where damage past END goes first: the target's choice of STR or DEX (p74)."""
    try:
        key = char_name(str(raw or "STR"))
    except RuleError:
        key = ""
    if key not in ("STR", "DEX"):
        raise TableError("second is STR or DEX: where damage past END goes first (p74).")
    return key


def _refuse_for_animal(npc: Mapping[str, Any], stun: bool, only: str | None) -> None:
    """An animal has Hits, not characteristics (p80), so stun or a named characteristic has
    nothing to come off."""
    if stun:
        raise TableError(
            f"{npc['name']} is an animal: the book gives it no END for stun to come off;"
            " run it as Hits damage, or as the animal driven off."
        )
    if only is not None:
        raise TableError(f"{npc['name']} is an animal: its damage comes off Hits alone.")


@dataclass
class TravellerTable(Table):
    """The table for a game whose ruleset is Traveller. `rules` is the setting's rules pack,
    when the box has it: a check then names only skills the pack knows."""

    rules: RulesPack | None = None
    # What the last crew check in a space fight did, for the referee's tool result: its hull
    # damage and criticals are change lines, which `_last_result` does not read.
    space_said: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.state.setdefault("combat", None)
        self.state.setdefault("time", {"seconds": 0})

    # ---------- narration ----------

    def narrate(self, text: str) -> str | None:
        """The term bound in code (plan §5): stock science fiction the rules do not have, in
        words that reached the table, is flagged for the referee's next sheet and the owner's
        roll log. Flags only gather here; the runner clears them once a sheet has shown them,
        so a clean spotlight ask later in the same turn does not wipe them."""
        said = super().narrate(text)
        if said:
            found = term_bound.off_book(said, self.rules)
            if found:
                have = list(self._t.get("off_book") or [])
                self._t["off_book"] = have + [x for x in found if x not in have]
                self.roll_log.append({"flag": "off_book", "terms": found, "text": said[:400]})
        return said

    # ---------- reading ----------

    def _sheet(self, seat: str) -> dict[str, Any]:
        return self._crew_seat(seat)["sheet"]

    def body(self, seat: str) -> Characteristics:
        return body_of(self._sheet(seat))

    def _put_body(self, seat: str, body: Characteristics) -> None:
        sheet = self._sheet(seat)
        sheet["lifepath"] = {**sheet["lifepath"], "chars": body.to_dict()}
        if fight.dead(body):
            sheet["dead"] = True
        if not fight.unconscious(body):
            sheet.pop("awake", None)

    def out(self, seat: str) -> bool:
        sheet = self.seat(seat)["sheet"]
        if sheet.get("dead") or self._stunned(seat):
            return True
        return fight.unconscious(body_of(sheet)) and not sheet.get("awake")

    def _stunned(self, who: str) -> bool:
        """Stunned to END 0 in this fight, and still within the rounds it costs them (p75)."""
        found = self.state.get("combat")
        if not found:
            return False
        until = (found.get("stunned") or {}).get(who)
        return until is not None and int(found["round"]) <= int(until)

    def _down(self, who: str) -> bool:
        """A crew seat or a combatant who can do nothing now."""
        if self._is_seat(who):
            return self.out(who)
        return bool(self._npc(who).get("out")) or self._stunned(who)

    def in_play(self) -> list[dict[str, Any]]:
        return [s for s in self.crew() if not self.out(s["seat"])]

    def alive(self) -> list[dict[str, Any]]:
        """Crew not dead: an unconscious Traveller wakes (p79), so only death ends their game."""
        return [s for s in self.crew() if not self.seat(s["seat"])["sheet"].get("dead")]

    def _name(self, seat: str) -> str:
        return str(self.seat(seat)["sheet"].get("name") or seat)

    def _unpaid_cost(self) -> None:
        # Forged in the Dark's rule that a roll must cost something; Traveller has none.
        return

    # ---------- the referee's moves ----------

    def spotlight(self, seat: str, ask: str = "", *, unpaid: bool = False) -> str:
        found = self._crew_seat(seat)
        name = self._name(seat)
        if self.out(seat):
            raise TableError(f"{name} is out of the action and cannot take the spotlight.")
        last = self.last_live()
        if (
            not unpaid
            # Session zero's introductions hand on from one to the next: nothing to resolve.
            and self.state["scene"].get("number", 0) > 0
            and last is not None
            and last.get("t") == "speech"
            and not last.get("said")
            and last.get("seat") not in (seat, "gm")
        ):
            # A declared action lands before anyone else acts: the owner's pistol-whip was handed
            # to the AI crew member, who stopped it before the referee said a word (2026-12-10).
            actor = self._name(str(last["seat"]))
            raise TableError(
                f"Resolve {actor}'s action first: say what happens, or call for a check or an"
                f" attack. Only then may anyone else act, in reply to how it turned out."
            )
        if not self._handed_off(name):
            self.narrate(ask)
        self._close_roll()
        self.state["spotlight"] = {"seat": seat, "since": self.now().isoformat()}
        self._wait_on({"type": "move", "seat": seat})
        rnd = self._t["round"]
        if seat in rnd:
            rnd.remove(seat)
        if not rnd:
            self._t["round"] = [s["seat"] for s in self.in_play() if s["seat"] != seat]
        return f"The spotlight is on {found['sheet']['name']} ({seat}). Wait for their move."

    def _skill(self, skill: str) -> str | None:
        text = " ".join(str(skill or "").split())
        if not text or fold(text) in ("none", "no skill"):
            return None
        if len(text) > SKILL_MAX:
            raise TableError(f"A skill name is at most {SKILL_MAX} characters.")
        base, _spec = split(text)
        if self.rules is not None and self.rules.skill(base) is None:
            near = [s.name for s in self.rules.skills if fold(base)[:3] in fold(s.name)][:6]
            hint = f" Did you mean {', '.join(near)}?" if near else ""
            raise TableError(f"The rules have no skill {skill!r}.{hint}")
        return fold(text)

    def _check_parts(
        self,
        seat: str,
        skill: str | None,
        characteristic: str,
        extra: Sequence[DM],
    ) -> tuple[str, list[DM]]:
        try:
            char = char_name(characteristic)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        body = self.body(seat)
        parts = [DM(f"{char} {body.current(char)}", body.dm(char))]
        if skill is not None:
            held = skills_of(self._sheet(seat)).level(skill)
            level = skills_of(self._sheet(seat)).check_dm(skill)
            label = skill_label(skill)
            parts.append(DM(f"{label} {held}" if held is not None else f"{label} unskilled", level))
        return char, parts + self._armour_skill_dms(seat) + list(extra)

    # ---------- what a Traveller wears ----------

    def _worn(self, seat: str) -> list[Any]:
        """The pack's armor a Traveller has put on (`gear` change wear) and still carries."""
        if self.rules is None:
            return []
        sheet = self._sheet(seat)
        held = {fold(str(r["name"])): r for r in inventory.held(inventory.log_of(sheet))}
        out = []
        for name in sheet.get("worn") or []:
            row = held.get(fold(str(name)))
            if row is None:
                continue
            found = self._priced(str(row.get("gear") or "")) or self._priced(str(row["name"]))
            if found is not None and found.section == "armour":
                out.append(found)
        return out

    def _suits(self, seat: str) -> list[fight.Suit]:
        out = []
        for g in self._worn(seat):
            prot, laser = g.stats.get("protection"), g.stats.get("protection_vs_lasers")
            out.append(
                fight.Suit(
                    g.name,
                    prot if isinstance(prot, int) and not isinstance(prot, bool) else 0,
                    laser if isinstance(laser, int) and not isinstance(laser, bool) else None,
                    g.stats.get("stacks_with_other_armour") is True,
                )
            )
        return out

    def worn_armour(self, seat: str, *, laser: bool = False) -> int:
        return fight.worn_armour(self._suits(seat), laser=laser)

    def _armour_skill_dms(self, seat: str) -> list[DM]:
        """The worst penalty among the suits worn for lacking their skill (p94)."""
        skills = skills_of(self._sheet(seat))
        worst: DM | None = None
        for g in self._worn(seat):
            need = fight.required_skill(g.stats.get("skill_required"))
            held = skills.level(need[0]) if need else None
            unskilled = skills.check_dm(need[0]) if need and held is None else fight.UNSKILLED_DM
            got = fight.armour_skill_dm(need, held, unskilled=unskilled)
            if got is not None and (worst is None or got.value < worst.value):
                worst = got
        return [worst] if worst is not None else []

    def call_for_check(
        self,
        seat: str,
        skill: str,
        characteristic: str,
        difficulty: str | int,
        why: str,
        *,
        dms: Any = None,
        boon: Any = False,
        bane: Any = False,
        attack: dict[str, Any] | None = None,
        chain: Any = False,
        space: dict[str, Any] | None = None,
        study: bool = False,
        treat: dict[str, Any] | None = None,
        opposed: dict[str, Any] | None = None,
        jump: dict[str, Any] | None = None,
        also_doing: Any = 0,
        timeframe: Any = None,
        haste: Any = 0,
    ) -> str:
        """Ask a Traveller for a check (p57). A persona's is rolled at once; the owner's or a
        guest's waits on their picks. `chain` carries the last check's Effect in as a DM (p60):
        the second step of a task, or a crewmate's help, which the book runs the same way.
        `also_doing` counts the other tasks done at the same time, each a step harder (p59).
        `timeframe` is the task's place on the Timeframes Table; `haste` moves it before the
        roll, each step faster DM-2 and each slower DM+2, and the engine rolls how long it took
        (p60)."""
        self._crew_seat(seat)
        if self.out(seat):
            raise TableError(f"{self._name(seat)} is out of the action.")
        if self.pending is not None and self.pending["type"] == "roll":
            raise TableError("A roll is already waiting; let it land first.")
        if not str(why).strip():
            raise TableError("Say why: what the check is for and what is at stake.")
        if isinstance(difficulty, bool) or not isinstance(difficulty, str | int):
            raise TableError("difficulty is a name such as Average, or its target such as 8.")
        try:
            target = checks.difficulty(difficulty)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        target = checks.harder(target, _count(also_doing, "also_doing", ALSO_DOING_MAX))
        frame, hurried = _timeframe(timeframe, haste)
        key = self._skill(skill)
        extra = _dms(dms)
        if hurried is not None:
            extra = [*extra, hurried]
        if _flag(chain):
            extra = [*extra, self._chain_link()]
        extra = [*extra, *self._reaction_cost(seat)]
        char, parts = self._check_parts(seat, key, characteristic, extra)
        boon, bane = _flag(boon), _flag(bane)
        pool = checks.dice_needed(boon=boon, bane=bane)
        self._close_roll()
        self.state["spotlight"] = {"seat": seat, "since": self.now().isoformat()}
        pending: dict[str, Any] = {
            "type": "roll",
            "seat": seat,
            "roll": "check",
            "skill": skill_label(key) if key else None,
            "characteristic": char,
            "difficulty": target.label,
            "target": int(target),
            "dms": [{"source": p.source, "value": p.value} for p in parts],
            "boon": boon,
            "bane": bane,
            "why": str(why).strip()[:1000],
            "stage": "pick",
            "pool": pool,
            "sides": SIDES,
            "picks": pool,
            "picked": 0,
        }
        if attack is not None:
            pending["attack"] = attack
        if space is not None:
            pending["space"] = space
        if study:
            # The end of a study period: its result counts toward the skill being trained.
            pending["study"] = True
        if treat is not None:
            pending["treat"] = treat
        if opposed is not None:
            pending["opposed"] = opposed
        if jump is not None:
            pending["jump"] = jump
        if frame is not None:
            pending["timeframe"] = frame
        self._wait_on(pending)
        self._pay_reactions(seat)
        if not self.picks_own_dice(seat):
            self._resolve_check(self.state["pending"], d.throw(pool, self.rng), "engine")
            return self.space_said if space is not None else self._last_result()
        need = int(target) - sum(p.value for p in parts)
        return (
            f"{self._name(seat)} ({seat}) is asked for a {target.label} ({int(target)}+) check,"
            f" needing {need}+ on the dice. Wait for the roll."
        )

    def opposed_check(
        self,
        seat: str,
        skill: str,
        characteristic: str,
        opponent: str,
        why: str,
        *,
        opponent_skill: str = "",
        opponent_characteristic: str = "",
        opponent_dm: Any = 0,
        dms: Any = None,
        boon: Any = False,
        bane: Any = False,
        opponent_dms: Any = None,
        opponent_boon: Any = False,
        opponent_bane: Any = False,
    ) -> str:
        """Two sides against each other (p59): both roll, the higher Effect wins, and a tie is
        the referee's to settle. A crew opponent rolls their own check after the first lands;
        anyone else is the referee's person, rolled on the engine's dice with `opponent_dm`
        (their skill and characteristic DM together). Each side's check is a normal one, so
        each takes its own situational DMs and a boon or bane."""
        opp = " ".join(str(opponent).split())[:80]
        if not opp:
            raise TableError("Name the opponent: a crew seat, or the person they face.")
        if opp == seat:
            raise TableError("A Traveller cannot oppose themself.")
        if self._is_seat(opp):
            if self.out(opp):
                raise TableError(f"{self._name(opp)} is out of the action.")
            if not str(opponent_characteristic).strip():
                raise TableError("A crew opponent needs opponent_characteristic (and its skill).")
            plan: dict[str, Any] = {
                "seat": opp,
                "name": self._name(opp),
                "skill": str(opponent_skill or ""),
                "characteristic": str(opponent_characteristic),
            }
            self._skill(plan["skill"])
            try:
                char_name(plan["characteristic"])
            except RuleError as exc:
                raise TableError(str(exc)) from None
        else:
            if (
                isinstance(opponent_dm, bool)
                or not isinstance(opponent_dm, int)
                or not -6 <= opponent_dm <= 10
            ):
                raise TableError("opponent_dm is the opponent's skill plus DM, -6 to 10.")
            plan = {"name": opp, "dm": opponent_dm}
        theirs = _dms(opponent_dms)
        plan["dms"] = [{"source": p.source, "value": p.value} for p in theirs]
        plan["boon"], plan["bane"] = _flag(opponent_boon), _flag(opponent_bane)
        said = self.call_for_check(
            seat,
            skill,
            characteristic,
            Difficulty.AVERAGE,
            why,
            dms=dms,
            boon=boon,
            bane=bane,
            opposed={"vs": plan},
        )
        if self.pending is not None:
            if self.pending["seat"] != seat:
                return f"{said} Now {plan['name']} rolls against it; wait for the roll."
            return said
        rolls = [e for e in self.transcript if e.get("t") == "roll"][-2:]
        return " ".join([*(_roll_words(self.state, e) for e in rolls), self._opposed_words()])

    def _opposed_words(self) -> str:
        e = next(e["detail"] for e in reversed(self.transcript) if e.get("kind") == "opposed")
        a = f"{e['a']} (Effect {int(e['a_effect']):+d})"
        b = f"{e['b']} (Effect {int(e['b_effect']):+d})"
        if e["winner"] is None:
            return f"{a} and {b} tie: settle it in the story, or let it run on."
        return f"{a} beats {b}." if e["winner"] == e["a"] else f"{b} beats {a}."

    def _opposed_next(self, seat: str, pending: Mapping[str, Any], got: Check) -> None:
        held = pending["opposed"]
        if "first" in held:
            first = held["first"]
            self._opposed_result(first["name"], int(first["effect"]), self._name(seat), got.effect)
            return
        plan = held["vs"]
        mine = {"name": self._name(seat), "effect": got.effect}
        extra = [DM(str(p["source"]), int(p["value"])) for p in plan.get("dms") or []]
        boon, bane = bool(plan.get("boon")), bool(plan.get("bane"))
        if "seat" in plan:
            self.call_for_check(
                plan["seat"],
                plan["skill"],
                plan["characteristic"],
                Difficulty.AVERAGE,
                f"Against {mine['name']}: {pending.get('why', '')}"[:1000],
                dms=extra,
                boon=boon,
                bane=bane,
                opposed={"first": mine},
            )
            return
        parts = [DM(f"{plan['name']}'s skill", int(plan["dm"]))] if plan["dm"] else []
        theirs = checks.check(
            d.throw(checks.dice_needed(boon=boon, bane=bane), self.rng),
            [*parts, *extra],
            int(Difficulty.AVERAGE),
            boon=boon,
            bane=bane,
        )
        entry = {
            "t": "roll",
            "seat": "gm",
            "roll": "check",
            "who": plan["name"],
            "difficulty": Difficulty.AVERAGE.label,
            **theirs.to_dict(),
            "why": f"Against {mine['name']}",
            "picked_by": "engine",
        }
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        self._opposed_result(mine["name"], got.effect, plan["name"], theirs.effect)

    def _opposed_result(self, a: str, a_effect: int, b: str, b_effect: int) -> None:
        won = (a_effect > b_effect) - (a_effect < b_effect)
        self._change(
            "opposed",
            None,
            {
                "a": a,
                "a_effect": a_effect,
                "b": b,
                "b_effect": b_effect,
                "winner": a if won > 0 else b if won < 0 else None,
            },
        )

    def _chain_link(self) -> DM:
        """The DM from the check a chained one follows: the last one the crew rolled in this
        scene. A roll still waiting on dice blocks the call, so the DM is fixed when the next is
        called. An attack is not a task step, so a fight in between is passed over, and so is
        the other side of an opposed check: a chain carries the Travellers' own work (p60)."""
        if self.state["scene"].get("closed"):
            raise TableError("No check in this scene to chain from; the scene has ended.")
        for e in reversed(self.transcript):
            if e.get("t") == "scene":
                break
            if e.get("t") != "roll" or e.get("roll") != "check" or e.get("study"):
                continue
            if e.get("opposing") or not self._is_seat(str(e.get("seat", ""))):
                continue
            who = self._name(str(e.get("seat", "")))
            what = e.get("skill") or e.get("characteristic") or "check"
            value = checks.task_chain_dm(int(e.get("effect", 0)))
            return DM(f"chain: {who}'s {what}, Effect {int(e.get('effect', 0)):+d}", value)
        raise TableError("No check in this scene to chain from; call the first step on its own.")

    def _time_taken(self, step: int) -> str:
        """Roll the task's time on its timeframe (p60). A fight keeps its own time in rounds,
        so the clock moves only outside one."""
        seconds = checks.duration_seconds(checks.TIMEFRAMES[step], d.throw(1, self.rng)[0])
        if not self.state.get("combat"):
            self._advance(seconds)
        return _span(seconds)

    def _last_result(self) -> str:
        lines = []
        for e in reversed(self.transcript):
            if e.get("t") != "roll":
                break
            lines.append(_roll_words(self.state, e))
        return " ".join(reversed(lines))

    def _resolve_check(self, pending: dict[str, Any], faces: Sequence[int], by: str) -> None:
        seat = pending["seat"]
        parts = [DM(p["source"], int(p["value"])) for p in pending["dms"]]
        try:
            got = checks.check(
                faces, parts, int(pending["target"]), boon=pending["boon"], bane=pending["bane"]
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        entry: dict[str, Any] = {
            "t": "roll",
            "seat": seat,
            "roll": "attack" if pending.get("attack") or _space_attack(pending) else "check",
            "skill": pending.get("skill"),
            "characteristic": pending.get("characteristic"),
            "difficulty": pending.get("difficulty"),
            **got.to_dict(),
            "why": pending.get("why", ""),
            "picked_by": by,
        }
        if pending.get("study"):
            # A study period's check is no step of a task: nothing chains from it.
            entry["study"] = True
        if "first" in (pending.get("opposed") or {}):
            # The answering side of an opposed check works against the Traveller who called it.
            entry["opposing"] = True
        if pending.get("timeframe") is not None:
            entry["took"] = self._time_taken(int(pending["timeframe"]))
        attack = pending.get("attack") or (pending["space"] if _space_attack(pending) else None)
        if attack:
            entry["target_id"] = attack["target"]
            entry["target_name"] = attack["target_name"]
        treat = pending.get("treat")
        if treat:
            entry["treat"] = treat["method"]
            entry["target_id"] = treat["patient"]
            entry["target_name"] = self._name(treat["patient"])
        self._add(entry)
        if by == "engine":
            self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        self.state["pending"] = None
        self._t["open_roll"] = {"seat": seat, "effect": got.effect, "outcome": got.outcome.value}
        if pending.get("attack") and got.succeeded:
            self._hit(seat, pending["attack"], got)
        if pending.get("space"):
            said = space_play.landed(self, pending, got)
            self.space_said = " ".join(x for x in (_roll_words(self.state, entry), said) if x)
        if pending.get("study"):
            self._studied(seat, got)
        if treat:
            self._treated(seat, treat, got)
        if pending.get("opposed"):
            self._opposed_next(seat, pending, got)
        if attack and int(attack.get("left") or 0) > 0:
            self._next_auto(seat, pending, attack)
        if pending.get("jump"):
            self._jump_rolled(pending["jump"], got)

    def finish_pick(self, picked: HiddenRoll) -> None:
        pending = self.pending
        if pending is None or pending["type"] != "roll" or pending.get("stage") != "pick":
            raise StalePendingError("No roll is waiting on picks.")
        self._resolve_check(pending, list(picked.picked), "owner")

    def engine_roll(self) -> None:
        """Roll the waiting check on the box's dice."""
        pending = self.pending
        if pending is None or pending["type"] != "roll":
            raise StalePendingError("No roll is waiting.")
        self._resolve_check(pending, d.throw(int(pending["pool"]), self.rng), "engine")

    # ---------- combat ----------

    def _combat(self) -> dict[str, Any]:
        found = self.state.get("combat")
        if not found:
            raise TableError("There is no fight on; start_combat first.")
        return found

    def _npc(self, npc_id: str) -> dict[str, Any]:
        for n in self._combat()["npcs"]:
            if n["id"] == npc_id:
                return n
        ids = ", ".join(f"{n['id']} ({n['name']})" for n in self._combat()["npcs"]) or "none"
        raise TableError(f"There is no combatant {npc_id!r}. The others in the fight: {ids}.")

    def start_combat(
        self,
        npcs: Any,
        why: str,
        *,
        ambush: str | None = None,
        seats: Any = None,
        tactics: Any = None,
        their_tactics: Any = None,
    ) -> str:
        """Roll initiative for the crew and the referee's people (p70): 2D plus the better of
        DEX or INT DM against 8, the Effect is the initiative, highest first. First, one of each
        side not caught by an ambush may make a Tactics check, and its Effect goes on the whole
        side's initiative for the fight: `tactics` is the crew seat who makes it,
        `their_tactics` the other side's leader's Tactics skill plus INT DM."""
        if self.state.get("combat"):
            raise TableError("A fight is already on; end_combat first.")
        if not isinstance(npcs, list) or not npcs:
            raise TableError("A fight needs the people the crew faces, in npcs.")
        if len(npcs) > NPCS_MAX:
            raise TableError(f"At most {NPCS_MAX} others in one fight; group the rest.")
        made: list[dict[str, Any]] = []
        for raw in npcs:
            if not isinstance(raw, Mapping):
                raise TableError("Each NPC is {name, STR, DEX, END, armour, attack_dm}.")
            made.append(self._make_npc(raw, {n["id"] for n in made}))
        crew = [s["seat"] for s in self.in_play()]
        if isinstance(seats, list) and seats:
            crew = [s for s in crew if s in {str(x) for x in seats}]
        if not crew:
            raise TableError("Nobody in the crew is able to fight.")
        side_dm: dict[str, tuple[DM, ...]] = {"crew": (), "them": ()}
        if ambush:
            try:
                if ambush == "crew":
                    side_dm = {
                        "crew": fight.initiative_dms(ambush="ambusher"),
                        "them": fight.initiative_dms(ambush="ambushed"),
                    }
                elif ambush == "them":
                    side_dm = {
                        "crew": fight.initiative_dms(ambush="ambushed"),
                        "them": fight.initiative_dms(ambush="ambusher"),
                    }
                else:
                    raise TableError("ambush is 'crew' (they spring it) or 'them'.")
            except RuleError as exc:
                raise TableError(str(exc)) from None
        lasting = self._tactics(crew, ambush, tactics, their_tactics)
        order: list[dict[str, Any]] = []
        for seat in crew:
            sides = (*side_dm["crew"], *lasting["crew"])
            order.append(self._initiative(seat, self._name(seat), self.body(seat), sides))
        for n in made:
            body = Characteristics.from_dict(n["chars"])
            sides = (*side_dm["them"], *lasting["them"])
            order.append(self._initiative(n["id"], n["name"], body, sides))
        firsts = [side_dm["crew"]] * len(crew) + [side_dm["them"]] * len(made)
        for c, side in zip(order, firsts, strict=True):
            # An ambush DM counts in the first round only (p70): it comes off after it. Tactics
            # holds for the fight.
            if side:
                c["first_round"] = sum(x.value for x in side)
        order.sort(key=lambda c: (c["initiative"], c["dex"]), reverse=True)
        self.state["combat"] = {
            "round": 1,
            "order": order,
            "npcs": made,
            "why": str(why).strip()[:500],
        }
        self._change("combat", None, {"started": True, "round": 1})
        listed = ", ".join(f"{c['name']} {c['initiative']:+d}" for c in order)
        return f"The fight is on, round 1. Initiative, first to last: {listed}."

    def _tactics(
        self, crew: Sequence[str], ambush: str | None, tactics: Any, theirs: Any
    ) -> dict[str, tuple[DM, ...]]:
        """Each side's Tactics check (p70), rolled on the engine's dice as initiative is: an
        Average Tactics (military) check with INT. A side caught by an ambush makes none."""
        out: dict[str, tuple[DM, ...]] = {"crew": (), "them": ()}
        ours = tactics not in (None, "")
        their = theirs not in (None, "")
        # Every refusal comes before the first roll: a refused fight must leave no Tactics
        # roll in the transcript or the roll log.
        crew_parts: list[DM] = []
        if ours:
            if ambush == "them":
                raise TableError("A side caught by an ambush makes no Tactics check (p70).")
            seat = str(tactics)
            if seat not in crew:
                raise TableError("tactics is a crew seat in the fight.")
            _char, crew_parts = self._check_parts(seat, "tactics (military)", "INT", [])
        if their:
            if ambush == "crew":
                raise TableError("A side caught by an ambush makes no Tactics check (p70).")
            if isinstance(theirs, bool) or not isinstance(theirs, int) or not -6 <= theirs <= 10:
                raise TableError("their_tactics is their leader's Tactics plus INT DM, -6 to 10.")
        if ours:
            seat = str(tactics)
            got = self._engine_check(crew_parts, seat, self._name(seat), "Tactics (military)")
            out["crew"] = (DM("Tactics", got.effect),)
        if their:
            parts = [DM("their Tactics", theirs)] if theirs else []
            got = self._engine_check(parts, "gm", "Their leader", "Tactics (military)")
            out["them"] = (DM("Tactics", got.effect),)
        return out

    def _engine_check(self, parts: Sequence[DM], seat: str, who: str, skill: str) -> Check:
        got = checks.check(d.throw(2, self.rng), parts, Difficulty.AVERAGE)
        entry = {
            "t": "roll",
            "seat": seat,
            "roll": "check",
            "who": who,
            "skill": skill,
            "difficulty": Difficulty.AVERAGE.label,
            **got.to_dict(),
            "why": "Tactics as the fight opens",
            "picked_by": "engine",
            # Rolled by the rules, not called by the referee: its pacing never counts it.
            "by_rule": True,
        }
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        return got

    def _make_npc(self, raw: Mapping[str, Any], taken: set[str]) -> dict[str, Any]:
        name = " ".join(str(raw.get("name", "")).split())[:80]
        if not name:
            raise TableError("Each NPC needs a name.")
        # A roster NPC comes with the stats and wounds the runner read from the roster.
        made = dict(raw["stats"]) if isinstance(raw.get("stats"), Mapping) else npc_stats(raw, name)
        base = _NPC_ID.sub("-", name.lower()).strip("-")[:30] or "npc"
        npc_id, n = base, 2
        while npc_id in taken or npc_id in {s["seat"] for s in self.state["seats"]}:
            npc_id, n = f"{base}-{n}", n + 1
        out = {
            "id": npc_id,
            "name": name,
            "chars": made["chars"],
            "armour": made["armour"],
            "attack_dm": made["attack_dm"],
            "weapon": made["weapon"],
            "melee": int(made.get("melee") or 0),
        }
        if made.get("hits"):
            out["hits"] = int(made["hits"])
            out["hits_now"] = int(made.get("hits_now", made["hits"]))
            got = fight.Hits(out["hits"], out["hits_now"])
            out["out"], out["dead"] = got.unconscious or got.dead, got.dead
        if raw.get("roster"):
            out["roster"] = str(raw["roster"])
        return out

    def roster_outcomes(self) -> list[dict[str, Any]]:
        """The fight's roster NPCs as they stand, for the runner to write back at its end
        (`TRAVELLER_TABLE_MEMORY_PLAN.md` §1): a wound outlasts the fight."""
        return [
            {
                "roster": n["roster"],
                "chars": n["chars"],
                "dead": bool(n.get("dead")),
                **({"hits_now": n["hits_now"]} if n.get("hits") else {}),
            }
            for n in (self.state.get("combat") or {}).get("npcs") or []
            if n.get("roster")
        ]

    def _initiative(
        self, cid: str, name: str, body: Characteristics, side: Sequence[DM]
    ) -> dict[str, Any]:
        char = "DEX" if body.dm("DEX") >= body.dm("INT") else "INT"
        parts = [DM(f"{char} {body.current(char)}", body.dm(char)), *side]
        got = checks.check(d.throw(2, self.rng), parts, Difficulty.AVERAGE)
        entry = {
            "t": "roll",
            "seat": cid if cid in {s["seat"] for s in self.crew()} else "gm",
            "roll": "initiative",
            "who": name,
            **got.to_dict(),
            "picked_by": "engine",
        }
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        return {"id": cid, "name": name, "initiative": got.effect, "dex": body.current("DEX")}

    def next_round(self) -> str:
        found = self._combat()
        found["round"] += 1
        if found["round"] == 2 and any(c.get("first_round") for c in found["order"]):
            for c in found["order"]:
                c["initiative"] -= c.pop("first_round", 0)
            found["order"].sort(key=lambda c: (c["initiative"], c["dex"]), reverse=True)
        now = found["round"]
        woke = []
        for who, until in list((found.get("stunned") or {}).items()):
            if int(until) < now:
                del found["stunned"][who]
                woke.append(self._combatant_name(who))
        for who, dive in list((found.get("diving") or {}).items()):
            if int(dive["lost"]) < now:
                del found["diving"][who]
        self._change("combat", None, {"round": now})
        back = f" Back from the stun: {', '.join(woke)}." if woke else ""
        return f"Round {now} begins, in the same order.{back}"

    def _combatant_name(self, who: str) -> str:
        if self._is_seat(who):
            return self._name(who)
        return next((n["name"] for n in self._combat()["npcs"] if n["id"] == who), who)

    def end_combat(self, summary: str) -> str:
        self._combat()
        self.state["combat"] = None
        self._change("combat", None, {"ended": str(summary).strip()[:500]})
        return "The fight is over."

    def _target(self, target: str) -> tuple[str, str]:
        """(id, name) of a crew seat or a combatant."""
        t = str(target).strip()
        if any(s["seat"] == t for s in self.crew()):
            return t, self._name(t)
        npc = self._npc(t)
        return npc["id"], npc["name"]

    def attack(
        self,
        attacker: str,
        target: str,
        damage: str,
        why: str,
        *,
        skill: str = "gun combat",
        characteristic: str = "DEX",
        range_band: str | None = None,
        dms: Any = None,
        armour: int | None = None,
        ap: int = 0,
        melee: bool = False,
        boon: Any = False,
        bane: Any = False,
        reaction: str | None = None,
        aim: Any = 0,
        cover: Any = None,
        prone: Any = False,
        fire: str | None = None,
        auto: Any = 0,
        hiding: Any = False,
        stun: Any = False,
        second: Any = "STR",
        laser: Any = False,
        bulky: Any = None,
        dual: Any = False,
        target_moved_m: Any = None,
        smart_tl: Any = None,
        target_tl: Any = None,
        break_away: Any = False,
        laser_sight: Any = False,
        distance_m: Any = None,
        weapon_range_m: Any = None,
        scope: Any = False,
        blast: Any = None,
        extra_targets: Any = None,
    ) -> str:
        """An attack (p71): a check with the weapon's skill, then on a hit its damage dice plus
        the Effect (ten times the dice and no Effect for a destructive weapon), less the
        target's armor, off END first (p74). The book's own modifiers (range, aiming, cover, a
        prone or fast target, the target's dodge, parry or dive, burst and full-auto fire, a
        Bulky weapon, two weapons, Smart rounds, a foe breaking away) are the engine's, named on
        the roll; `dms` is only for what the book leaves to the referee. A Stun weapon only
        takes END (p75); a Blast weapon's one damage roll lands on everyone in its radius."""
        found = self._combat()
        expr = _damage_dice(damage)
        target_id, target_name = self._target(target)
        if target_id == attacker:
            raise TableError("An attacker cannot target themself.")
        melee = _flag(melee)
        stun = _flag(stun)
        if stun and expr.destructive:
            raise TableError("A destructive weapon is no stunner.")
        extra = _dms(dms)
        _armour(armour, ap)
        second = _second(second)
        self._may_act(attacker)
        shot = self._fire(fire, auto, aim, melee)
        band, close = self._range(range_band, distance_m, weapon_range_m, scope, aim, melee)
        if band is not None:
            extra.insert(0, band)
        kind = fold(str(reaction)) if reaction else None
        also = self._blast(blast, extra_targets, target_id, kind, shot, melee)
        for hit in [target_id, *(also or [])]:
            if not self._is_seat(hit) and self._npc(hit).get("hits"):
                # Refused before the roll: the hit would land after the dice are on the table.
                _refuse_for_animal(self._npc(hit), bool(stun), None)
        book, cover_armour, dive = self._attack_dms(
            target_id,
            melee,
            shot,
            aim,
            cover,
            prone,
            kind,
            close=close,
            hiding=_flag(hiding),
            laser_sight=_flag(laser_sight),
        )
        book += self._weapon_dms(
            attacker, bulky, dual, aim, target_moved_m, smart_tl, target_tl, break_away
        )
        reacted = target_id if kind in ("dodge", "parry") else None
        info = {
            "target": target_id,
            "target_name": target_name,
            "damage": str(damage),
            "armour": armour,
            "cover_armour": cover_armour,
            "ap": ap,
            "melee": melee,
            "burst": shot.damage_bonus,
            "left": shot.attacks - 1,
            "reacted": reacted,
            "stun": stun,
            "second": second,
            "laser": _flag(laser),
        }
        if also is not None:
            info["blast"] = int(blast)
            info["also"] = also
        if shot.rounds_used > 1:
            info["fire"] = "burst" if shot.attacks == 1 else "full auto"
        diving = found.setdefault("diving", {})
        before = diving.get(target_id)
        if dive is not None:
            # In place before the roll, so its armor stands when the hit lands at once.
            diving[target_id] = dive
        try:
            said = self._attack_roll(
                attacker, target_id, info, skill, characteristic, why, [*book, *extra], boon, bane
            )
        except TableError:
            if dive is not None:
                if before is None:
                    diving.pop(target_id, None)
                else:
                    diving[target_id] = before
            raise
        return said

    def _attack_roll(
        self,
        attacker: str,
        target_id: str,
        info: dict[str, Any],
        skill: str,
        characteristic: str,
        why: str,
        dms: list[DM],
        boon: Any,
        bane: Any,
    ) -> str:
        found = self._combat()
        reacted = info["reacted"]
        if self._is_seat(attacker):
            # Charged once the attack is accepted, so a refused call costs the defender nothing.
            said = self.call_for_check(
                attacker,
                skill,
                characteristic,
                Difficulty.AVERAGE,
                why,
                dms=dms,
                boon=boon,
                bane=bane,
                attack=info,
            )
            self._charge_reaction(reacted)
            found.setdefault("acted", {})[attacker] = found["round"]
            return said
        npc = self._npc(attacker)
        if self._down(attacker):
            raise TableError(f"{npc['name']} is out of the fight.")
        if self.pending is not None and self.pending["type"] == "roll":
            raise TableError("A roll is already waiting; let it land first.")
        parts = [DM(f"{npc['name']}'s attack", int(npc["attack_dm"]))] if npc["attack_dm"] else []
        parts += [*self._npc_wound_dms(npc, characteristic), *dms]
        parts += self._reaction_cost(attacker)
        self._pay_reactions(attacker)
        found.setdefault("acted", {})[attacker] = found["round"]
        pending = {
            "type": "roll",
            "seat": attacker,
            "roll": "attack",
            "skill": None,
            "characteristic": None,
            "difficulty": Difficulty.AVERAGE.label,
            "target": int(Difficulty.AVERAGE),
            "dms": [{"source": p.source, "value": p.value} for p in parts],
            "boon": _flag(boon),
            "bane": _flag(bane),
            "why": str(why).strip()[:1000],
            "attack": info,
        }
        for _ in range(int(info["left"]) + 1):
            if self._down(target_id):
                break
            # Every attack is dodged on its own, and each dodge costs the defender (p72).
            self._charge_reaction(reacted)
            self._resolve_npc_attack(pending, npc)
        return self._last_result()

    def _npc_wound_dms(self, npc: Mapping[str, Any], characteristic: str) -> list[DM]:
        """The attack DM was set unhurt; a characteristic damage has lowered lowers it with its
        DM (p74, errata: the impaired DM is used until healed). An animal's Hits change none."""
        if npc.get("hits"):
            return []
        try:
            key = char_name(characteristic or "DEX")
        except RuleError as exc:
            raise TableError(str(exc)) from None
        body = Characteristics.from_dict(npc["chars"])
        shift = body.dm(key) - char_dm(body.full[key])
        return [DM(f"{key} {body.current(key)} (hurt)", shift)] if shift else []

    def _may_act(self, who: str) -> None:
        """One who dove for cover forgoes their next actions (p73): the rest of the round if
        they had not acted yet, else the whole next round."""
        found = self._combat()
        dive = (found.get("diving") or {}).get(who)
        if dive is not None and int(found["round"]) <= int(dive["lost"]):
            raise TableError(
                f"{self._combatant_name(who)} dove for cover and forgoes their next actions (p73)."
            )

    def _range(
        self,
        range_band: str | None,
        distance_m: Any,
        weapon_range_m: Any,
        scope: Any,
        aim: int,
        melee: bool,
    ) -> tuple[DM | None, bool]:
        """The range DM, from a band the referee names or from the distance and the weapon's
        range: past 100 meters a shot is Extreme unless a Scope weapon aimed (p73, p75)."""
        if distance_m is None:
            if weapon_range_m is not None or _flag(scope):
                raise TableError("weapon_range_m and scope go with distance_m.")
            if not range_band:
                return None, melee
            try:
                band = fight.range_dm(range_band)
            except RuleError as exc:
                raise TableError(str(exc)) from None
            return band, melee or fold(str(range_band)) == fight.Range.CLOSE_COMBAT.value
        if range_band:
            raise TableError("Give range_band or distance_m, not both.")
        if isinstance(distance_m, bool) or not isinstance(distance_m, int | float):
            raise TableError("distance_m is the meters to the target.")
        if not 0 <= distance_m <= DISTANCE_MAX_M:
            raise TableError(f"distance_m is 0 to {DISTANCE_MAX_M:,} meters.")
        if not melee and weapon_range_m is None:
            raise TableError("With distance_m, give the weapon's Range in weapon_range_m.")
        if weapon_range_m is not None and (
            isinstance(weapon_range_m, bool)
            or not isinstance(weapon_range_m, int)
            or not 1 <= weapon_range_m <= DISTANCE_MAX_M
        ):
            raise TableError(f"weapon_range_m is the weapon's Range, 1 to {DISTANCE_MAX_M:,}.")
        try:
            where = fight.weapon_range(
                None if melee else weapon_range_m, distance_m, scope=_flag(scope), aimed=aim > 0
            )
            band = fight.range_dm(where)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        return band, where is fight.Range.CLOSE_COMBAT

    def _blast(
        self,
        blast: Any,
        extra_targets: Any,
        target: str,
        reaction: str | None,
        shot: fight.Fire,
        melee: bool,
    ) -> list[str] | None:
        """Blast X (p75): the hit's damage lands on everyone within X meters, nobody may dodge
        it, though anyone may dive for cover. The others caught are `extra_targets`."""
        if blast in (None, 0, False, ""):
            if extra_targets:
                raise TableError("extra_targets are for a Blast weapon; give its blast.")
            return None
        if isinstance(blast, bool) or not isinstance(blast, int) or not 1 <= blast <= BLAST_MAX_M:
            raise TableError(f"blast is the weapon's Blast trait, 1 to {BLAST_MAX_M} meters.")
        if melee or shot.rounds_used > 1:
            raise TableError("A Blast weapon is one shot or throw, not a blow or a burst.")
        if reaction == "dodge":
            raise TableError("Nobody can dodge a Blast weapon; they may dive for cover (p75).")
        raw = extra_targets or []
        if not isinstance(raw, list) or len(raw) > NPCS_MAX + 4:
            raise TableError("extra_targets lists the others within the blast.")
        out: list[str] = []
        for x in raw:
            got, _name = self._target(str(x))
            if got == target or got in out:
                raise TableError("Name each one caught in the blast once.")
            out.append(got)
        return out

    def _weapon_dms(
        self,
        attacker: str,
        bulky: Any,
        dual: Any,
        aim: int,
        moved: Any,
        smart_tl: Any,
        target_tl: Any,
        break_away: Any,
    ) -> list[DM]:
        """The weapon's and the moment's own DMs (p71, p73, p75)."""
        out: list[DM] = []
        if bulky not in (None, False, ""):
            kind = fold(str(bulky))
            if kind not in ("bulky", "very bulky"):
                raise TableError("bulky is 'bulky' or 'very bulky', the weapon's trait.")
            if self._is_seat(attacker):
                strength = self.body(attacker).current("STR")
            else:
                strength = Characteristics.from_dict(self._npc(attacker)["chars"]).current("STR")
            got = fight.bulky_dm(strength, very_bulky=kind == "very bulky")
            if got is not None:
                out.append(got)
        if _flag(dual):
            if aim:
                raise TableError("With a weapon in each hand, neither can aim (p75).")
            out.append(fight.dual_weapons_dm())
        if moved not in (None, ""):
            if isinstance(moved, bool) or not isinstance(moved, int | float):
                raise TableError("target_moved_m is the meters the target moved this round.")
            if not 0 <= moved <= DISTANCE_MAX_M:
                raise TableError(f"target_moved_m is 0 to {DISTANCE_MAX_M:,}.")
            fast = fight.fast_target_dm(moved)
            if fast is not None:
                out.append(fast)
        if smart_tl is not None or target_tl is not None:
            tls = []
            for label, v in (("smart_tl", smart_tl), ("target_tl", target_tl)):
                if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= inventory.TL_MAX:
                    raise TableError(f"Smart rounds need {label}, a tech level 0 to 33.")
                tls.append(v)
            out.append(fight.smart_dm(tls[0], tls[1]))
        if _flag(break_away):
            out.append(fight.break_away_dm())
        return out

    def _fire(self, fire: str | None, auto: Any, aim: Any, melee: bool) -> fight.Fire:
        if isinstance(auto, bool) or not isinstance(auto, int) or not 0 <= auto <= AUTO_MAX:
            raise TableError(f"auto is the weapon's Auto trait, 0 to {AUTO_MAX}.")
        if isinstance(aim, bool) or not isinstance(aim, int) or not 0 <= aim <= fight.AIM_MAX:
            raise TableError(f"aim is the Minor Actions spent aiming, 0 to {fight.AIM_MAX}.")
        try:
            shot = fight.fire(fire or "single", auto)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        if shot.rounds_used > 1 and melee:
            raise TableError("Burst and full-auto fire are for guns, not blows.")
        if shot.rounds_used > 1 and aim:
            raise TableError("Aim is thrown away firing a burst or full auto (p75).")
        return shot

    def _attack_dms(
        self,
        target: str,
        melee: bool,
        shot: fight.Fire,
        aim: int,
        cover: Any,
        prone: Any,
        reaction: str | None,
        *,
        close: bool,
        hiding: bool,
        laser_sight: bool,
    ) -> tuple[list[DM], int, dict[str, Any] | None]:
        """The book's own DMs on an attack, the armour a named kind of cover adds to a target
        hiding wholly behind it and not attacking (p74), and a dive for cover the target makes
        now (p73), which stands against every shot at them this round."""
        dms: list[DM] = []
        aimed = fight.aim_dm(aim, laser_sight=laser_sight, auto_fire=shot.attacks > 1)
        if aimed is not None:
            dms.append(aimed)
        shot_at = not (melee or close)
        dive: dict[str, Any] | None = None
        held = self._diving_now(target)
        if reaction == "dive":
            if not shot_at:
                raise TableError("A dive for cover is from shots only, not in close combat (p73).")
            if held is None:
                dive = self._new_dive(target, cover)
                held = dive
        cover_armour = 0
        if cover not in (None, False, "") and reaction != "dive":
            if melee:
                raise TableError("Cover counts against shots, not blows in close combat.")
            dms.append(fight.cover_dm())
            named = isinstance(cover, str) and fold(cover) not in ("yes", "true", "cover")
            if hiding and not named:
                raise TableError("A hiding target names its cover, such as stone wall.")
            if hiding and named:
                try:
                    cover_armour = fight.cover_armour([cover])
                except RuleError as exc:
                    raise TableError(str(exc)) from None
        if held is not None and shot_at:
            dms.append(DM("target diving for cover", int(held["dm"])))
        elif _flag(prone) and not melee:
            dms.append(fight.prone_dm())
        if reaction and reaction != "dive":
            dms.append(self._react(target, reaction, close))
        return dms, cover_armour, dive

    def _diving_now(self, who: str) -> dict[str, Any] | None:
        found = self._combat()
        dive = (found.get("diving") or {}).get(who)
        return dive if dive is not None and int(dive["round"]) == int(found["round"]) else None

    def _new_dive(self, target: str, cover: Any) -> dict[str, Any]:
        """A dive behind cover within 1.5 m is DM-2 and that cover's armor; with nothing to dive
        behind, only the prone DM-1 (p73)."""
        if self._down(target):
            raise TableError("A target who is out of the fight cannot react.")
        found = self._combat()
        now = int(found["round"])
        armour = 0
        if isinstance(cover, str) and fold(cover) not in ("", "yes", "true", "cover"):
            try:
                armour = fight.cover_armour([cover])
            except RuleError as exc:
                raise TableError(str(exc)) from None
        acted = (found.get("acted") or {}).get(target) == now
        return {
            "round": now,
            "dm": fight.dive_dm(cover not in (None, False, "")).value,
            "armour": armour,
            "lost": now + 1 if acted else now,
        }

    def _dive_armour(self, who: str) -> int:
        held = self._diving_now(who)
        return int(held["armour"]) if held else 0

    def _react(self, target: str, kind: str, close: bool) -> DM:
        """The target dodges or parries (p72): the attacker takes the defender's DM, and the
        defender pays DM-1 on their own next action for each reaction."""
        if self._down(target):
            raise TableError("A target who is out of the fight cannot react.")
        if kind == "dodge":
            if self._is_seat(target):
                body = self.body(target)
                athletics = skills_of(self._sheet(target)).level("athletics (dexterity)")
            else:
                body = Characteristics.from_dict(self._npc(target)["chars"])
                athletics = None
            got = fight.dodge_dm(body.current("DEX"), athletics)
        elif kind == "parry":
            # p73: in close combat a pistol can be knocked aside too.
            if not close:
                raise TableError("Only an attack in close combat can be parried; dodge a shot.")
            if self._is_seat(target):
                held = skills_of(self._sheet(target))
                levels = [held.base.get("melee")] + list(
                    held.specialities.get("melee", {}).values()
                )
                level = max((v for v in levels if v is not None), default=None)
            else:
                level = int(self._npc(target).get("melee") or 0)
            got = fight.parry_dm(level)
        else:
            raise TableError("reaction is dodge, parry or dive.")
        return got

    def _charge_reaction(self, target: str | None) -> None:
        found = self.state.get("combat")
        if target is None or not found:
            return
        taken = found.setdefault("reactions", {})
        taken[target] = int(taken.get(target, 0)) + 1

    def _reaction_cost(self, who: str) -> list[DM]:
        """A combatant who reacted pays for it on their next action, and only that one: read
        here, and paid (`_pay_reactions`) once that action is accepted."""
        found = self.state.get("combat")
        if not found:
            return []
        cost = fight.reactions_dm(int(found.get("reactions", {}).get(who, 0)))
        return [cost] if cost else []

    def _pay_reactions(self, who: str) -> None:
        found = self.state.get("combat")
        if found:
            found.get("reactions", {}).pop(who, None)

    def _is_seat(self, who: str) -> bool:
        return any(s["seat"] == who for s in self.crew())

    def _next_auto(self, seat: str, pending: Mapping[str, Any], attack: Mapping[str, Any]) -> None:
        """Full auto is the weapon's Auto score in attacks (p75): the next follows at once, at
        the same target, on the same DMs, until the target is down or the attacks run out. A
        target dodging dodges each one, at the cost of a reaction each (p72); a reaction the
        attacker owes stays on all of them, as the cost of their one action."""
        if not self.state.get("combat"):
            return
        target = str(attack["target"])
        if self._down(target) or self.out(seat):
            return
        nxt = {**attack, "left": int(attack["left"]) - 1}
        again = {k: v for k, v in pending.items() if k not in ("id", "attack", "dms", "picked")}
        again["dms"] = list(pending["dms"])
        self._wait_on({**again, "attack": nxt, "picked": 0})
        self._charge_reaction(attack.get("reacted"))
        if not self.picks_own_dice(seat):
            self._resolve_check(
                self.state["pending"], d.throw(int(again["pool"]), self.rng), "engine"
            )

    def _resolve_npc_attack(self, pending: dict[str, Any], npc: dict[str, Any]) -> None:
        pool = checks.dice_needed(boon=pending["boon"], bane=pending["bane"])
        parts = [DM(p["source"], int(p["value"])) for p in pending["dms"]]
        got = checks.check(
            d.throw(pool, self.rng),
            parts,
            int(pending["target"]),
            boon=pending["boon"],
            bane=pending["bane"],
        )
        attack = pending["attack"]
        entry = {
            "t": "roll",
            "seat": "gm",
            "roll": "attack",
            "who": npc["name"],
            "difficulty": pending["difficulty"],
            "target_id": attack["target"],
            "target_name": attack["target_name"],
            **got.to_dict(),
            "why": pending["why"],
            "picked_by": "engine",
        }
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        if got.succeeded:
            body = Characteristics.from_dict(npc["chars"])
            self._hit(None, attack, got, melee_str=body.current("STR") if attack["melee"] else None)

    def _hit(
        self,
        seat: str | None,
        attack: Mapping[str, Any],
        got: Check,
        *,
        melee_str: int | None = None,
    ) -> None:
        if seat is not None and attack.get("melee"):
            melee_str = self.body(seat).current("STR")
        expr = d.parse(str(attack["damage"]))
        faces = d.throw(expr.faces_needed, self.rng)
        try:
            dealt = fight.damage(
                str(attack["damage"]),
                faces,
                got,
                melee_str=melee_str,
                burst=int(attack.get("burst") or 0),
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        # A Blast weapon's one roll lands on everyone caught, each behind their own armor.
        targets = [str(attack["target"]), *(str(x) for x in attack.get("also") or [])]
        for i, target in enumerate(targets):
            hiding = int(attack.get("cover_armour") or 0) if i == 0 else 0
            dive = 0 if attack.get("melee") else self._dive_armour(target)
            self._take(
                target,
                dealt.total,
                armour=attack.get("armour") if i == 0 else None,
                ap=int(attack.get("ap") or 0),
                effect=got.effect,
                stun=bool(attack.get("stun")),
                second=str(attack.get("second") or "STR") if i == 0 else "STR",
                dice=list(dealt.rolled.dice),
                dice_total=dealt.rolled.total,
                expr=dealt.rolled.expr,
                bonuses=[{"source": b.source, "value": b.value} for b in dealt.bonuses],
                by=seat,
                # Only the best cover counts (p74).
                cover_armour=max(hiding, dive),
                laser=bool(attack.get("laser")),
            )

    def _take(
        self,
        target: str,
        raw: int,
        *,
        armour: int | None,
        ap: int = 0,
        effect: int = 0,
        stun: bool = False,
        second: str = "STR",
        dice: list[int] | None = None,
        dice_total: int | None = None,
        expr: str = "",
        bonuses: list[dict[str, Any]] | None = None,
        by: str | None = None,
        why: str = "",
        cover_armour: int = 0,
        laser: bool = False,
        worn: bool = True,
        only: str | None = None,
    ) -> dict[str, Any]:
        """Damage on one target. `worn`: with no `armour` given, the armor they wear counts (an
        attack); else none does (a fall, a disease, radiation). `only`: the one characteristic
        a hazard takes (a neurotoxin's INT), in place of END then STR or DEX."""
        is_seat = any(s["seat"] == target for s in self.crew())
        npc = None if is_seat else self._npc(target)
        if armour is None:
            if not worn:
                armour = 0
            elif is_seat:
                armour = self.worn_armour(target, laser=laser)
            else:
                armour = int(npc.get("armour") or 0) if npc is not None else 0
        armour += cover_armour
        points = fight.after_armour(raw, armour, ap=ap, effect=effect)
        if npc is not None and npc.get("hits"):
            return self._take_hits(
                npc, raw, points, armour, ap, stun, only, dice, dice_total, expr, bonuses, by, why
            )
        body = self.body(target) if is_seat else Characteristics.from_dict(npc["chars"])  # type: ignore[index]
        try:
            if stun:
                hurt = fight.stun(body, points)
            elif only is not None:
                got = body.lose(only, points)
                hurt = fight.Wound(
                    {only: got} if got else {}, fight.unconscious(body), fight.dead(body)
                )
            else:
                hurt = fight.wound(body, points, second=second)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        found = self.state.get("combat")
        if hurt.stunned_rounds and found:
            # Out until that many whole rounds after this one have passed (p75). A lighter second
            # stun can't cut short the longer one already running.
            stunned = found.setdefault("stunned", {})
            until = int(found["round"]) + hurt.stunned_rounds
            stunned[target] = max(until, int(stunned.get(target, until)))
        if is_seat:
            # Hurt again, a Traveller who came round goes back under if a characteristic is
            # still at 0.
            # Stun is no wound, so it leaves the first aid already given standing.
            if points:
                self._sheet(target).pop("awake", None)
                if not stun:
                    self._sheet(target).pop("first_aid", None)
            self._put_body(target, body)
        else:
            assert npc is not None
            npc["chars"] = body.to_dict()
            npc["out"] = hurt.unconscious or hurt.dead
            npc["dead"] = hurt.dead
        entry = {
            "t": "roll",
            "seat": by if by is not None else "gm",
            "roll": "damage",
            "target_id": target,
            "target_name": self._name(target) if is_seat else npc["name"],  # type: ignore[index]
            "dice": dice or [],
            "expr": expr,
            "bonuses": bonuses or [],
            # What the dice came to before bonuses (a D3 halves its faces), or null for damage
            # set without dice: `raw` is floored at 0 after a negative DM, so it can't stand in.
            "dice_total": dice_total,
            "raw": raw,
            "armour": armour,
            "ap": ap,
            "points": points,
            "stun": stun,
            "taken": hurt.taken,
            "upp": body.upp(),
            "unconscious": hurt.unconscious,
            "dead": hurt.dead,
            "why": why[:500],
            "picked_by": "engine",
        }
        if hurt.stunned_rounds and found:
            entry["stunned_rounds"] = hurt.stunned_rounds
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        if is_seat and (hurt.unconscious or hurt.dead or self._stunned(target)):
            self._fell(target)
        return entry

    def _take_hits(
        self,
        npc: dict[str, Any],
        raw: int,
        points: int,
        armour: int,
        ap: int,
        stun: bool,
        only: str | None,
        dice: list[int] | None,
        dice_total: int | None,
        expr: str,
        bonuses: list[dict[str, Any]] | None,
        by: str | None,
        why: str,
    ) -> dict[str, Any]:
        """An animal takes all its damage off Hits (p80)."""
        _refuse_for_animal(npc, stun, only)
        start = int(npc["hits"])
        now = max(-start, int(npc.get("hits_now", start)) - points)
        got = fight.Hits(start, now)
        npc.update(
            hits_now=now,
            out=got.unconscious or got.dead,
            dead=got.dead,
            driven_off=got.driven_off,
            destroyed=got.destroyed,
        )
        entry = {
            "t": "roll",
            "seat": by if by is not None else "gm",
            "roll": "damage",
            "target_id": npc["id"],
            "target_name": npc["name"],
            "dice": dice or [],
            "expr": expr,
            "bonuses": bonuses or [],
            "dice_total": dice_total,
            "raw": raw,
            "armour": armour,
            "ap": ap,
            "points": points,
            "stun": False,
            "taken": {"Hits": points} if points else {},
            "upp": "",
            "hits": start,
            "hits_left": now,
            "driven_off": got.driven_off,
            "destroyed": got.destroyed,
            "unconscious": got.unconscious and not got.dead,
            "dead": got.dead,
            "why": why[:500],
            "picked_by": "engine",
        }
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        return entry

    def _fell(self, seat: str) -> None:
        pending = self.pending
        if pending is not None and pending["seat"] == seat:
            self.state["pending"] = None
        if seat in self._t["round"]:
            self._t["round"].remove(seat)

    def apply_damage(
        self,
        target: str,
        points: Any,
        why: str,
        *,
        armour: int | None = None,
        stun: bool = False,
        second: Any = "STR",
        dice: Any = None,
        characteristic: Any = None,
        rads: Any = None,
        grapple_effect: Any = None,
    ) -> str:
        """Damage from anything but an attack roll (p74-78): a fall, fire, vacuum, a disease or
        poison, radiation, a grapple's damage. Give `dice` and the engine rolls them. Armor
        counts only when given: it never stops a fall, a disease, a poison, suffocation or
        radiation (p76-78), and a grapple's damage ignores it (p75)."""
        given = [x for x in (points, dice, grapple_effect) if x not in (None, "")]
        if rads not in (None, ""):
            if given or armour is not None or _flag(stun) or characteristic:
                raise TableError("rads goes alone: the engine rolls what the dose does (p77).")
            return self._irradiate(target, rads, str(why))
        if len(given) != 1:
            raise TableError("Give exactly one of points, dice, grapple_effect or rads.")
        if not str(why).strip():
            raise TableError("Say what caused the damage.")
        _armour(armour, 0)
        second = _second(second)
        if not any(s["seat"] == target for s in self.crew()) and not self.state.get("combat"):
            raise TableError(f"{target!r} is not a crew seat.")
        only = None
        if characteristic not in (None, ""):
            try:
                only = char_name(str(characteristic))
            except RuleError as exc:
                raise TableError(str(exc)) from None
            if _flag(stun):
                raise TableError("Stun only comes off END; leave characteristic out.")
        if not self._is_seat(target) and self._npc(target).get("hits"):
            # Refused before any dice: a refused call must leave no roll behind.
            _refuse_for_animal(self._npc(target), _flag(stun), only)
        rolled: d.Rolled | None = None
        if grapple_effect not in (None, ""):
            if (
                isinstance(grapple_effect, bool)
                or not isinstance(grapple_effect, int)
                or not -6 <= grapple_effect <= 20
            ):
                raise TableError("grapple_effect is the winning Melee check's Effect, -6 to 20.")
            if armour:
                raise TableError("A grapple's damage ignores armor (p75).")
            points = fight.grapple_damage(grapple_effect)
            if points <= 0:
                return "The grapple does no damage."
        elif dice not in (None, ""):
            expr = _damage_dice(dice)
            rolled = d.read(expr, d.throw(expr.faces_needed, self.rng))
            points = rolled.total
            if points <= 0:
                return f"The {rolled.expr} came to {points} ({list(rolled.dice)}): no damage."
        elif isinstance(points, bool) or not isinstance(points, int) or not 0 < points <= 200:
            raise TableError("points is a whole number of damage, 1 to 200.")
        self._take(
            target,
            int(points),
            armour=armour,
            stun=_flag(stun),
            second=second,
            why=str(why),
            worn=False,
            only=only,
            dice=list(rolled.dice) if rolled else None,
            dice_total=rolled.total if rolled else None,
            expr=rolled.expr if rolled else "",
        )
        return self._last_result()

    def _irradiate(self, seat: str, rads: Any, why: str) -> str:
        """A dose of rads (p77): what it does at once by its size, rolled on the engine's dice,
        and the lifetime total, which takes END for good as it passes each band. Only anti-rad
        drugs take the total down, so the engine only adds."""
        self._crew_seat(seat)
        if not why.strip():
            raise TableError("Say where the rads came from.")
        if isinstance(rads, bool) or not isinstance(rads, int) or not 0 < rads <= RADS_MAX:
            raise TableError(f"rads is the dose after any protection, 1 to {RADS_MAX:,}.")
        sheet = self._sheet(seat)
        if sheet.get("dead"):
            raise TableError(f"{self._name(seat)} is dead.")
        had = int(sheet.get("rads") or 0)
        total = had + rads
        sheet["rads"] = total
        said = [f"{self._name(seat)} takes {rads} rads, {total} in all."]
        lost = fight.rad_end_loss(total) - fight.rad_end_loss(had)
        if lost:
            body = self.body(seat)
            gone = body.reduce("END", lost)
            self._put_body(seat, body)
            said.append(f"Their lifetime dose costs {gone} END for good.")
        self._change("rads", seat, {"rads": rads, "total": total, "end_lost": lost, "why": why})
        count = fight.rad_dice(rads)
        if count:
            rolled = d.roll(f"{count}D", self.rng)
            self._take(
                seat,
                rolled.total,
                armour=0,
                why=f"{why} ({rads} rads)",
                worn=False,
                dice=list(rolled.dice),
                dice_total=rolled.total,
                expr=rolled.expr,
            )
            said.append(self._last_result())
        if fight.RAD_NAUSEA_LOW <= rads <= fight.RAD_NAUSEA_HIGH:
            said.append("Nausea: DM-1 on all their checks until they get medical treatment.")
        return " ".join(said)

    # ---------- healing, money, time ----------

    def heal(
        self,
        seat: str,
        method: str,
        why: str,
        *,
        medic: str | None = None,
        days: Any = 1,
        doctor: str | None = None,
        doctor_medic: Any = None,
        favour: Any = None,
        dms: Any = None,
        boon: Any = False,
        bane: Any = False,
        medikit_tl: Any = None,
        facility_tl: Any = None,
        implant_tl: Any = None,
        billed: Any = False,
    ) -> str:
        """Heal a Traveller the way the book does (p78-79), never by a number the referee picks.
        First aid and surgery are the medic's Medic check, rolled here (the owner picks his own
        dice), and its Effect is what heals; medical care and rest run day by day on the
        engine's dice and move the clock; an hour's rest clears stun; an unconscious Traveller
        tries to come round once a minute. The engine adds the book's own DMs (a medikit on
        first aid, p109; an implant ahead of the facility on surgery, p78) and, at a hospital
        that bills, takes its fee from the patient (p108)."""
        self._crew_seat(seat)
        if self._sheet(seat).get("dead"):
            raise TableError(f"{self._name(seat)} is dead.")
        if not str(why).strip():
            raise TableError("Say what heals them and where.")
        kind = " ".join(str(method).lower().replace("_", " ").split())
        if kind not in HEAL_METHODS:
            raise TableError(f"method is one of {', '.join(HEAL_METHODS)}.")
        kit = _tl(medikit_tl, "medikit_tl")
        facility = _tl(facility_tl, "facility_tl")
        implant = _tl(implant_tl, "implant_tl")
        if kit is not None and kind != "first aid":
            raise TableError("A medikit's DM is for first aid (p109).")
        if implant is not None and kind != "surgery":
            raise TableError("An implant's DM is for surgery, which a facility's TL goes with.")
        if implant is not None and facility is None:
            raise TableError("Give facility_tl too: the DM is the TLs the implant is ahead.")
        bill = _flag(billed)
        if bill and (kind not in ("surgery", "medical care") or facility is None):
            raise TableError("A hospital bills surgery and medical care, with its facility_tl.")
        if kind in ("first aid", "surgery"):
            extra = _dms(dms)
            if kit is not None and healing.medikit_dm(kit):
                extra = [*extra, DM(f"TL{kit} medikit", healing.medikit_dm(kit))]
            if implant is not None and facility is not None:
                gap = healing.augment_dm(facility, implant)
                if gap:
                    extra = [*extra, DM(f"TL{implant} implant, TL{facility} facility", gap)]
            fee = facility if bill else None
            return self._call_medic(seat, kind, why, medic, favour, extra, boon, bane, fee)
        if self.pending is not None and self.pending["type"] == "roll":
            raise TableError("A roll is already waiting; let it land first.")
        if self.state.get("combat"):
            raise TableError(f"{kind.capitalize()} takes time; end the fight first.")
        if kind == "stun":
            return self._rest_off_stun(seat, why)
        if kind == "wake":
            return self._wake(seat, why)
        if isinstance(days, bool) or not isinstance(days, int) or not 0 < days <= CARE_DAYS_MAX:
            raise TableError(f"days is a whole number 1 to {CARE_DAYS_MAX}.")
        if kind == "medical care":
            doc = self._doctor_dm(seat, doctor, doctor_medic)
            return self._medical_care(seat, why, days, doc, facility if bill else None)
        return self._natural_rest(seat, why, days)

    def _favour(self, raw: Any) -> list[str]:
        if raw in (None, "", []):
            return []
        items = [raw] if isinstance(raw, str) else raw
        if not isinstance(items, list) or len(items) > len(PHYSICAL):
            raise TableError("`favour` lists STR, DEX or END, in the order the patient wants them.")
        try:
            order = [char_name(str(k)) for k in items]
        except RuleError as exc:
            raise TableError(str(exc)) from None
        if any(k not in PHYSICAL for k in order) or len(set(order)) != len(order):
            raise TableError("`favour` lists STR, DEX or END, each once.")
        return order

    def _call_medic(
        self,
        patient: str,
        kind: str,
        why: str,
        medic: str | None,
        favour: Any,
        dms: Any,
        boon: Any,
        bane: Any,
        fee_tl: int | None,
    ) -> str:
        body = self.body(patient)
        if not any(body.wounded(k) > 0 for k in PHYSICAL):
            raise TableError(f"{self._name(patient)} has no wounds to treat.")
        if kind == "first aid" and self._sheet(patient).get("first_aid"):
            raise TableError(
                f"{self._name(patient)} has had first aid for these wounds; surgery, medical care"
                " or rest heals them now."
            )
        if kind == "surgery" and not healing.needs_surgery(body):
            raise TableError(
                "Surgery is for a patient with STR, DEX and END all hurt; first aid or medical"
                " care treats the rest."
            )
        if not medic:
            raise TableError("Name the medic: the crew seat that makes the Medic check.")
        treat = {
            "patient": patient,
            "patient_name": self._name(patient),
            "method": kind,
            "favour": self._favour(favour),
        }
        if fee_tl is not None:
            treat["fee_tl"] = fee_tl
        said = self.call_for_check(
            str(medic),
            MEDIC_SKILL,
            "EDU",
            Difficulty.AVERAGE,
            why,
            dms=dms,
            boon=boon,
            bane=bane,
            treat=treat,
        )
        if self.pending is not None:
            return said
        rolls = [e for e in self.transcript if e.get("t") == "roll"]
        return f"{_roll_words(self.state, rolls[-1])} {self._treat_words(patient)}"

    def _treat_words(self, patient: str) -> str:
        detail = next(
            e["detail"]
            for e in reversed(self.transcript)
            if e.get("kind") == "heal" and e.get("seat") == patient
        )
        said = f"{self._name(patient)} {_points(detail['healed'])}; UPP now {detail['upp']}."
        if detail.get("bill"):
            said = f"{said} {detail['bill']}"
        return f"{said} {self._name(patient)} has died." if detail.get("dead") else said

    def _bill(self, seat: str, amount: int, what: str) -> str:
        """Take a medical bill from the patient's own credits (p108). What they cannot pay is
        left owing, for the referee to settle in the story, rather than refusing the care."""
        path = self._sheet(seat)["lifepath"]
        have = int(path.get("credits") or 0)
        paid = min(have, amount)
        if paid:
            self._sheet(seat)["lifepath"] = {**path, "credits": have - paid}
            self._change("credits", seat, {"credits": have - paid, "by": -paid, "why": what[:300]})
        said = f"{what}: Cr{amount:,}, paid by {self._name(seat)} (Cr{have - paid:,} left)."
        if paid < amount:
            said = f"{said[:-1]}; Cr{amount - paid:,} still owed."
        return said

    def _treated(self, medic: str, treat: Mapping[str, Any], got: Check) -> None:
        """Apply a first aid or surgery check's result to its patient (p78)."""
        patient = str(treat["patient"])
        sheet = self._sheet(patient)
        body = self.body(patient)
        favour = list(treat.get("favour") or [])
        if sheet.get("dead"):
            done: dict[str, int] = {}
        elif got.succeeded:
            done = _restore(body, healing.healable(body, got.effect), favour)
        elif treat["method"] == "surgery":
            lost = _lose(body, healing.SURGERY_FAILURE_BASE - got.effect)
            done = {k: -v for k, v in lost.items()}
            if lost:
                sheet.pop("awake", None)
        else:
            done = {}
        if treat["method"] == "first aid":
            sheet["first_aid"] = True
        self._put_body(patient, body)
        detail: dict[str, Any] = {
            "method": treat["method"],
            "healed": done,
            "by": self._name(medic),
            "effect": got.effect,
            "upp": body.upp(),
            "dead": bool(self._sheet(patient).get("dead")),
        }
        if treat.get("fee_tl") is not None:
            tl = int(treat["fee_tl"])
            cost = healing.surgery_cost(d.throw(1, self.rng)[0], tl)
            detail["bill"] = self._bill(patient, cost, f"TL{tl} surgery")
        self._change("heal", patient, detail)
        if self.out(patient):
            self._fell(patient)

    def _doctor_dm(self, patient: str, doctor: str | None, doctor_medic: Any) -> tuple[str, int]:
        if doctor:
            self._crew_seat(str(doctor))
            if str(doctor) == patient:
                raise TableError("A patient in care cannot be their own doctor.")
            if self.out(str(doctor)):
                raise TableError(f"{self._name(str(doctor))} is out of the action.")
            held = skills_of(self._sheet(str(doctor))).check_dm(MEDIC_SKILL)
            return self._name(str(doctor)), held
        if isinstance(doctor_medic, bool) or not isinstance(doctor_medic, int):
            raise TableError(
                "Name the doctor: a crew seat, or doctor_medic for a ship's or hospital's doctor"
                " (their Medic level, -3 for none)."
            )
        if not -3 <= doctor_medic <= 6:
            raise TableError("doctor_medic is the doctor's Medic level, -3 to 6.")
        return "the doctor", doctor_medic

    def _medical_care(
        self, seat: str, why: str, days: int, doctor: tuple[str, int], fee_tl: int | None
    ) -> str:
        body = self.body(seat)
        if healing.needs_surgery(body):
            raise TableError(
                f"{self._name(seat)} has STR, DEX and END all hurt: surgery comes before care."
            )
        if not body.damaged():
            raise TableError(f"{self._name(seat)} has nothing that heals that way.")
        done: dict[str, int] = {}
        used = 0
        _add_to(done, {"END (stun)": body.recover_stun()})
        while used < days and body.damaged():
            used += 1
            if healing.can_have_medical_care(body):
                _add_to(done, healing.medical_care_day(body, doctor[1]))
            _add_to(done, healing.mental_healing_day(body))
        self._put_body(seat, body)
        self._advance(used * _UNITS["days"])
        bill = (
            self._bill(seat, healing.care_cost(used, fee_tl), f"{used} day(s) of TL{fee_tl} care")
            if fee_tl is not None
            else ""
        )
        self._change(
            "heal",
            seat,
            {
                "method": "medical care",
                "healed": done,
                "days": used,
                "by": doctor[0],
                "upp": body.upp(),
                "why": _one_line(why, 300),
                **({"bill": bill} if bill else {}),
            },
        )
        said = (
            f"{used} day(s) of care under {doctor[0]}: {self._name(seat)} recovers"
            f" {_points(done)}; UPP now {body.upp()}."
        )
        return f"{said} {bill}" if bill else said

    def _natural_rest(self, seat: str, why: str, days: int) -> str:
        body = self.body(seat)
        if not body.damaged():
            raise TableError(f"{self._name(seat)} has nothing that heals that way.")
        done: dict[str, int] = {}
        faces: list[int] = []
        used = 0
        _add_to(done, {"END (stun)": body.recover_stun()})
        while used < days and body.damaged() and not fight.dead(body):
            used += 1
            if any(body.wounded(k) > 0 for k in PHYSICAL):
                face = None if healing.needs_surgery(body) else d.throw(1, self.rng)[0]
                if face is not None:
                    faces.append(face)
                _add_to(done, healing.natural_healing_day(body, face))
            _add_to(done, healing.mental_healing_day(body))
        if any(v < 0 for v in done.values()):
            self._sheet(seat).pop("awake", None)
        self._put_body(seat, body)
        self._advance(used * _UNITS["days"])
        dead = bool(self._sheet(seat).get("dead"))
        self._change(
            "heal",
            seat,
            {
                "method": "rest",
                "healed": done,
                "days": used,
                "dice": faces,
                "upp": body.upp(),
                "dead": dead,
                "why": _one_line(why, 300),
            },
        )
        said = f"{used} day(s) of rest: {self._name(seat)} {_points(done)}; UPP now {body.upp()}."
        if dead:
            said += f" Untreated, {self._name(seat)} has died."
        elif healing.needs_surgery(body):
            said += " STR, DEX and END are all still hurt: rest does little until surgery."
        return said

    def _rest_off_stun(self, seat: str, why: str) -> str:
        body = self.body(seat)
        back = body.recover_stun()
        if not back:
            raise TableError(f"{self._name(seat)} has no stun to rest off.")
        self._put_body(seat, body)
        self._advance(_UNITS["hours"])
        self._change(
            "heal",
            seat,
            {
                "method": "stun",
                "healed": {"END (stun)": back},
                "upp": body.upp(),
                "why": _one_line(why, 300),
            },
        )
        return f"An hour's rest: {self._name(seat)} shakes off {back} stun; UPP now {body.upp()}."

    def _wake(self, seat: str, why: str) -> str:
        """An END check a minute, +1 for each that failed before (p79), on the engine's dice:
        one call covers the wait, as a referee would sum it up."""
        sheet = self._sheet(seat)
        body = self.body(seat)
        if not self.out(seat):
            raise TableError(f"{self._name(seat)} is not unconscious.")
        tries: list[int] = []
        woke = False
        while len(tries) < WAKE_MINUTES_MAX and not woke:
            extra = healing.waking_dm(len(tries))
            parts = [DM(f"END {body.current('END')}", body.dm("END"))]
            got = checks.check(
                d.throw(2, self.rng), parts + ([extra] if extra else []), int(Difficulty.AVERAGE)
            )
            tries.append(got.total)
            woke = got.succeeded
        if woke:
            sheet["awake"] = True
        self._advance(len(tries) * _UNITS["minutes"])
        self._change(
            "heal",
            seat,
            {
                "method": "wake",
                "healed": {},
                "woke": woke,
                "minutes": len(tries),
                "upp": body.upp(),
                "why": _one_line(why, 300),
            },
        )
        if woke:
            return (
                f"{self._name(seat)} comes round after {len(tries)} minute(s), still hurt"
                f" (UPP {body.upp()}); a characteristic at 0 is DM-3 on its checks."
            )
        return f"{self._name(seat)} is still out after {len(tries)} minutes."

    def _advance(self, seconds: int) -> None:
        clock = self.state["time"]
        clock["seconds"] = int(clock.get("seconds", 0)) + seconds

    def credits(self, seat: str, change: str, amount: int, why: str) -> str:
        """A Traveller's own money, in credits (Cr): earned, paid or spent."""
        self._crew_seat(seat)
        if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < amount < CREDITS_MAX:
            raise TableError("amount is a whole number of credits above 0.")
        path = self._sheet(seat)["lifepath"]
        have = int(path.get("credits") or 0)
        if change == "gain":
            now = have + amount
        elif change == "spend":
            if amount > have:
                raise TableError(f"{self._name(seat)} has only Cr{have:,}.")
            now = have - amount
        else:
            raise TableError("change is gain or spend.")
        self._sheet(seat)["lifepath"] = {**path, "credits": now}
        self._change(
            "credits", seat, {"credits": now, "by": now - have, "why": str(why).strip()[:300]}
        )
        return f"{self._name(seat)} has Cr{now:,}."

    def gear(
        self,
        seat: str,
        change: str,
        item: str,
        why: str,
        *,
        qty: Any = 1,
        cost: Any = None,
    ) -> str:
        """Something a Traveller gains, buys, sells or loses in play, onto their gear log. A buy
        or sale with no cost given is at the pack's list price (half back on a sale). `wear` and
        `take off` put armor they carry on or off: what is worn is what stops a hit."""
        self._crew_seat(seat)
        sheet = self._sheet(seat)
        if fold(str(change)) in WEAR_CHANGES:
            return self._wear(seat, item, fold(str(change)) == "wear", why)
        if sheet.get("dead") and change != "lose":
            # The dead only lose things: what the crew takes from them, what is buried with them.
            raise TableError(f"{self._name(seat)} is dead.")
        found = self._priced(item)
        gear_id = None
        if found is not None:
            # Named by the pack's id or its name: the sheet keeps the name, the log the id.
            item, gear_id = found.name, found.id
        if change in ("buy", "sell") and cost is None:
            if found is None:
                raise TableError(f"Give the cost: the rules list no price for {item!r}.")
            count = qty if isinstance(qty, int) and not isinstance(qty, bool) else 1
            # Halved on the whole sale, as the shop's own sale rounds it (inventory.trade).
            cost = found.cost * count
            if change == "sell":
                cost //= inventory.SELL_SHARE
        try:
            entry = inventory.record(
                sheet,
                str(change),
                str(item),
                gear=gear_id,
                why=str(why),
                where="play",
                at=self.now(),
                qty=qty,
                cost=cost,
                place=self._shop_place(),
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        self._change("gear", seat, _gear_detail(entry))
        worn = sheet.get("worn")
        if worn:
            held = {fold(str(r["name"])) for r in inventory.held(inventory.log_of(sheet))}
            sheet["worn"] = [w for w in worn if fold(str(w)) in held]
        return f"{self._name(seat)}: {_gear_words(entry)}."

    def _wear(self, seat: str, item: str, on: bool, why: str) -> str:
        """Put on or take off a suit of the pack's armor the Traveller carries. Only one suit is
        worn at a time, except armor made to go over another, such as Reflec (p94-95)."""
        sheet = self._sheet(seat)
        name = self._name(seat)
        have = next(
            (
                r
                for r in inventory.held(inventory.log_of(sheet))
                if fold(str(r["name"])) == fold(str(item))
            ),
            None,
        )
        worn = [str(w) for w in sheet.get("worn") or []]
        if not on:
            if have is None or fold(str(have["name"])) not in {fold(w) for w in worn}:
                raise TableError(f"{name} is not wearing {item!r}.")
            sheet["worn"] = [w for w in worn if fold(w) != fold(str(have["name"]))]
            self._change("gear", seat, {"change": "take off", "item": have["name"], "why": why})
            return f"{name} takes off the {have['name']}; armor now {self.worn_armour(seat)}."
        if have is None:
            raise TableError(f"{name} carries no {item!r} to wear.")
        found = self._priced(str(have.get("gear") or "")) or self._priced(str(have["name"]))
        if found is None or found.section != "armour":
            raise TableError(f"{have['name']} is not armor the rules list.")
        if fold(found.name) in {fold(w) for w in worn} or fold(str(have["name"])) in {
            fold(w) for w in worn
        }:
            return f"{name} already wears the {have['name']}."
        stacks = found.stats.get("stacks_with_other_armour") is True
        if not stacks:
            other = [s.name for s in self._suits(seat) if not s.stacks]
            if other:
                raise TableError(f"{name} already wears {other[0]}; take it off first.")
        sheet["worn"] = [*worn, str(have["name"])]
        self._change("gear", seat, {"change": "wear", "item": have["name"], "why": why})
        laser = self.worn_armour(seat, laser=True)
        vs = f" ({laser} against lasers)" if laser != self.worn_armour(seat) else ""
        return f"{name} puts on the {have['name']}; armor now {self.worn_armour(seat)}{vs}."

    def _priced(self, item: str) -> Any:
        if self.rules is None:
            return None
        return inventory.catalogue(self.rules).get(item) or inventory.by_name(self.rules, item)

    def _shop_place(self) -> str:
        trip = self.state.get("shop")
        return str(trip.get("place") or "") if isinstance(trip, dict) else ""

    def open_shop(self, tl: Any, place: str, why: str = "") -> str:
        """A shopping trip: the owner may outfit the crew from the rules' gear list, up to the
        world's tech level, until the referee closes it (owner, 2026-12-12)."""
        if isinstance(tl, bool) or not isinstance(tl, int) or not 0 <= tl <= inventory.TL_MAX:
            raise TableError(f"tl is the world's tech level, 0 to {inventory.TL_MAX}.")
        where = _one_line(place, inventory.PLACE_MAX)
        if not where:
            raise TableError("Say where the crew is shopping.")
        self.state["shop"] = {"tl": tl, "place": where, "opened": self.now().isoformat()}
        said = {"open": True, "tl": tl, "place": where, "why": _one_line(why, 300)}
        self._change("shop", None, said)
        return (
            f"The shop at {where} is open, up to TL{tl}. The players outfit their Travellers"
            " on their own screens; each purchase shows in the story. Close it with shop"
            " open false when the crew moves on."
        )

    def close_shop(self) -> str:
        trip = self.state.get("shop")
        if not isinstance(trip, dict):
            return "No shop is open."
        self.state["shop"] = None
        self._change("shop", None, {"open": False, "place": trip.get("place", "")})
        return "The shop is closed."

    def shop(self, seat: str, change: str, what: str, qty: int) -> dict[str, Any]:
        """A purchase or sale on the open shopping trip, made from the owner's screen."""
        trip = self.state.get("shop")
        if not isinstance(trip, dict):
            raise TableError("No shop is open in this game; ask the referee to take you shopping.")
        if self.rules is None:
            raise TableError("The rules pack isn't on the box, so the shop has nothing to sell.")
        self._crew_seat(seat)
        if self._sheet(seat).get("dead"):
            raise TableError(f"{self._name(seat)} is dead.")
        try:
            entry = inventory.trade(
                self._sheet(seat),
                self.rules,
                change,
                what,
                qty,
                where="play",
                at=self.now(),
                tl=int(trip["tl"]),
                place=str(trip.get("place") or ""),
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        self._change("gear", seat, _gear_detail(entry))
        return entry

    def ship_change(
        self,
        why: str,
        *,
        fuel: int | None = None,
        hull: int | None = None,
        account: int | None = None,
        where: str | None = None,
        repair: str | None = None,
    ) -> str:
        """The crew's ship spends fuel, takes or mends hull damage, pays or earns into its own
        account, or moves: the numbers on the ship sheet are this, never the model's text."""
        if not str(why).strip():
            raise TableError("Say why the ship changes.")
        found = self.state.get("ship")
        if not isinstance(found, dict) or not found.get("name"):
            raise TableError("This game has no ship.")
        try:
            said, applied = ship_rules.change(
                found, fuel=fuel, hull=hull, account=account, where=where, repair=repair
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        space_play.from_sheet(self)
        # What happened, not what was asked: a top-up past full logs only what went in. `why`
        # is the model's and is read back into later prompts, so it is made safe first.
        self._change("ship", None, {**applied, "why": _one_line(why, 300)})
        return f"{_one_line(found['name'], 80)}: {', '.join(said)}."

    # ---------- travel ----------

    def _ship(self) -> dict[str, Any]:
        found = self.state.get("ship")
        if not isinstance(found, dict) or not found.get("name"):
            raise TableError("This game has no ship.")
        return found

    def _in_space(self) -> dict[str, Any]:
        """The ship, refused while it is in jump space: on this game's trip, or on one the last
        game left open, which only `arrive` ends."""
        ship = self._ship()
        if self.in_jump_space():
            raise TableError("The ship is in jump space; jump arrive first.")
        return ship

    def in_jump_space(self) -> bool:
        ship = self.state.get("ship")
        trip = self.state.get("jump")
        return (isinstance(ship, dict) and ship.get("where") == JUMP_SPACE) or (
            isinstance(trip, dict) and trip.get("stage") == "in_jump"
        )

    def _trip(self, stage: str) -> dict[str, Any]:
        trip = self.state.get("jump")
        if not isinstance(trip, dict) or trip.get("stage") != stage:
            raise TableError(
                {
                    "plotted": "No jump is plotted: plot it first (an Astrogation check).",
                    "in_jump": "The ship is not in jump space.",
                }[stage]
            )
        return trip

    def plot_jump(self, seat: str, to: str, parsecs: Any, why: str) -> str:
        """The astrogator plots a jump: an Easy Astrogation check, DM-1 per parsec. A success
        holds the plot for the engineer; a failure is plotted again."""
        ship = self._in_space()
        if isinstance(parsecs, bool) or not isinstance(parsecs, int) or parsecs < 1:
            raise TableError("parsecs is a whole number, 1 or more.")
        rating = ship.get("jump")
        if not isinstance(rating, int) or rating < 1:
            raise TableError("This ship's sheet has no jump drive.")
        if parsecs > rating:
            raise TableError(f"A jump-{rating} drive reaches at most {rating} parsec(s).")
        self._jump_fuel(ship, parsecs)
        dest = _one_line(to, ship_rules.NAME_MAX)
        if not dest:
            raise TableError("Say where the jump is to.")
        return self.call_for_check(
            seat,
            travel.PLOT_SKILL,
            travel.CHARACTERISTIC,
            int(travel.PLOT_DIFFICULTY),
            why,
            dms=[*travel.plot_dms(parsecs), *self._jump_in_combat()],
            jump={"step": "plot", "to": dest, "parsecs": parsecs},
        )

    def engage_jump(
        self,
        seat: str,
        why: str,
        *,
        inside_limit: Any = False,
        unrefined: Any = False,
        overdue_months: Any = 0,
    ) -> str:
        """The engineer fires the drive on the plotted course: an Easy Engineer (j-drive)
        check with the plot's Effect chained in. Pass or fail, the ship jumps; a failure is a
        misjump."""
        trip = self._trip("plotted")
        ship = self._ship()
        self._jump_fuel(ship, int(trip["parsecs"]))
        # A space fight's j-drive critical (Core p159): Severity 1 is DM-2, 2 and up no jump,
        # unless a jury-rig still holds it.
        hurt = space_play.jump_drive_severity(
            ship, self.state.get("space"), int(self.state["time"].get("seconds", 0))
        )
        if hurt >= 2:
            raise TableError("The jump drive is out from a critical hit; repair it first.")
        if isinstance(overdue_months, bool) or not isinstance(overdue_months, int):
            raise TableError("maintenance_overdue is a whole number of months.")
        try:
            # The ship's own record of unrefined fuel and skipped maintenance applies itself.
            dms = travel.engage_dms(
                int(trip["plot_effect"]),
                inside_limit=_flag(inside_limit),
                unrefined=_flag(unrefined) or ship_rules.unrefined(ship) > 0,
                overdue_months=max(overdue_months, int(ship.get("maintenance_skipped") or 0)),
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        if hurt:
            dms.append(DM("damaged jump drive", -2))
        short = space_play.jump_power(self)
        if short:
            raise TableError(short)
        dms += self._jump_in_combat()
        said = self.call_for_check(
            seat,
            travel.ENGAGE_SKILL,
            travel.CHARACTERISTIC,
            int(travel.ENGAGE_DIFFICULTY),
            why,
            dms=dms,
            jump={"step": "engage", "to": trip["to"], "parsecs": trip["parsecs"]},
        )
        if self.pending is not None:
            return said
        # Rolled at once: the drive has fired, and the ship's change follows the roll in the
        # transcript, so the roll's words are read from its own entry.
        rolled = _roll_words(
            self.state, next(e for e in reversed(self.transcript) if e.get("t") == "roll")
        )
        done = self.state["jump"]
        outcome = "The drive misjumps." if done["misjump"] else "The ship is in jump space."
        return f"{rolled} {outcome} Breakout in {done['hours']} hours."

    def _jump_in_combat(self) -> list[DM]:
        """Jumping out of a fight (Core p160): the figures done in a hurry, DM-2 on both the
        Astrogation and the Engineer (j-drive) checks."""
        return [DM("jumping in combat", -2)] if self.state.get("space") else []

    def _jump_fuel(self, ship: dict[str, Any], parsecs: int) -> int:
        tons = ship.get("tons")
        if not isinstance(tons, int) or "fuel" not in ship:
            raise TableError("The ship's sheet needs its tons and fuel to jump.")
        need = travel.jump_fuel(tons, parsecs)
        have = int(ship.get("fuel_now", ship["fuel"]))
        if need > have:
            raise TableError(
                f"A {parsecs}-parsec jump burns {need} t of fuel; the tanks hold {have} t."
            )
        return need

    def _jump_rolled(self, jump: Mapping[str, Any], got: Check) -> None:
        """A plot or a firing has landed: hold the plot, or put the ship in jump space with
        its fuel burned and its week in jump rolled."""
        if jump.get("step") == "plot":
            # A failed plot is plotted again: an older plot to elsewhere is not left to fire.
            self.state["jump"] = None
            if got.succeeded:
                self.state["jump"] = {
                    "stage": "plotted",
                    "to": jump["to"],
                    "parsecs": jump["parsecs"],
                    "plot_effect": got.effect,
                }
            return
        ship = self._ship()
        need = travel.jump_fuel(int(ship["tons"]), int(jump["parsecs"]))
        hours = travel.jump_hours(d.throw(travel.JUMP_DICE, self.rng))
        kind = travel.misjump_kind(got.effect)
        trip: dict[str, Any] = {
            "stage": "in_jump",
            "to": jump["to"],
            "parsecs": jump["parsecs"],
            "hours": hours,
            "start": int(self.state["time"].get("seconds", 0)),
            "misjump": kind is not None,
            "kind": kind,
            "effect": got.effect,
        }
        if kind == "late":
            trip["late_days"] = d.throw(1, self.rng)[0]
            trip["hours"] = hours + trip["late_days"] * 24
        elif kind == "off":
            trip["off_diameters"] = d.throw(1, self.rng)[0] * travel.LIMIT_DIAMETERS
        if self.state.get("space"):
            # Jumping out is how a ship leaves a fight for good: no one follows it into jump.
            space_play.end(self, f"The ship jumps out of the fight, to {jump['to']}.")
        self.ship_change(f"jump to {jump['to']}", fuel=-need, where=JUMP_SPACE)
        self.state["jump"] = trip

    def arrive(self, why: str, where: str = "") -> str:
        """The week in jump ends: the clock runs on to the rolled breakout (time already passed
        in jump counts toward it) and the ship comes out at its destination, or, after a
        misjump, where the book's rule puts it: late, wide of the world, or (worse) where the
        referee says."""
        place = _one_line(where, ship_rules.WHERE_MAX)
        reason = _one_line(why, 300) or "out of jump"
        trip = self.state.get("jump")
        if not (isinstance(trip, dict) and trip.get("stage") == "in_jump"):
            # A game that ended mid-jump hands the next one a ship in jump space with no trip:
            # the referee brings it out where the story says, with no clock to run on.
            if self._ship().get("where") == JUMP_SPACE:
                if not place:
                    raise TableError(
                        "The ship's trip was left in the last game: say where it comes out."
                    )
                self.ship_change(reason, where=place)
                return f"The ship is now: {place}."
            trip = self._trip("in_jump")
        if trip.get("misjump") and trip.get("kind") in (None, "lost") and not place:
            raise TableError(
                "The drive misjumped: look_up_rules misjump, then say where the ship comes out."
            )
        # The ship moves first: its change checks everything before it applies anything, so a
        # refusal leaves the clock and the trip as they were.
        if not place and trip.get("kind") == "off":
            place = f"Out of jump {trip['off_diameters']} diameters from {trip['to']}"
        self.ship_change(reason, where=place or f"Out of jump at {trip['to']}")
        clock = self.state["time"]
        due = int(trip["start"]) + int(trip["hours"]) * 3_600
        left = max(0, due - int(clock.get("seconds", 0)))
        if left:
            clock["seconds"] = int(clock.get("seconds", 0)) + left
            self._change(
                "time", None, {"passed": f"{math.ceil(left / 3_600)} hours", "why": "in jump"}
            )
        self.state["jump"] = None
        return (
            f"{trip['hours']} hours in jump end. The ship is now: {self._ship()['where']}."
            f" Time since the game began: {elapsed(clock['seconds'])}."
        )

    def transit(
        self,
        distance: Any,
        unit: str,
        where: str,
        why: str,
        *,
        thrust: Any = None,
        size: Any = None,
        diameter_km: Any = None,
    ) -> str:
        """A burn within a system: accelerate to the midpoint, turn over and brake. The time it
        takes is passed on the clock and the ship is where it was going."""
        ship = self._in_space()
        rated = ship.get("thrust")
        if not isinstance(rated, int) or rated < 1:
            raise TableError("This ship's sheet has no thrust; it can't make a transit.")
        g = rated if thrust in (None, "") else thrust
        if isinstance(g, bool) or not isinstance(g, int) or not 1 <= g <= rated:
            raise TableError(f"thrust is a whole number of G, 1 to the ship's {rated}.")
        place = _one_line(where, ship_rules.WHERE_MAX)
        if not place:
            raise TableError("Say where the ship is going.")
        try:
            body = None
            if diameter_km not in (None, ""):
                if isinstance(diameter_km, bool) or not isinstance(diameter_km, int):
                    raise RuleError("diameter_km is a whole number of km.")
                body = diameter_km
            elif size not in (None, ""):
                body = travel.size_diameter_km(str(size))
            km = travel.to_km(distance, unit, diameter_km=body)
            seconds = travel.transit_seconds(km, g)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        reason = _one_line(why, 300) or f"{g}G transit"
        self.ship_change(reason, where=place)
        clock = self.state["time"]
        clock["seconds"] = int(clock.get("seconds", 0)) + seconds
        took = elapsed(seconds)
        self._change("time", None, {"passed": took, "why": reason})
        return (
            f"{km:,.0f} km at {g}G takes {took}. The ship is now: {place}."
            f" Time since the game began: {elapsed(clock['seconds'])}."
        )

    def see_world(
        self, name: str, uwp: str, note: str = "", *, codes: Any = None, zone: Any = None
    ) -> str:
        """The table has seen a world: its UWP goes on the world card from now on, with its
        trade codes (the book's, else what the UWP earns) and its travel zone."""
        worlds = self.state.setdefault("worlds", [])
        try:
            got = ship_rules.see_world(
                worlds, name, uwp, note, at=self.now().isoformat(), codes=codes, zone=zone
            )
        except RuleError as exc:
            raise TableError(str(exc)) from None
        self._change(
            "world",
            None,
            {"name": _one_line(got["name"], 80), "uwp": got["uwp"], "new": bool(got.get("new"))},
        )
        codes = " ".join(got.get("codes") or []) or "no trade codes"
        return (
            f"{_one_line(got['name'], 80)} ({got['uwp']}) is on the crew's world list: {codes},"
            f" {got.get('zone', 'green')} zone."
        )

    def mark_look(self, seat: str, text: str) -> str:
        """How play has changed a Traveller's look, kept on their sheet so it goes home with
        them at the game's end and every player sees it (owner, 2026-12-10)."""
        found = self._crew_seat(seat)
        marks = _one_line(text, LOOK_MARK_MAX).strip()
        if marks:
            found["sheet"]["marks"] = marks
        else:
            found["sheet"].pop("marks", None)
        self._change("look", seat, {"marks": marks})
        name = _one_line(found["sheet"].get("name", seat), 80)
        return f"{name} now shows: {marks}." if marks else f"{name}'s marks are cleared."

    def say_fact(self, key: Any, value: str) -> None:
        """A table fact set or retired, in the transcript as it changes so every player sees
        it (`TRAVELLER_TABLE_MEMORY_PLAN.md` §2). A GM-only fact never comes here."""
        self._change(
            "fact",
            None,
            {"key": _one_line(key, 80), "value": _one_line(value, 200) if value else "(retired)"},
        )

    def pass_time(self, amount: int, unit: str, why: str) -> str:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
            raise TableError("amount is a whole number above 0.")
        key = str(unit).strip().lower()
        key = key if key.endswith("s") else f"{key}s"
        if key not in _UNITS:
            raise TableError(f"unit is one of {', '.join(_UNITS)}.")
        seconds = amount * _UNITS[key]
        if seconds > TIME_MAX_SECONDS:
            raise TableError("Pass at most about three months at a time.")
        self._advance(seconds)
        clock = self.state["time"]
        self._change("time", None, {"passed": f"{amount} {key}", "why": str(why).strip()[:300]})
        return f"{amount} {key} pass. Time since the game began: {elapsed(clock['seconds'])}."

    # ---------- training, encounters and reactions ----------

    def _path(self, seat: str) -> Lifepath:
        if self.rules is None:
            raise TableError("This game's rules pack is not on the box.")
        try:
            return path_from_dict(self._sheet(seat)["lifepath"], rules_from_rules_pack(self.rules))
        except (RuleError, KeyError, TypeError, ValueError):
            raise TableError(f"{self._name(seat)}'s lifepath can't be read.") from None

    def _put_path(self, seat: str, path: Lifepath) -> None:
        # Merged, so a key the lifepath doesn't type (one play or a later wave adds) stays.
        sheet = self._sheet(seat)
        sheet["lifepath"] = {**sheet["lifepath"], **path_to_dict(path)}

    def study(self, seat: str, why: str, *, weeks: Any = 0, skill: Any = None) -> str:
        """Weeks a Traveller gives wholly to study (training, `training.py`): start a skill,
        count weeks toward the study period, and call its EDU check once eight are in."""
        self._crew_seat(seat)
        if self._sheet(seat).get("dead"):
            raise TableError(f"{self._name(seat)} is dead.")
        said_why = _one_line(why, 300)
        if not said_why:
            raise TableError("Say what the study is: where, how, with what.")
        waiting = self.pending
        if waiting is not None and waiting.get("study") and waiting.get("seat") == seat:
            raise TableError("This Traveller's study check is waiting; let it land first.")
        path = self._path(seat)
        said: list[str] = []
        spare = 0
        try:
            if skill:
                was = (path.training or {}).get("skill")
                planned = path.train(_one_line(skill, SKILL_MAX))
                verb = "carries on studying" if was == planned["skill"] else "starts studying"
                said.append(f"{verb} {planned['skill']} toward level {planned['level']}")
            if weeks:
                used = path.study(weeks)
                spare = int(weeks) - used
                said.append(f"counts {used} week{'' if used == 1 else 's'} of study")
        except RuleError as exc:
            raise TableError(str(exc)) from None
        course = path.training
        if not said and not training.due(course):
            raise TableError("Name the skill to start studying, or the weeks studied.")
        name = self._name(seat)
        if course is None:
            raise TableError(f"{name} is not studying anything.")
        due = training.due(course)
        if due and self.out(seat):
            # Refused before anything is saved, so the same call works once they are up.
            raise TableError(f"{name} is out of the action; their study check waits.")
        if spare:
            said.append(
                f"leaves {spare} week{'' if spare == 1 else 's'} uncounted until the period's"
                " check is made"
            )
        if said:
            self._put_path(seat, path)
            self._change("training", seat, {**_course(course), "why": said_why})
        head = f"{name} {', '.join(said)}." if said else ""
        if due and path.limits_block(course):
            return (
                f"{head} The study period is complete, but the skill limits leave no room for"
                f" {course['skill']} {course['level']}: the player may study another skill."
            ).strip()
        if due:
            if self.pending is not None and self.pending["type"] == "roll":
                return (
                    f"{head} The study period is complete; once the waiting roll lands, call"
                    " study again with no weeks for its EDU check."
                ).strip()
            asked = self.call_for_check(
                seat,
                "",
                training.characteristic_of(course),
                training.TARGET,
                f"End of a study period in {course['skill']}",
                study=True,
            )
            if self.pending is None:
                # Rolled on the box: say the check and what it did to the course.
                roll = next(e for e in reversed(self.transcript) if e.get("t") == "roll")
                landed = self.transcript[-1]
                asked = f"{_roll_words(self.state, roll)} {_study_words(name, landed)}"
            return f"{head} {asked}".strip()
        return (
            f"{head} {course['weeks']} of {training.PERIOD_WEEKS} weeks into this study"
            f" period; {course['periods']} of {course['needed']} periods won toward"
            f" {course['skill']} {course['level']}."
        )

    def _studied(self, seat: str, got: Check) -> None:
        """A study period's check has landed: count it toward the skill, raising it if done."""
        succeeded = got.succeeded
        try:
            path = self._path(seat)
            course = training.current(path.training)
            raised = path.study_result(succeeded, got.to_dict())
        except (TableError, RuleError):
            return
        self._put_path(seat, path)
        won = int(course.get("periods") or 0) + (1 if succeeded else 0)
        detail = {**_course(course), "weeks": 0, "periods": won}
        self._change(
            "training", seat, {**detail, "period": "won" if succeeded else "lost", "raised": raised}
        )

    def encounter(
        self,
        table: str,
        why: str,
        *,
        dms: Any = None,
        daily_check: Any = False,
        distance: Any = False,
        distance_dms: Any = None,
    ) -> dict[str, Any]:
        """The referee's roll on one of the pack's random encounter tables. Its result is the
        referee's to bring in through the story, so it goes to the run log, not the table.

        `daily_check` rolls the book's daily 1D for space first (p145), and only a 6 goes on to
        the table. `dms` are the location's (on a D66 table, on its first die only). `distance`
        also rolls the Encounter Distance table (p79) with `distance_dms`."""
        if self.rules is None:
            raise TableError("This game's rules pack is not on the box.")
        extra = _dms(dms)
        far = _dms(distance_dms)
        try:
            found = encounters.encounter_table(self.rules, str(table or ""))
            # Found before any dice fall, so a refusal never spends a roll.
            reach = encounters.distance_table(self.rules) if _flag(distance) else None
            if _flag(daily_check):
                face = d.throw(1, self.rng)[0]
                if not encounters.met_today(face):
                    got: dict[str, Any] = {
                        "table": found.id,
                        "table_name": found.name,
                        "pages": found.pages,
                        "daily_check": face,
                        "met": False,
                        "why": _one_line(why, 300),
                    }
                    self.roll_log.append({"roll": "encounter", **got})
                    return got
            else:
                face = None
            got = encounters.roll_on(found, encounters.throw(found, self.rng), extra)
            if face is not None:
                got["daily_check"] = face
            then = encounters.follow(self.rules, got, self.rng)
            if then:
                got["then"] = then
            if reach is not None:
                got["distance"] = encounters.roll_on(reach, encounters.throw(reach, self.rng), far)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        got["met"] = True
        got["why"] = _one_line(why, 300)
        self.roll_log.append({"roll": "encounter", **got})
        return got

    def reaction(self, npc: str, why: str, *, toward: Any = None, dms: Any = None) -> str:
        """How a non-player character reacts, read from the pack's reaction table: the
        referee's roll, made openly on the engine's dice with the DMs it names."""
        if self.rules is None:
            raise TableError("This game's rules pack is not on the box.")
        who = _one_line(npc, 80)
        if not who:
            raise TableError("Name the person whose reaction is rolled.")
        said_why = _one_line(why, 300)
        if not said_why:
            raise TableError("Say what they are reacting to.")
        if toward:
            self._crew_seat(str(toward))
        extra = _dms(dms)
        try:
            found = encounters.reaction_table(self.rules)
            got = encounters.roll_on(found, encounters.throw(found, self.rng), extra)
        except RuleError as exc:
            raise TableError(str(exc)) from None
        # The pack's words go into every later prompt: one line that can't open or close a tag.
        got["table_name"] = _one_line(got["table_name"], 120)
        if got["result"] is not None:
            got["result"] = _one_line(got["result"], 600)
        entry: dict[str, Any] = {
            "t": "roll",
            "roll": "reaction",
            "seat": str(toward) if toward else None,
            "npc": who,
            **got,
            "why": said_why,
            "picked_by": "engine",
        }
        self._add(entry)
        self.roll_log.append({k: v for k, v in entry.items() if k != "t"})
        return _roll_words(self.state, entry)


def _study_words(name: str, change: Mapping[str, Any]) -> str:
    """What a landed study check did to the course, from its transcript line."""
    d = change.get("detail") or {}
    if change.get("kind") != "training" or "period" not in d:
        return ""
    if d.get("raised"):
        return f"{name} now has {d['skill']} {d['level']}."
    if d["period"] == "lost":
        return f"Nothing learned this period; {d['periods']} of {d['needed']} won."
    if int(d["periods"]) >= int(d["needed"]):
        return "The skill limits leave no room for the level; the study is over."
    return f"Period won: {d['periods']} of {d['needed']} toward {d['skill']} {d['level']}."


def _course(course: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "skill": str(course.get("skill", "")),
        "level": int(course.get("level") or 0),
        "weeks": int(course.get("weeks") or 0),
        "periods": int(course.get("periods") or 0),
        "needed": int(course.get("needed") or 1),
    }


LOOK_MARK_MAX: Final = 300


def _gear_detail(entry: dict[str, Any]) -> dict[str, Any]:
    keys = ("change", "item", "qty", "cost", "credits", "why", "place")
    return {k: entry[k] for k in keys if k in entry}


def _gear_words(entry: dict[str, Any]) -> str:
    if entry["change"] == inventory.NOTE:
        return f"{entry['item']} is noted: {entry['why'] or '(cleared)'}"
    verb = {"gain": "gains", "buy": "buys", "lose": "loses", "sell": "sells"}[entry["change"]]
    qty = f"{entry['qty']} × " if entry["qty"] > 1 else ""
    money = ""
    if "cost" in entry:
        money = f" for Cr{entry['cost']:,}, leaving Cr{entry['credits']:,}"
    return f"{verb} {qty}{entry['item']}{money}"


def _space_attack(pending: Mapping[str, Any]) -> bool:
    return bool(pending.get("space")) and pending["space"].get("kind") == "attack"


def _add_to(total: dict[str, int], more: Mapping[str, int]) -> None:
    for k, v in more.items():
        if v:
            total[k] = total.get(k, 0) + v


def _points(done: Mapping[str, int]) -> str:
    got = ", ".join(f"{v} {k}" for k, v in done.items() if v > 0)
    lost = ", ".join(f"{-v} {k}" for k, v in done.items() if v < 0)
    said = [f"recovers {got}" if got else "", f"loses {lost}" if lost else ""]
    return " and ".join(p for p in said if p) or "recovers nothing"


def _restore(body: Characteristics, points: int, favour: Sequence[str]) -> dict[str, int]:
    """First aid's points go where the patient asks first (the book leaves the split to the
    player), then evenly over the rest."""
    done: dict[str, int] = {}
    left = points
    for k in favour:
        got = body.restore(k, left)
        if got:
            done[k] = got
        left -= got
    _add_to(done, {k: body.restore(k, v) for k, v in healing.even(body, left).items()})
    return done


def _lose(body: Characteristics, points: int) -> dict[str, int]:
    """A failed surgery's loss, a point at a time across the physical characteristics that
    still have points, the highest first: the book leaves where it goes to the referee."""
    taken: dict[str, int] = {}
    for _ in range(max(0, points)):
        standing = [k for k in PHYSICAL if body.current(k) > 0]
        if not standing:
            break
        k = max(standing, key=lambda c: (body.current(c), -PHYSICAL.index(c)))
        taken[k] = taken.get(k, 0) + body.lose(k, 1)
    return taken


def npc_stats(raw: Mapping[str, Any], name: str) -> dict[str, Any]:
    """An NPC's fighting numbers from the referee's arguments, checked: the six
    characteristics (unnamed ones 7), armor, the attack DM (skill and characteristic
    together) and the weapon. Fresh, unhurt."""
    values = {}
    for k in NAMES:
        v = raw.get(k, raw.get(k.lower(), NPC_DEFAULT))
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 15:
            raise TableError(f"{name}'s {k} is a whole number 0 to 15.")
        values[k] = v
    # The key is `armour`; a model writing American English may send `armor`.
    armour = raw.get("armour", raw.get("armor", 0))
    attack_dm = raw.get("attack_dm", 0)
    melee = raw.get("melee", 0)
    hits = raw.get("hits", raw.get("Hits"))
    for label, v, lo, hi in (
        ("armour", armour, 0, 30),
        ("attack_dm", attack_dm, -6, 10),
        ("melee", melee, 0, 6),
        ("hits", 1 if hits is None else hits, 1, HITS_MAX),
    ):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise TableError(f"{name}'s {label} is a whole number {lo} to {hi}.")
    out = {
        "chars": Characteristics.of(values).to_dict(),
        "armour": armour,
        "attack_dm": attack_dm,
        "melee": melee,
        "weapon": str(raw.get("weapon") or "")[:80],
    }
    if hits is not None:
        # An animal (p80): damage comes off its Hits, not STR, DEX and END.
        out["hits"] = hits
        out["hits_now"] = hits
    return out


def stats_summary(stats: Mapping[str, Any]) -> dict[str, Any]:
    """The stored stats with the words the sheet shows (UPP and condition), recomputed on every
    write so the sheet never reads a stale one."""
    body = Characteristics.from_dict(stats["chars"])
    if stats.get("hits"):
        got = fight.Hits(int(stats["hits"]), int(stats.get("hits_now", stats["hits"])))
        dead = bool(stats.get("dead")) or got.dead
        return {**stats, "dead": dead, "upp": body.upp(), "condition": _hits_condition(got, dead)}
    dead = bool(stats.get("dead")) or fight.dead(body)
    return {**stats, "dead": dead, "upp": body.upp(), "condition": condition(body, dead=dead)}


def _hits_condition(got: fight.Hits, dead: bool = False) -> str:
    if got.destroyed:
        return "destroyed"
    if dead or got.dead:
        return "dead"
    if got.unconscious:
        return "unconscious"
    if got.driven_off:
        return "badly hurt (may be driven off)"
    return "wounded" if got.now < got.start else "fit"


def npc_rest(stats: Mapping[str, Any], days: int, rng: Any) -> tuple[dict[str, Any], str]:
    """Days of full rest for a roster NPC, by the same rule as a Traveller's (p79): 1D + END DM
    a day, only the END DM while surgery is needed, INT and EDU a point a day."""
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 90:
        raise TableError("rest_days is a whole number 1 to 90.")
    if stats.get("dead"):
        raise TableError("The dead do not heal.")
    if stats.get("hits"):
        return _animal_rest(stats, days, rng)
    body = Characteristics.from_dict(stats["chars"])
    if not body.damaged():
        raise TableError("They have nothing that heals.")
    done: dict[str, int] = {}
    _add_to(done, {"END (stun)": body.recover_stun()})
    used = 0
    while used < days and body.damaged() and not fight.dead(body):
        used += 1
        if any(body.wounded(k) > 0 for k in PHYSICAL):
            face = None if healing.needs_surgery(body) else d.throw(1, rng)[0]
            _add_to(done, healing.natural_healing_day(body, face))
        _add_to(done, healing.mental_healing_day(body))
    out = stats_summary({**stats, "chars": body.to_dict()})
    return out, f"{used} day(s) of rest: {_points(done)}; UPP now {out['upp']}."


def _animal_rest(stats: Mapping[str, Any], days: int, rng: Any) -> tuple[dict[str, Any], str]:
    """The book gives an animal's Hits no healing rate; they come back at a Traveller's natural
    rate with no END DM, 1D a day (the referee's ruling in TRAVELLER_RULINGS.md)."""
    start, now = int(stats["hits"]), int(stats.get("hits_now", stats["hits"]))
    if now >= start:
        raise TableError("They have nothing that heals.")
    used, back = 0, 0
    while used < days and now + back < start:
        used += 1
        back += d.throw(1, rng)[0]
    now = min(start, now + back)
    out = stats_summary({**stats, "hits_now": now})
    return out, f"{used} day(s) of rest: Hits now {now} of {start}."


def _one_line(text: Any, limit: int) -> str:
    """The model's words as one line that can't open or close a tag, as `sheet.safe` makes them
    (that module imports this one, so the rule is repeated here rather than imported)."""
    return " ".join(str(text).split())[:limit].replace("<", "‹").replace(">", "›")


def elapsed(seconds: int) -> str:
    days, rest = divmod(int(seconds), 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes = rest // 60
    out = [f"{days}d"] if days else []
    if hours or days:
        out.append(f"{hours}h")
    out.append(f"{minutes}m")
    return " ".join(out)


# ---------- words for the model ----------


def _dm_text(dms: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(f"{p['source']} {int(p['value']):+d}" for p in dms) or "no DMs"


def _roll_words(state: Mapping[str, Any], e: Mapping[str, Any]) -> str:
    kind = e.get("roll")
    who = _who(state, e)
    if kind in ("check", "attack"):
        task = e.get("skill") or e.get("characteristic") or "attack"
        against = f" on {e['target_name']}" if e.get("target_name") else ""
        return (
            f"[{kind}] {who}, {task}{against}, {e.get('difficulty')} {e.get('target')}+:"
            f" dice {e.get('dice')} kept {e.get('kept')}, {_dm_text(e.get('dms') or [])},"
            f" total {e.get('total')}, Effect {int(e.get('effect') or 0):+d}: {e.get('outcome')}."
            + (f" It took {e['took']}." if e.get("took") else "")
        )
    if kind == "damage":
        state_word = "dead" if e.get("dead") else "unconscious" if e.get("unconscious") else ""
        if e.get("destroyed"):
            state_word = "dead, its body destroyed"
        elif not state_word and e.get("driven_off"):
            state_word = "at half its Hits or less, so it may be driven off"
        if e.get("stunned_rounds"):
            n = int(e["stunned_rounds"])
            state_word = f"stunned and unable to act for {n} round{'s' if n > 1 else ''}"
        now = (
            f"Hits now {e.get('hits_left')} of {e.get('hits')}"
            if e.get("hits")
            else (f"UPP now {e.get('upp')}")
        )
        return (
            f"[damage] {e.get('target_name')} takes {e.get('points')}"
            f"{' stun' if e.get('stun') else ''} ({e.get('expr') or 'set'}"
            f" {e.get('dice') or ''} = {e.get('raw')}, armor {e.get('armour')}), lost"
            f" {e.get('taken')}, {now}" + (f", {state_word}." if state_word else ".")
        )
    if kind == "initiative":
        return f"[initiative] {e.get('who')}: {int(e.get('effect') or 0):+d}."
    if kind == "reaction":
        toward = f" toward {who}" if e.get("seat") else ""
        return (
            f"[reaction] {e.get('npc')}{toward}, {e.get('table_name')}: {e.get('expr')}"
            f" dice {e.get('dice')}, {_dm_text(e.get('dms') or [])}, total {e.get('total')}:"
            f" {str(e.get('result') or 'no row').rstrip('.')}."
        )
    return ""


def _who(state: Mapping[str, Any], e: Mapping[str, Any]) -> str:
    if e.get("who"):
        return str(e["who"])
    seat = str(e.get("seat") or "gm")
    for s in state.get("seats") or []:
        if s["seat"] == seat and s.get("sheet"):
            return f"{s['sheet'].get('name')} ({seat})"
    return seat


def roll_line(state: Mapping[str, Any], e: Mapping[str, Any]) -> str:
    """A Traveller roll in the transcript the models read."""
    return _roll_words(state, e)


def traveller_line(sheet: Mapping[str, Any], *, private: bool) -> str:
    """One crew member: name, UPP (current, with what is lost), condition, skills, and for
    their own player or the referee the credits and gear."""
    try:
        body = body_of(sheet)
    except (RuleError, KeyError, TypeError):
        return f"{sheet.get('name')}: (unreadable sheet)"
    path = sheet["lifepath"]
    lost = {k: body.full[k] - body.current(k) for k in NAMES if body.current(k) != body.full[k]}
    hurt = f" (lost {', '.join(f'{k} {v}' for k, v in lost.items())})" if lost else ""
    skills = ", ".join(f"{n} {lvl}" for n, lvl in skill_list(skills_of(sheet))) or "none"
    dms = " ".join(f"{k} {body.current(k)}({body.dm(k):+d})" for k in NAMES)
    line = (
        f"{sheet.get('name')}, age {path.get('age')}: UPP {body.upp()}{hurt}, {dms};"
        f" {condition(body, dead=bool(sheet.get('dead')), awake=bool(sheet.get('awake')))}."
        f" Skills: {skills}."
    )
    if private:
        counts: dict[str, int] = {}
        for i in path.get("items") or []:
            counts[str(i)] = counts.get(str(i), 0) + 1
        items = ", ".join(f"{n} ×{c}" if c > 1 else n for n, c in counts.items()) or "none listed"
        line += f" Credits Cr{int(path.get('credits') or 0):,}. Gear and benefits: {items}."
        worn = [str(w) for w in sheet.get("worn") or []]
        line += f" Wearing: {', '.join(worn)}." if worn else " Wearing no armor."
        if sheet.get("rads"):
            line += f" Lifetime rads: {int(sheet['rads'])}."
    return line


def combat_text(state: Mapping[str, Any], *, gm: bool) -> str:
    found = state.get("combat")
    if not found:
        return "No fight is on."
    rows = []
    npcs = {n["id"]: n for n in found.get("npcs") or []}
    for c in found["order"]:
        line = f"- {c['name']} [{c['id']}] initiative {c['initiative']:+d}"
        n = npcs.get(c["id"])
        if n is not None and n.get("hits"):
            got = fight.Hits(int(n["hits"]), int(n.get("hits_now", n["hits"])))
            line += f": Hits {got.now} of {got.start}, {_hits_condition(got)}"
            if gm:
                line += f", armor {n.get('armour', 0)}, attack DM {n.get('attack_dm', 0):+d}"
                if n.get("weapon"):
                    line += f", {n['weapon']}"
        elif n is not None:
            body = Characteristics.from_dict(n["chars"])
            phys = " ".join(f"{k} {body.current(k)}" for k in PHYSICAL)
            line += f": {phys}" + (", out" if n.get("out") else "")
            if gm:
                line += f", armor {n.get('armour', 0)}, attack DM {n.get('attack_dm', 0):+d}"
                if n.get("weapon"):
                    line += f", {n['weapon']}"
        until = (found.get("stunned") or {}).get(c["id"])
        if until is not None and int(found["round"]) <= int(until):
            line += f", stunned through round {until}"
        dive = (found.get("diving") or {}).get(c["id"])
        if dive is not None and int(found["round"]) <= int(dive["lost"]):
            line += f", dove for cover (no actions through round {dive['lost']})"
        rows.append(line)
    return f"Round {found['round']}, in initiative order:\n" + "\n".join(rows)
