"""Character creation as the Core Rulebook runs it: characteristics, background skills,
pre-career education, career terms, mustering out, and the group's connections and skill
package (p8-18, p44-50).

A `Lifepath` is a state machine. Each method is one thing a player does at the table: roll,
choose, apply what an event says. It refuses anything out of turn with `RuleError`, and logs
every roll with its parts. Dice come in as faces, from the owner's own picks or a seeded RNG.

The engine applies what it can type (a table entry, a structured event effect). What the
book says only in words, the player applies with `adjust`, which names its reason in the log:
the same trust a paper character sheet has, with every change on record.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import aging, dice, training
from jbrain.rpg.traveller.careers import (
    ASSIGNMENT_TRAINING,
    MAX_RANK,
    MEDICAL_COVER,
    MEDICAL_GROUP,
    NO_PENSION,
    Associate,
    Career,
    CharChange,
    Effect,
    Entry,
    Item,
    Rules,
    ShipShares,
    SkillGain,
    Target,
    Text,
    parse_entry,
    roll_options,
)
from jbrain.rpg.traveller.characteristics import (
    HUMAN_MAX,
    MENTAL,
    NAMES,
    PHYSICAL,
    Characteristics,
    dm,
    name,
)
from jbrain.rpg.traveller.checks import DM, check
from jbrain.rpg.traveller.dice import whole
from jbrain.rpg.traveller.headlines import regroup_legacy
from jbrain.rpg.traveller.hints import WAR_DRAFT, war_draft_careers
from jbrain.rpg.traveller.skills import JOAT, WITH_SPECIALITIES, Skills, fold, label

# A worded event's steps, one per sentence: a bound on what a screen can name.
STEP_MAX = 64
# A sentence or two about an Ally, Contact, Rival or Enemy.
ABOUT_MAX = 400
# The player's own account of one term: a paragraph, not a diary.
NOTE_MAX = 1000

# p8: the background skills, all at level 0.
BACKGROUND_SKILLS: Final = (
    "admin",
    "animals",
    "art",
    "athletics",
    "carouse",
    "drive",
    "electronics",
    "flyer",
    "language",
    "mechanic",
    "medic",
    "profession",
    "science",
    "seafarer",
    "streetwise",
    "survival",
    "vacc suit",
)
START_AGE: Final = 18
TERM_YEARS: Final = 4
CREATION_SKILL_MAX: Final = 4  # p16
SKILL_TOTAL_FACTOR: Final = 3  # p16: total levels at most 3 x (INT + EDU)
EDUCATION_LAST_TERM: Final = 3  # p13
CASH_ROLLS_MAX: Final = 3  # p17
COMMISSION_ANY_TERM_SOC: Final = 9  # p16
CONNECTIONS_MAX: Final = 2  # p17
CONNECTION_SKILL_MAX: Final = 3
PAROLE_DICE: Final = "1D+4"  # p53
PAROLE_MAX: Final = 12
RESTORE_COST: Final = 5_000  # p47, per characteristic point
# p13: university graduates gain a qualification DM for these careers (and assignments).
UNIVERSITY_CAREERS: Final = frozenset(
    {
        ("agent", None),
        ("army", None),
        ("citizen", "corporate"),
        ("entertainer", "journalist"),
        ("marine", None),
        ("navy", None),
        ("scholar", None),
        ("scout", None),
    }
)
# p18: in these careers a new assignment keeps the career and its rank; elsewhere it is a
# new career.
ASSIGNMENT_WITHIN: Final = frozenset(
    {"army", "marine", "navy", "noble", "rogue", "scholar", "scout"}
)
# p45-46: ships whose repeat pays off another quarter of the mortgage.
REPEAT_MORTGAGE: Final = frozenset({"free trader", "lab ship", "yacht"})
# The conditions of worded entry DMs the engine reads for itself (p14-15, p22, p30, p34).
_TERM_NUMBERS: Final = {"one": 1, "two": 2, "three": 3}
_TERM_WORD: Final = re.compile(r"\bin term (one|two|three)\b")
_AGED: Final = re.compile(r"\baged (\d+) or (?:more|older)\b")
_CHAR_AT_LEAST: Final = re.compile(r"\b(STR|DEX|END|INT|EDU|SOC) (\d+)\+")
DM_KINDS: Final = ("qualification", "advancement", "commission", "benefit", "survival")
ASSOCIATE_KINDS: Final = ("contact", "ally", "rival", "enemy")


class Step(StrEnum):
    CHARACTERISTICS = "characteristics"
    ASSIGN = "assign"
    BACKGROUND = "background"
    TERM = "term"
    EDUCATION_SKILLS = "education skills"
    EDUCATION_EVENT = "education event"
    GRADUATION = "graduation"
    BASIC_TRAINING = "basic training"
    ACADEMY_SKILLS = "academy skills"
    EARLY_COMMISSION = "early commission"
    SKILL_ROLL = "skill roll"
    SURVIVAL = "survival"
    MISHAP = "mishap"
    EVENT = "event"
    COMMISSION = "commission"
    ADVANCEMENT = "advancement"
    AGEING = "ageing"
    TERM_END = "term end"
    MUSTER = "muster out"
    DONE = "done"
    DEAD = "dead"


def rank_bonus_rolls(rank: int) -> int:
    """p17: extra benefit rolls for the highest rank reached."""
    return 0 if rank <= 0 else (rank + 1) // 2 if rank <= 6 else 3


def roll_ways(roll: Mapping[str, Any]) -> list[str]:
    """How a held table roll may be taken: a plain roll, or only the alternatives its words
    give ("the same as a result of 2; alternatively roll twice and take the lower")."""
    pairs = (("result", "result"), ("lowest", "lowest_of"), ("highest", "highest_of"))
    ways = [w for w, key in pairs if key in roll]
    return ways or ["roll"]


def medical_cover(career_id: str, total: int) -> int:
    """p50: the percentage of medical care an employer pays, on 2D + rank."""
    shares = MEDICAL_COVER.get(MEDICAL_GROUP.get(career_id, ""), (0, 0, 0))
    if total >= 12:
        return shares[2]
    if total >= 8:
        return shares[1]
    return shares[0] if total >= 4 else 0


@dataclass
class CareerRecord:
    career: str
    assignment: str
    terms: int = 0
    rank: int = 0
    officer_rank: int | None = None
    # p16: a commission after enlisted ranks adds the final enlisted rank for benefits.
    enlisted_rank: int = 0
    lost_benefits: int = 0
    extra_benefits: int = 0
    mustered: bool = False
    # p55, p53: an event can take every Benefit roll of the career, or give a lasting DM on
    # its survival rolls.
    no_benefits: bool = False
    survival_dm: int = 0

    @property
    def officer(self) -> bool:
        return self.officer_rank is not None

    @property
    def benefit_rank(self) -> int:
        return (self.officer_rank or 0) + self.enlisted_rank if self.officer else self.rank


@dataclass
class Lifepath:
    name: str
    rules: Rules = field(repr=False)
    step: Step = Step.CHARACTERISTICS
    chars: Characteristics | None = None
    rolled: list[int] = field(default_factory=list)
    skills: Skills = field(default_factory=Skills)
    psi: int | None = None
    age: int = START_AGE
    terms: int = 0
    careers: list[CareerRecord] = field(default_factory=list)
    current: int | None = None
    term: dict[str, Any] = field(default_factory=dict)
    education: dict[str, Any] = field(default_factory=dict)
    pending: list[dict[str, Any]] = field(default_factory=list)
    dms: dict[str, int] = field(default_factory=dict)
    associates: list[dict[str, str]] = field(default_factory=list)
    items: list[str] = field(default_factory=list)
    credits: int = 0
    debt: int = 0
    pension: int = 0
    ship_shares: int = 0
    cash_rolls: int = 0
    drafted: bool = False
    forced_next: dict[str, Any] | None = None
    crisis: bool = False
    parole: int | None = None
    injuries: list[dict[str, Any]] = field(default_factory=list)
    connections: list[str] = field(default_factory=list)
    package_skills: list[str] = field(default_factory=list)
    muster: dict[str, Any] = field(default_factory=dict)
    finishing: bool = False
    last_left: dict[str, Any] | None = None
    # The player's words on each term, by term number as text (JSON keys are strings).
    notes: dict[str, str] = field(default_factory=dict)
    # Between the end of a term and the start of the next: leaving, mustering out and the
    # choice of what comes next belong to the term just ended, which the log says.
    between: bool = False
    # A skill under study between adventures (`training.py`), or None.
    training: dict[str, Any] | None = None
    _spend: list[str] = field(default_factory=list, repr=False)
    log: list[dict[str, Any]] = field(default_factory=list)

    # ---------- plumbing ----------

    def _ready(self, *steps: Step) -> None:
        if self.pending:
            raise RuleError(f"Resolve this first: {self.pending[0]['source']}.")
        if self.step not in steps:
            raise RuleError(f"That is not done now; this is the {self.step.value} step.")

    def _body(self) -> Characteristics:
        if self.chars is None:
            raise RuleError("Roll characteristics first.")
        return self.chars

    def _record(self) -> CareerRecord:
        if self.current is None:
            raise RuleError("Not in a career.")
        return self.careers[self.current]

    def _career(self) -> Career:
        return self.rules.career(self._record().career)

    def _note(self, what: str, **parts: Any) -> None:
        # Once the life is done, what follows (medical care, the group steps) is after it.
        closing = self.between and self.step is not Step.DONE
        term = self.terms if closing else self.terms + 1
        self.log.append({"term": term, "what": what, **parts})

    def _begin(self) -> None:
        """A new term starts with this step: its rolls are the new term's, even refused."""
        self.between = False

    def _roll(
        self,
        what: str,
        faces: Sequence[int],
        target: Target | None,
        dms: Sequence[DM] = (),
        *,
        characteristic: str | None = None,
        target_number: int | None = None,
    ) -> tuple[bool, int, int]:
        """A characteristic roll of creation: 2D + the characteristic DM + these DMs. No other
        modifier applies during creation (p16). Returns success, total and the natural roll."""
        parts = list(dms)
        try:
            if target is not None:
                # "DEX or INT" is the player's pick; unnamed, take the better DM, as anyone would.
                # An untested PSI is no option to weigh; it is refused only as the sole one.
                usable = [c for c in target.characteristics if c != "PSI" or self.psi is not None]
                char = characteristic or max(usable or target.characteristics, key=self._char_dm)
                if char not in target.characteristics:
                    raise RuleError(f"This roll uses {' or '.join(target.characteristics)}.")
                parts.insert(0, DM(char, self._char_dm(char)))
                number = target.target
            elif target_number is None:
                raise RuleError("A roll needs a target.")
            else:
                number = target_number
            result = check(faces, parts, number)
        except RuleError:
            # An event's DM is used up only by a roll that happened, never by bad dice.
            self._spend = []
            raise
        self._spend_dms()
        natural = sum(result.kept)
        self._note(what, **result.to_dict())
        return result.succeeded, result.total, natural

    def _char_dm(self, char: str) -> int:
        if char == "PSI":
            if self.psi is None:
                raise RuleError("This Traveller has not tested PSI.")
            return dm(self.psi)
        return self._body().dm(char)

    def _spend_dms(self) -> None:
        for kind in self._spend:
            self.dms.pop(kind, None)
        self._spend = []

    def _take_dm(self, kind: str) -> list[DM]:
        value = self.dms.get(kind, 0)
        if value:
            self._spend.append(kind)
        return [DM(f"{kind} DM from an event", value)] if value else []

    # ---------- characteristics and background ----------

    def roll_characteristics(self, faces: Sequence[int]) -> list[int]:
        """Six rolls of 2D, kept in the order thrown, to assign as the player likes (p8)."""
        self._ready(Step.CHARACTERISTICS)
        if len(faces) != 12:
            raise RuleError("Rolling characteristics takes six pairs of dice.")
        totals = [dice.read("2D", faces[i : i + 2]).total for i in range(0, 12, 2)]
        self.rolled = totals
        self._note("characteristics rolled", dice=list(faces), totals=totals)
        self.step = Step.ASSIGN
        return totals

    def assign(self, order: Mapping[str, int]) -> Characteristics:
        """`order` maps each characteristic to the index of the roll it takes."""
        self._ready(Step.ASSIGN)
        keys = [name(k) for k in order]
        if sorted(order.values()) != list(range(6)) or sorted(keys) != sorted(NAMES):
            raise RuleError("Give each characteristic exactly one of the six rolls.")
        self.chars = Characteristics.of(
            {k: self.rolled[order[raw]] for raw, k in zip(order, keys, strict=True)}
        )
        self._note("characteristics assigned", upp=self.chars.upp())
        self.step = Step.BACKGROUND
        return self.chars

    def background_count(self) -> int:
        return max(0, self._body().dm("EDU") + 3)

    def background(self, picks: Sequence[str]) -> None:
        self._ready(Step.BACKGROUND)
        chosen = [fold(p) for p in picks]
        if len(set(chosen)) != len(chosen) or any(c not in BACKGROUND_SKILLS for c in chosen):
            raise RuleError("Pick different skills from the background list.")
        if len(chosen) != self.background_count():
            raise RuleError(f"Pick {self.background_count()} background skills.")
        for c in chosen:
            self.skills.set(c, 0)
        self._note("background skills", skills=chosen)
        self.step = Step.TERM

    # ---------- skills, characteristics and other gains ----------

    def _total_levels(self) -> int:
        base = sum(self.skills.base.values())
        return base + sum(sum(v.values()) for v in self.skills.specialities.values())

    def gain(
        self,
        skill: str,
        speciality: str | None = None,
        level: int | None = None,
        *,
        cap: int = CREATION_SKILL_MAX,
    ) -> int:
        """A skill from a table: no level raises it by one (or to 1); a level sets it if that
        is higher (p16). Past level 4, or past 3 x (INT + EDU) levels in all, the gain is lost."""
        key = fold(skill)
        spec = fold(speciality) if speciality else None
        if spec == "any":
            spec = None
        specialised = key in WITH_SPECIALITIES
        if spec is not None:
            self._check_speciality(key, spec)
            spec = self.rules.speciality(key, spec)
        held_spec = self.skills.specialities.get(key, {})
        current = held_spec.get(spec) if spec else self.skills.base.get(key)
        if level == 0:
            if self.skills.level(key) is None:
                self.skills.set(key, 0)
            return self.skills.level(key) or 0
        if specialised and spec is None:
            raise RuleError(f"Choose a specialty of {key}.")
        new = (1 if current is None else current + 1) if level is None else level
        if current is not None and new <= current:
            return current
        room = SKILL_TOTAL_FACTOR * (self._body().full["INT"] + self._body().full["EDU"])
        new = min(new, cap, (current or 0) + max(0, room - self._total_levels()))
        if new <= (current or 0):
            self._note("skill gain lost to the limits", skill=label(key, spec))
            return current or 0
        self.skills.set(label(key, spec), new, has_specialities=specialised)
        if specialised:
            self.skills.base.setdefault(key, 0)
        return new

    def change(
        self, characteristic: str, delta: int, *, at_least: int | None = None, injury: bool = False
    ) -> int:
        """Raise or lower a characteristic for good. Above 15 a rise is lost, except that SOC
        past 15 becomes ship shares (p45)."""
        if characteristic.upper() == "PSI":
            if self.psi is None:
                self._note("PSI change ignored: PSI untested")
                return 0
            self.psi = max(0, self.psi + delta)
            return self.psi
        body = self._body()
        key = name(characteristic)
        target = body.full[key] + delta
        if at_least is not None:
            target = max(target, at_least)
        if target < body.full[key]:
            lost = body.reduce(key, body.full[key] - target)
            if injury and lost:
                record = self.careers[self.current] if self.current is not None else None
                self.injuries.append(
                    {
                        "characteristic": key,
                        "points": lost,
                        "career": record.career if record else None,
                        "rank": record.benefit_rank if record else 0,
                    }
                )
            return body.full[key]
        excess = max(0, target - HUMAN_MAX)
        body.full[key] = min(HUMAN_MAX, target)
        if key == "SOC" and excess:
            self.ship_shares += excess
        return body.full[key]

    def _resolve(self, effect: Effect, speciality: str | None) -> Effect:
        """Settle a skill's specialty without changing anything, so an option either applies
        whole or not at all."""
        if not isinstance(effect, SkillGain) or effect.level == 0:
            return effect
        spec = effect.speciality
        if effect.choices:
            if not isinstance(speciality, str) or fold(speciality) not in effect.choices:
                raise RuleError(f"Choose one of {', '.join(effect.choices)}.")
            spec = fold(speciality)
        elif spec in (None, "any") and isinstance(speciality, str) and speciality.strip():
            # One option can pair a skill that takes a specialty with one that does not; the
            # specialty named is for the first.
            if spec == "any" or self._takes_speciality(effect.skill):
                spec = fold(speciality)
        if spec == "any":
            spec = None
        self._check_speciality(effect.skill, spec)
        return SkillGain(effect.skill, spec, (), effect.level)

    def _takes_speciality(self, skill: str) -> bool:
        return skill in WITH_SPECIALITIES or skill in self.rules.specialities

    def _check_speciality(self, skill: str, spec: str | None) -> None:
        if spec is None:
            if skill in WITH_SPECIALITIES:
                raise RuleError(f"Choose a specialty of {skill}.")
            return
        if not self._takes_speciality(skill):
            raise RuleError(f"{skill} has no specialties.")
        self.rules.speciality(skill, spec)

    def _apply(self, effect: Effect, *, source: str) -> None:
        if isinstance(effect, SkillGain):
            self.gain(effect.skill, effect.speciality, effect.level)
        elif isinstance(effect, CharChange):
            self.change(effect.characteristic, effect.change, at_least=effect.at_least)
        elif isinstance(effect, ShipShares):
            if effect.dice:
                self.pending.append({"kind": "shares", "source": source, "dice": effect.dice})
            else:
                self.ship_shares += effect.count
        elif isinstance(effect, Item):
            if fold(effect.name) in self.rules.item_picks:
                # "Weapon" is a budget: the player names the thing before it goes on the sheet.
                self.pending.append({"kind": "item", "source": source, "benefit": effect.name})
            elif fold(effect.name) in {fold(i) for i in self.items}:
                self._repeat_item(effect.name, source)
            else:
                self.items.append(effect.name)
        elif isinstance(effect, Associate):
            for _ in range(effect.count):
                self.associates.append({"kind": effect.kind, "note": source})
        elif isinstance(effect, Text):
            self.pending.append({"kind": "text", "source": source, "text": effect.text})

    def _repeat_item(self, item: str, source: str) -> None:
        """A benefit item rolled again gives what p45-46 says for a repeat, not a second one."""
        key = fold(item)
        if key == "tas membership":
            self.ship_shares += 2
        elif key == "ship's boat":
            self.gain("pilot", "small craft")
        elif key == "personal vehicle":
            self._entry("Drive or Flyer", source)
        elif key == "scout ship" and self.step is Step.MUSTER:
            # "If you roll this benefit again, roll again": the roll is not spent.
            self.muster["rolls"] += 1
        elif key in REPEAT_MORTGAGE:
            # A further quarter of the mortgage paid off; four rolls pay it off (p45-46).
            self.items.append(f"{item} (a further 25% of the mortgage paid)")
        else:
            self.items.append(item)
        self._note("benefit rolled again", item=item)

    def _entry(self, text: str, source: str, then: Step | None = None) -> None:
        """Apply a table entry now if it needs no choice, or hold it for `choose`."""
        entry = parse_entry(text, items=self.rules.items)
        if not entry.needs_choice and not self._needs_speciality(entry.options[0]):
            for e in [self._resolve(e, None) for e in entry.options[0]]:
                self._apply(e, source=source)
            self._note("gained", entry=text, source=source)
            if then is not None:
                self._goto(then)
            return
        self.pending.insert(0, {"kind": "choice", "source": source, "entry": text, "then": then})

    def _needs_speciality(self, option: Sequence[Effect]) -> bool:
        for e in option:
            if isinstance(e, SkillGain) and e.level != 0:
                if e.choices or e.speciality == "any":
                    return True
                if e.speciality is None and e.skill in WITH_SPECIALITIES:
                    return True
        return False

    def choose(self, option: int = 0, speciality: str | None = None) -> None:
        """Settle a table entry that offers a choice or needs a specialty."""
        if not self.pending or self.pending[0]["kind"] != "choice":
            raise RuleError("There is no choice to make.")
        held = self.pending[0]
        entry: Entry = parse_entry(held["entry"], items=self.rules.items)
        if not 0 <= whole(option, "An option") < len(entry.options):
            raise RuleError(f"Pick option 1 to {len(entry.options)}.")
        resolved = [self._resolve(e, speciality) for e in entry.options[option]]
        self.pending.pop(0)
        for e in resolved:
            self._apply(e, source=held["source"])
        self._note("chose", entry=held["entry"], option=option, speciality=speciality)
        if held.get("then") is not None:
            self._goto(Step(held["then"]))

    def _goto(self, step: Step) -> None:
        self.step = step
        if step is Step.AGEING:
            self._ageing_or_end()

    def roll_shares(self, faces: Sequence[int]) -> int:
        if not self.pending or self.pending[0]["kind"] != "shares":
            raise RuleError("There are no ship shares to roll.")
        got = dice.read(self.pending[0]["dice"], faces).total
        self.pending.pop(0)
        self.ship_shares += got
        self._note("ship shares", dice=list(faces), count=got)
        return got

    def reopen_item(self, index: int) -> None:
        """A budget benefit kept by its bare name ("Weapon", on a sheet made before the pack
        priced it) goes back to the picker, so the player can name the thing."""
        if not 0 <= whole(index, "An item") < len(self.items):
            raise RuleError("Name one of this Traveller's items.")
        name = self.items[index]
        if fold(name) not in self.rules.item_picks or not self.rules.gear_for(name):
            raise RuleError(f"{name} is not a benefit to choose within a budget.")
        if self.pending:
            raise RuleError("Settle what is open first.")
        self.items.pop(index)
        self.pending.insert(
            0, {"kind": "item", "source": "a benefit kept by name", "benefit": name}
        )

    def repeats(self, benefit: str) -> bool:
        """Whether this budget benefit was already taken: a repeat may be a skill level."""
        key = fold(benefit)
        return any(
            e.get("what") == "item chosen" and fold(str(e.get("benefit", ""))) == key
            for e in self.log
        )

    def pick_item(
        self,
        gear: str | None = None,
        skill: str | None = None,
        speciality: str | None = None,
    ) -> str:
        """Name the thing a budget benefit buys ("Weapon" becomes an Autopistol), or on a
        repeat take a level in one of its related skills instead."""
        if not self.pending or self.pending[0]["kind"] != "item":
            raise RuleError("There is no benefit item to choose.")
        benefit = str(self.pending[0]["benefit"])
        pick = self.rules.item_picks.get(fold(benefit))
        if pick is None or (skill is None and not self.rules.gear_for(benefit)):
            # The pack no longer prices this benefit, or lists nothing within it: it is kept
            # by name for the referee, never left blocking the lifepath.
            if gear is not None or skill is not None:
                raise RuleError(f"The rules list nothing to choose for {benefit}.")
            self.pending.pop(0)
            self.items.append(benefit)
            self._note("item chosen", benefit=benefit, item=benefit)
            return benefit
        if (gear is None) == (skill is None):
            raise RuleError("Choose one item, or one skill.")
        if gear is not None:
            found = self.rules.catalogue.get(gear)
            if found is None or not pick.allows(found):
                raise RuleError(
                    f"A {benefit} is something costing at most Cr{pick.budget} at TL{pick.tl}."
                )
            self.pending.pop(0)
            self.items.append(found.name)
            self._note("item chosen", benefit=benefit, item=found.name, cost=found.cost)
            return found.name
        assert skill is not None
        base, spec = _split(skill)
        if not self.repeats(benefit) or fold(base) not in {fold(x) for x in pick.repeat_skills}:
            raise RuleError(
                f"A repeated {benefit} may be a level in "
                f"{' or '.join(pick.repeat_skills) or 'no skill'}."
            )
        self.gain(base, speciality or spec, None)
        self.pending.pop(0)
        self._note("item chosen", benefit=benefit, skill=base, speciality=speciality or spec)
        return base

    def describe_associate(self, index: int, about: str | None) -> None:
        """The player's own line or two on who an associate is ("my old CO, who blames me
        for the accident"). None marks it skipped, so the screen stops asking."""
        if not 0 <= whole(index, "An associate") < len(self.associates):
            raise RuleError("Name one of this Traveller's associates.")
        text = " ".join((about or "").split())
        if len(text) > ABOUT_MAX:
            raise RuleError(f"Keep it to {ABOUT_MAX} characters: a sentence or two.")
        self.associates[index]["about"] = text

    def term_note(self, term: int, text: str | None) -> None:
        """The player's account of a term: what happened, who they met, what it meant. Any
        term lived; empty text takes the note away. The rules never
        read it; the written history at the end does."""
        # The term under way counts until the life is done; after that there is none.
        last = self.terms if self.step in (Step.DONE, Step.DEAD) else self.terms + 1
        if not 1 <= whole(term, "A term") <= last:
            raise RuleError("Write about a term this Traveller has lived.")
        words = (text or "").strip()
        if len(words) > NOTE_MAX:
            raise RuleError(f"Keep a term's note to {NOTE_MAX} characters.")
        if words:
            self.notes[str(term)] = words
        else:
            self.notes.pop(str(term), None)

    def acknowledge(self) -> None:
        """Clear a note the engine could not type, once the player has applied it by hand."""
        if not self.pending or self.pending[0]["kind"] != "text":
            raise RuleError("There is no note to acknowledge.")
        self._note("applied by hand", text=self.pending.pop(0)["text"])

    # ---------- the start of a term ----------

    def _education_open(self) -> bool:
        return (
            self.terms < EDUCATION_LAST_TERM
            and not self.education.get("entered")
            and not self.term.get("tried_education")
        )

    def enter_education(
        self, education_id: str, faces: Sequence[int], applies: Sequence[int] = ()
    ) -> bool:
        """University or a military academy, in place of a career in term 1, 2 or 3 (p13).
        `applies` lists which of the entry's worded DMs hold for this Traveller."""
        self._ready(Step.TERM)
        self._begin()
        if self.current is not None and not self._record().mustered:
            raise RuleError("Leave the current career first.")
        if self.forced_next:
            raise RuleError("This term is already decided.")
        if self.term.get("failed_qualification"):
            raise RuleError("After a failed qualification, take the draft or Drifter (p17).")
        if not self._education_open():
            raise RuleError("Education is only open, once, in terms 1 to 3.")
        edu = self.rules.education.get(education_id)
        if edu is None:
            raise RuleError(f"There is no education {education_id!r}.")
        career = self.rules.career(edu.academy_of) if edu.academy_of else None
        dms = self.worded_dms(edu.entry_dms, applies)
        ok, _, _ = self._roll(f"{edu.name} entry", faces, edu.entry, dms)
        self.term = {"kind": "education", "tried_education": True}
        if not ok:
            # p13: a failed entry must try a career this term, and then the draft.
            return False
        # p14: education may follow a career term or two; what it opens is for the first
        # career entered after it, so the careers before it are counted.
        self.education = {
            "id": edu.id,
            "entered": True,
            "academy": edu.academy_of,
            "careers_before": len(self.careers),
        }
        if career is not None:
            for text in career.tables["service_skills"]:
                self._train(text)
            self.step = Step.EDUCATION_EVENT
        else:
            self.change("EDU", 1)
            self.step = Step.EDUCATION_SKILLS
        return True

    def education_skills(self, level_0: str, level_1: str) -> None:
        """University: one listed skill at 0 and another at 1 (p13)."""
        self._ready(Step.EDUCATION_SKILLS)
        edu = self.rules.education[self.education["id"]]
        listed = {_strip_any(s) for s in edu.skills}
        picks = [level_0, level_1]
        if any(_strip_any(p) not in listed and fold(p).split(" (")[0] not in listed for p in picks):
            raise RuleError("Pick both skills from the university's list.")
        if fold(level_0) == fold(level_1):
            raise RuleError("Pick two different skills.")
        base0, spec0 = _split(level_0)
        base1, spec1 = _split(level_1)
        # The level-0 skill rises to 1 on graduation, so it names its specialty now: a
        # graduation that then asked for one would have no way to take it.
        self._check_speciality(fold(base0), fold(spec0) if spec0 else None)
        self._check_speciality(fold(base1), fold(spec1) if spec1 else None)
        self.gain(base0, spec0, 0)
        self.gain(base1, spec1, 1)
        self.education["skills"] = [level_0, level_1]
        self.step = Step.EDUCATION_EVENT

    def education_event(self, faces: Sequence[int]) -> None:
        self._ready(Step.EDUCATION_EVENT)
        self._table_event("pre_career_education_events", faces, then=Step.GRADUATION)

    def graduate(self, faces: Sequence[int]) -> bool:
        self._ready(Step.GRADUATION)
        edu = self.rules.education[self.education["id"]]
        if self.term.get("no_graduation"):
            self._note("did not graduate this term")
            self.education["graduated"] = False
            return self._end_term()
        dms: list[DM] = []
        if edu.academy_of:
            # p14: an academy's graduation roll is eased by END 8+ and by SOC 8+.
            if self._body().full["END"] >= 8:
                dms.append(DM("END 8+", 1))
            if self._body().full["SOC"] >= 8:
                dms.append(DM("SOC 8+", 1))
        ok, total, natural = self._roll(f"{edu.name} graduation", faces, edu.graduation, dms)
        honours = ok and total >= edu.honours
        self.education.update(graduated=ok, honours=honours, natural=natural)
        if ok and edu.academy_of:
            self.change("EDU", 1)
            if honours:
                self.change("SOC", 1)
        elif ok:
            for text, level in zip(self.education["skills"], (1, 2), strict=True):
                base, spec = _split(text)
                self.gain(base, spec, level)
            self.change("EDU", 2)
        return self._end_term()

    def worded_dms(self, dms: Sequence[Any], applies: Sequence[int] = ()) -> list[DM]:
        """The DMs an entry roll's words give. Those that name the term, the age or a
        characteristic ("DM-2 if in Term Two", "DM-2 if you are aged 30 or more", "DM+1 if
        SOC 9+", p14-15, p22, p34) the engine decides from the sheet; any other is the
        player's to name in `applies`."""
        if any(not 0 <= i < len(dms) for i in applies) or len(set(applies)) != len(applies):
            raise RuleError("Name each DM that applies once, by its number.")
        out: list[DM] = []
        for i, d in enumerate(dms):
            holds = self._dm_holds(str(d.text))
            if holds is not None and i in applies:
                raise RuleError(f"{d.text}: the sheet decides that one.")
            if holds or (holds is None and i in applies):
                out.append(DM(d.text, d.value))
        return out

    def _dm_holds(self, text: str) -> bool | None:
        """Whether a worded DM's condition holds now, or None for one the engine can't read.
        It is read at the start of a term, so the term is the one about to be served."""
        low = text.lower()
        term = _TERM_WORD.search(low)
        if term:
            return self.terms + 1 == _TERM_NUMBERS[term.group(1)]
        aged = _AGED.search(low)
        if aged:
            return self.age >= int(aged.group(1))
        char = _CHAR_AT_LEAST.search(text)
        if char and self.chars is not None and name(char.group(1)) in NAMES:
            return self.chars.full[name(char.group(1))] >= int(char.group(2))
        return None

    def _qualify_dms(self, career: Career, assignment: str, applies: Sequence[int]) -> list[DM]:
        dms = self.worded_dms(career.qualification_dms, applies)
        entered = len({c.career for c in self.careers} - {career.id})
        if entered and career.previous_career_dm:
            dms.append(DM("previous careers", career.previous_career_dm * entered))
        listed = {(career.id, None), (career.id, assignment)} & UNIVERSITY_CAREERS
        if self.education.get("graduated") and not self.education.get("academy") and listed:
            dms.append(DM("university", 2 if self.education.get("honours") else 1))
        return dms + self._take_dm("qualification")

    def qualify(
        self,
        career_id: str,
        assignment: str,
        faces: Sequence[int] = (),
        *,
        applies: Sequence[int] = (),
        characteristic: str | None = None,
    ) -> bool:
        """Try to enter a career (or a new assignment) at the start of a term (p16, p18)."""
        self._ready(Step.TERM)
        self._begin()
        if self.forced_next:
            raise RuleError("This term is already decided; take the career it names.")
        career = self.rules.career(career_id)
        career.assignment(assignment)
        if career.optional:
            raise RuleError(f"{career.name} is an optional rule that is not on.")
        if self.term.get("failed_qualification") and career.qualification is not None:
            raise RuleError("One qualification a term; take the draft or Drifter.")
        record = self.careers[self.current] if self.current is not None else None
        same = record is not None and not record.mustered and record.career == career_id
        if same and career_id not in ASSIGNMENT_WITHIN and career_id != "prisoner":
            raise RuleError(f"A new {career.name} assignment means leaving the career first.")
        if record is not None and not record.mustered and not same:
            raise RuleError("Leave the current career first.")
        if career.forced_only and not same:
            raise RuleError(f"Nobody enters {career.name} by choice.")
        left = self.last_left
        again = bool(left and left["career"] == career_id and left["after_term"] == self.terms)
        # p18: changing assignment outside the careers that allow it within means leaving and
        # qualifying again, so a new assignment of the career just left may be tried.
        new_assignment = bool(
            left
            and career_id not in ASSIGNMENT_WITHIN
            and not left.get("ejected")
            and left.get("assignment") != assignment
        )
        if not same and again and career_id != "drifter" and not new_assignment:
            raise RuleError("A career left last term cannot be re-entered this term.")
        keep = self.term.get("tried_education")
        if career.qualification is None:
            ok = True
        elif self.crisis:
            self._note(f"{career.name} qualification failed: an aging crisis bars it")
            ok = False
        elif (
            career.automatic_at
            and self._body().full[career.automatic_at[0]] >= career.automatic_at[1]
        ):
            self._note(f"{career.name}: automatic qualification")
            ok = True
        elif self._academy_entry(career_id):
            self._note(f"{career.name}: entry by academy")
            ok = True
        else:
            dms = self._qualify_dms(career, assignment, applies)
            ok, _, _ = self._roll(
                f"{career.name} qualification",
                faces,
                career.qualification,
                dms,
                characteristic=characteristic,
            )
        self.term = {"kind": "career", "tried_education": keep}
        if not ok:
            if same and record is not None:
                # p18: a failed change of assignment keeps the old one, with no penalty.
                self._continue(record)
                return False
            self.term["failed_qualification"] = True
            return False
        if same and record is not None:
            record.assignment = assignment
            self._continue(record)
            return True
        self._enter(career, assignment)
        return True

    def _first_after_education(self, entered: int = 0) -> bool:
        """Whether the careers entered since education (counting `entered` just now) are
        none yet: "the first career attempted after graduation" (p15). Sheets saved before
        the count was kept had no career before education."""
        before = int(self.education.get("careers_before", 0))
        return bool(self.education.get("entered")) and len(self.careers) - entered == before

    def _academy_entry(self, career_id: str) -> bool:
        edu = self.education
        return bool(
            self._first_after_education()
            and edu.get("academy") == career_id
            and (edu.get("graduated") or edu.get("natural", 0) > 2)
        )

    def draft(self, face: int) -> str:
        """Once in a life, after failing to qualify: 1D on the draft table (p18)."""
        self._ready(Step.TERM)
        self._begin()
        if self.drafted:
            raise RuleError("The draft is taken only once in a life.")
        if not self.term.get("failed_qualification"):
            raise RuleError("The draft follows a failed qualification.")
        row = self.rules.table("draft").row(dice.read("1D", [face]).total)
        self.drafted = True
        self._note("drafted", dice=[face], result=row.text)
        career = self.rules.career(str(row.extra["career"]))
        assignment = str(row.extra.get("assignment", "any"))
        self.term = {"kind": "career", "drafted": True}
        if assignment == "any":
            self.forced_next = {"career": career.id, "why": "draft"}
            self.term["choose_assignment"] = True
        else:
            self._enter(career, assignment)
        return career.id

    def take_forced(self, assignment: str) -> None:
        """Enter the career an event, the draft or a sentence named, in an assignment."""
        self._ready(Step.TERM)
        self._begin()
        if not self.forced_next:
            raise RuleError("No career is waiting.")
        record = self.careers[self.current] if self.current is not None else None
        career = self.rules.career(self.forced_next["career"])
        career.assignment(assignment)
        if record is not None and not record.mustered:
            raise RuleError("Leave the current career first.")
        named = self.forced_next.get("assignment")
        if named and named != assignment:
            raise RuleError(f"The {career.name} assignment is {named}.")
        self.forced_next = None
        self.term = {"kind": "career", "drafted": bool(self.term.get("drafted"))}
        self._enter(career, assignment)

    def continue_career(self) -> None:
        self._ready(Step.TERM)
        self._begin()
        record = self._record()
        if record.mustered:
            raise RuleError("That career is over.")
        self.term = {"kind": "career"}
        self._continue(record)

    def _continue(self, record: CareerRecord) -> None:
        self.term.update(first_in_career=False)
        if record.career == "prisoner" and self.parole is None:
            raise RuleError("A prisoner has a parole threshold.")
        self.step = Step.SKILL_ROLL

    def _enter(self, career: Career, assignment: str) -> None:
        first_ever = not self.careers
        self.careers.append(CareerRecord(career.id, assignment))
        self.current = len(self.careers) - 1
        self.term.update(kind="career", first_in_career=True, first_ever=first_ever)
        self._note(f"entered {career.name}", assignment=assignment)
        if (
            self._first_after_education(entered=1)
            and self.education.get("graduated")
            and self.education.get("academy") == career.id
        ):
            self.term["academy_skills"] = True
        if career.id == "prisoner":
            self.pending.append({"kind": "parole", "source": "Prisoner: parole threshold"})
        self.step = Step.BASIC_TRAINING

    def roll_parole(self, faces: Sequence[int]) -> int:
        if not self.pending or self.pending[0]["kind"] != "parole":
            raise RuleError("No parole threshold to roll.")
        total = dice.read(PAROLE_DICE, faces).total
        self.pending.pop(0)
        self.parole = min(PAROLE_MAX, total)
        self._note("parole threshold", dice=list(faces), value=self.parole)
        return self.parole

    # ---------- a career term ----------

    def _train(self, text: str) -> None:
        """Basic training: every skill in an entry at level 0; characteristic entries give
        nothing."""
        for option in parse_entry(text, items=self.rules.items).options:
            for e in option:
                if isinstance(e, SkillGain) and self.skills.level(e.skill) is None:
                    self.skills.set(e.skill, 0)

    def basic_training(self, pick: int | None = None, option: int | None = None) -> None:
        """p16: the first career gives every service skill at 0; later careers one of them.
        Citizens and Drifters train from their assignment's table."""
        self._ready(Step.BASIC_TRAINING)
        record, career = self._record(), self._career()
        table = career.tables[
            record.assignment if career.id in ASSIGNMENT_TRAINING else "service_skills"
        ]
        if self.term.get("first_ever"):
            if pick is not None or option is not None:
                raise RuleError("A first career trains in every skill; nothing to pick.")
            for text in table:
                self._train(text)
        else:
            if pick is None or not 0 <= whole(pick, "The pick") < len(table):
                raise RuleError(f"Pick one skill from 1 to {len(table)} to train in.")
            options = parse_entry(table[pick], items=self.rules.items).options
            if option is None and len(options) == 1:
                option = 0
            if option is None or not 0 <= whole(option, "The option") < len(options):
                raise RuleError(f"{table[pick]}: pick one of {len(options)} to train in.")
            chosen = options[option]
            if not any(isinstance(e, SkillGain) for e in chosen):
                raise RuleError(f"{table[pick]} is not a skill to train in.")
            for e in chosen:
                if isinstance(e, SkillGain) and self.skills.level(e.skill) is None:
                    self.skills.set(e.skill, 0)
        self._note("basic training", career=career.id)
        # p17: a rank's bonus comes on attaining it, and a new career starts at rank 0 (Army
        # Gun Combat 1, Prisoner Melee (unarmed) 1); after training, so it lands on its 0.
        self._rank_bonus(0, officer=False)
        self._after_training()

    def _after_training(self) -> None:
        if self.term.pop("academy_skills", False):
            self.step = Step.ACADEMY_SKILLS
        elif self._early_commission_open() and not self.term.get("early_done"):
            self.step = Step.EARLY_COMMISSION
        else:
            self.step = Step.SURVIVAL

    def _early_commission_open(self) -> bool:
        edu = self.education
        career = self._career()
        return bool(
            career.military
            and self._first_after_education(entered=1)
            and edu.get("graduated")
            and (not edu.get("academy") or edu.get("academy") == career.id)
        )

    def early_commission(self, faces: Sequence[int] = ()) -> bool:
        """p13-14: a graduate's commission roll before the first term; an academy graduate
        with honors passes it outright."""
        self._ready(Step.EARLY_COMMISSION)
        career = self._career()
        edu = self.education
        if edu.get("academy") and edu.get("honours"):
            ok = True
            self._note("commissioned: academy honors")
        else:
            bonus = 2 if edu.get("academy") or edu.get("honours") else 0
            dms = [DM("graduate", bonus)] if bonus else []
            assert career.commission is not None
            ok, _, _ = self._roll("early commission", faces, career.commission, dms)
        if ok:
            self._commission()
        self.term["early_done"] = True
        self.step = Step.SURVIVAL
        return ok

    def skip_early_commission(self) -> None:
        self._ready(Step.EARLY_COMMISSION)
        self.term["early_done"] = True
        self.step = Step.SURVIVAL

    def academy_skills(self, picks: Sequence[tuple[int, str | None]]) -> None:
        """p14: an academy graduate entering its career raises three service skills to 1;
        each pick is a table position and, for a skill with specialities, the speciality."""
        self._ready(Step.ACADEMY_SKILLS)
        table = self._career().tables["service_skills"]
        spots = [i for i, _ in picks]
        if len(picks) != 3 or len(set(spots)) != 3 or any(not 0 <= i < len(table) for i in spots):
            raise RuleError("Pick three different service skills.")
        gains = []
        for i, spec in picks:
            entry = parse_entry(table[i], items=self.rules.items)
            skill = next((e for e in entry.options[0] if isinstance(e, SkillGain)), None)
            if skill is None:
                raise RuleError(f"{table[i]} is not a skill.")
            if skill.skill in WITH_SPECIALITIES and not (spec or skill.speciality):
                raise RuleError(f"Choose a specialty of {skill.skill}.")
            gains.append((skill.skill, spec or skill.speciality))
        for skill_name, spec in gains:
            self.gain(skill_name, spec, 1)
        self._note("academy service skills", skills=[label(a, b) for a, b in gains])
        self._after_training()

    def tables(self) -> list[str]:
        record, career = self._record(), self._career()
        return career.skill_tables(
            record.assignment, edu=self._body().full["EDU"], officer=record.officer
        )

    def skill_roll(self, table: str, face: int) -> str:
        """Roll 1D on one of the career's skill tables (p16)."""
        self._ready(Step.SKILL_ROLL)
        if table not in self.tables():
            raise RuleError(f"Roll on one of: {', '.join(self.tables())}.")
        text = self._career().tables[table][dice.read("1D", [face]).total - 1]
        self._note("skill roll", table=table, dice=[face], result=text)
        then = Step(self.term.pop("after_roll", Step.SURVIVAL))
        self._entry(text, f"{table} table", then)
        return text

    def survival(self, faces: Sequence[int], characteristic: str | None = None) -> bool:
        """p16: fail and roll a mishap; a natural 2 always fails."""
        self._ready(Step.SURVIVAL)
        record, career = self._record(), self._career()
        target = career.assignment(record.assignment).survival
        lasting = record.survival_dm
        dms = [DM("for this career, from an event", lasting)] if lasting else []
        dms += self._take_dm("survival")
        ok, _, natural = self._roll("survival", faces, target, dms, characteristic=characteristic)
        ok = ok and natural != 2
        if ok:
            self.step = Step.EVENT
        else:
            self.term["mishap"] = True
            record.lost_benefits += 1
            self.step = Step.MISHAP
        return ok

    def mishap(self, face: int) -> None:
        self._ready(Step.MISHAP)
        career = self._career()
        row = career.mishaps[dice.read("1D", [face]).total - 1]
        # A mishap ends the career unless it says otherwise; a prisoner is never ejected.
        self.term["ejected"] = career.id != "prisoner"
        # p16: still in the career after the survival roll, the term goes on to its event.
        self._open("mishap", face, row.text, row.effects, then=Step.EVENT)

    def event(self, faces: Sequence[int]) -> None:
        self._ready(Step.EVENT)
        total = dice.read("2D", faces).total
        row = self._career().events[total]
        self._open("event", total, row.text, row.effects, then=Step.COMMISSION)

    def _open(
        self,
        kind: str,
        roll: int | Sequence[int],
        text: str,
        effects: Sequence[Mapping[str, Any]],
        then: Step,
    ) -> None:
        source = f"{self._career().name} {kind} {roll}"
        self._note(kind, roll=roll, text=text, source=source)
        self._hold(source, text, effects, then)

    def _table_event(self, table_id: str, faces: Sequence[int], then: Step) -> None:
        table = self.rules.table(table_id)
        total = dice.read(table.dice, faces).total
        row = table.row(total)
        source = f"{table_id.replace('_', ' ')} {total}"
        self._note("event", table=table_id, dice=list(faces), text=row.text, source=source)
        self._hold(source, row.text, row.effects, then)

    def _hold(
        self, source: str, text: str, effects: Sequence[Mapping[str, Any]], then: Step
    ) -> None:
        held: dict[str, Any] = {
            "kind": "event",
            "source": source,
            "text": text,
            "then": then.value,
            "applied": [],
            "rolls": [],
            # The parts of the text the pack left in words, which a screen offers as steps, each
            # with the table it was rolled on (None for the event itself).
            "untyped": [],
        }
        self.pending.append(held)
        self._effects(effects, source, held, text)

    def _effects(
        self,
        effects: Sequence[Mapping[str, Any]],
        source: str,
        held: dict[str, Any],
        text: str = "",
        table: str | None = None,
    ) -> None:
        """Apply the effects the pack typed; anything else (a rolled count, an unknown key) is
        listed on the event for the player to apply with `adjust`. An effect can queue a
        choice behind the event, so the event is passed in, never found by position. The words
        are always kept, with what was typed from them: a pack often types only part of a row
        ("reduce STR, DEX or END by 1" beside a typed "not ejected"), and the rest is still
        the player's to apply, while what was typed is never offered twice."""
        covered: list[dict[str, Any]] = []
        for e in effects:
            if not self._effect(e, source, held):
                held["applied"].append({"by_hand": dict(e)})
            else:
                held["applied"].append(dict(e))
                covered.append(dict(e))
        if text:
            held.setdefault("untyped", []).append(
                {"text": text, "table": table, "covered": covered}
            )

    def _effect(self, e: Mapping[str, Any], source: str, held: dict[str, Any]) -> bool:
        kind = next((k for k in ASSOCIATE_KINDS if k in e), None)
        if kind:
            count = _count(e[kind])
            if count is None:
                return False
            self.associates.extend({"kind": kind, "note": source} for _ in range(count))
        elif "dm_next" in e:
            value = _count(e.get("value"), signed=True)
            if value is None:
                return False
            key = str(e["dm_next"])
            self.dms[key] = self.dms.get(key, 0) + value
        elif "ejected" in e:
            self.term["ejected"] = bool(e["ejected"])
        elif e.get("promotion") or e.get("promoted"):
            self.term["promoted"] = True
        elif "lose_benefit" in e:
            if self.current is None:
                return False
            if e["lose_benefit"] == "all":
                self._record().no_benefits = True
                return True
            count = _count(e["lose_benefit"])
            if count is None:
                return False
            self._record().lost_benefits += count
        elif "parole_threshold" in e:
            change = _count(e["parole_threshold"], signed=True)
            if change is None:
                return False
            self._parole_change(change)
        elif e.get("fail_graduation"):
            self.term["no_graduation"] = True
        elif "characteristic" in e and "change" in e:
            change = _count(e["change"], signed=True)
            if change is None:
                return False
            self.change(str(e["characteristic"]), change)
        elif "gain" in e:
            self._entry(f"{e['gain']} {e.get('level', '')}".strip(), source)
        elif "roll" in e:
            table = str(e["roll"])
            options = roll_options(e, self.rules.tables.get(table), source)
            held["rolls"].append({"table": table, **options})
        elif "next_career" in e:
            self._force_next(str(e["next_career"]), source)
        else:
            return False
        return True

    def _force_next(self, career_id: str, why: str) -> None:
        """An event names the next term's career. In education that also ends the course
        unfinished (p15 errata: "if drafted, enter the new career next term, but do not
        graduate"), which this reads for any career an education event sends you to."""
        self.forced_next = {"career": career_id, "why": why, "term": self.terms}
        if self.term.get("kind") == "education":
            self.term["no_graduation"] = True

    def _parole_change(self, change: int) -> None:
        # p53: the threshold never goes above 12; at 0 any advancement total beats it.
        self.parole = min(PAROLE_MAX, max(0, (self.parole or 0) + change))

    def parole_roll(self, faces: Sequence[int], how: str, step: int | None = None) -> int:
        """p55: a prison event's die on the Parole Threshold: "reduce" takes 1D off it (the
        lawyer), "reroll" rolls it afresh at 1D+4 (a transfer). Made once per event step."""
        held = self._held_event()
        if how not in ("reduce", "reroll"):
            raise RuleError("A parole roll reduces the threshold by 1D or re-rolls it.")
        if self.parole is None:
            raise RuleError("Only a prisoner has a parole threshold.")
        record = self._step_record(held, step)
        if record is not None and "parole" in record:
            raise RuleError("That parole roll is already made.")
        if how == "reroll":
            self.parole = min(PAROLE_MAX, dice.read(PAROLE_DICE, faces).total)
        else:
            self._parole_change(-dice.read("1D", faces).total)
        if record is not None:
            record["parole"] = {"how": how, "value": self.parole}
        self._note("parole threshold", how=how, dice=list(faces), value=self.parole)
        return self.parole

    def event_roll(self, faces: Sequence[int], how: str | None = None) -> str:
        """Roll the table the open event sends the Traveller to (injury, life events...).
        Where the words offer it, `how` takes a set row instead ("result": "the same as a
        result of 2") or rolls several times and keeps the lowest ("lowest")."""
        held = self._held_event()
        if not held["rolls"]:
            raise RuleError("The event asks for no roll.")
        roll = held["rolls"][0]
        table_id = roll["table"]
        ways = roll_ways(roll)
        how = how or ways[0]
        if how not in ways:
            raise RuleError(f"This roll is taken as {' or '.join(ways)}.")
        if table_id == "mishap":
            found = self._career().mishaps[dice.read("1D", faces).total - 1]
            row_text, effects = found.text, found.effects
        elif table_id == WAR_DRAFT:
            row_text, effects = self._war_draft(held, faces), ()
        else:
            table = self.rules.table(table_id)
            if how == "result":
                total = int(roll["result"])
            elif how in ("lowest", "highest"):
                size = dice.parse(table.dice).faces_needed
                chunks = [faces[i : i + size] for i in range(0, len(faces), size)]
                keep = min if how == "lowest" else max
                total = keep(dice.read(table.dice, c).total for c in chunks)
            else:
                total = dice.read(table.dice, faces).total
            row = table.row(total)
            row_text, effects = row.text, row.effects
            if table_id == "draft":
                self.term["no_graduation"] = True
                self.forced_next = {"career": str(row.extra["career"]), "why": "draft"}
                if str(row.extra.get("assignment", "any")) != "any":
                    self.forced_next["assignment"] = str(row.extra["assignment"])
                self.drafted = True
        held["rolls"].pop(0)
        if "untyped" not in held:
            # Held before the words were kept: the event's own text counts when nothing typed.
            typed = any("by_hand" not in a for a in held["applied"])
            held["untyped"] = [] if typed else [{"text": held["text"], "table": None}]
        held["text"] += f"\n{table_id.replace('_', ' ')}: {row_text}"
        self._note("event roll", table=table_id, dice=list(faces), text=row_text)
        self._effects(effects, held["source"], held, row_text, table=table_id)
        return row_text

    def _war_draft(self, held: Mapping[str, Any], faces: Sequence[int]) -> str:
        """p15 education event 11: drafted on the event's own 1D career list, not the Draft
        table. It is no use of the once-a-life Draft (p18), and the errata lets
        it draft a Traveller more than once."""
        careers = war_draft_careers(str(held.get("text", "")))
        if careers is None:
            raise RuleError("This event drafts no one.")
        face = dice.read("1D", faces).total
        career = self.rules.career(careers[face])
        self._force_next(career.id, "draft")
        return f"Drafted into the {career.name}."

    def _held_event(self) -> dict[str, Any]:
        for p in self.pending:
            if p["kind"] == "event":
                return p
        raise RuleError("No event is open.")

    def adjust(self, kind: str, step: int | None = None, **args: Any) -> None:
        """Apply, by hand, what an event, mishap or benefit says in words. Each change is
        logged with the event it answers, and kept on the event's step when one is named."""
        held = self._held_event() if any(p["kind"] == "event" for p in self.pending) else None
        done = self._step_record(held, step) if held is not None else None
        if held is None and self.step not in (Step.MUSTER, Step.TERM_END, Step.DONE):
            raise RuleError("Nothing open to apply.")
        why = held["source"] if held else self.step.value

        def number(key: str) -> int:
            if key not in args:
                raise RuleError(f"A {kind} adjustment needs {key}.")
            return whole(args[key], key)

        def text(key: str) -> str:
            if not isinstance(args.get(key), str) or not args[key].strip():
                raise RuleError(f"A {kind} adjustment needs {key}.")
            return str(args[key]).strip()

        if kind == "skill":
            base, spec = _split(text("skill"))
            level = number("level") if args.get("level") is not None else None
            given = args.get("speciality")
            named = text("speciality") if given is not None and given != "" else None
            self.gain(base, named or spec, level)
        elif kind == "characteristic":
            self.change(text("characteristic"), number("change"), injury=bool(args.get("injury")))
        elif kind in ASSOCIATE_KINDS:
            self.associates.append({"kind": kind, "note": str(args.get("note", why))[:200]})
        elif kind == "convert_associate":
            idx = number("index")
            new = text("to")
            if not 0 <= idx < len(self.associates) or new not in ASSOCIATE_KINDS:
                raise RuleError("Name an associate and what they become.")
            self.associates[idx]["kind"] = new
        elif kind == "dm":
            which = text("which")
            if which not in DM_KINDS:
                raise RuleError(f"A DM is for one of {', '.join(DM_KINDS)}.")
            if args.get("lasting"):
                # p55 "DM+1 to all Survival rolls in this career": kept on the career, never
                # spent. Survival is the only roll the book gives such a DM.
                if which != "survival":
                    raise RuleError("Only a survival DM lasts the whole career.")
                self._record().survival_dm += number("value")
            else:
                self.dms[which] = self.dms.get(which, 0) + number("value")
        elif kind == "benefit_rolls" and args.get("all"):
            # "Lose all Benefit rolls from this career": rank's extra rolls go with them.
            self._record().no_benefits = True
            if self.step is Step.MUSTER:
                self.muster["rolls"] = 0
                self._mustered()
        elif kind == "benefit_rolls":
            delta = number("change")
            record = self._record()
            if delta >= 0:
                record.extra_benefits += delta
            else:
                record.lost_benefits -= delta
            if self.step is Step.MUSTER:
                # Rolls already counted at leaving; a change now moves what is left to roll.
                self.muster["rolls"] = max(0, self.muster["rolls"] + delta)
                if not self.muster["rolls"]:
                    self._mustered()
        elif kind == "eject":
            self.term["ejected"] = True
        elif kind == "stay":
            self.term["ejected"] = False
        elif kind == "must_continue":
            self.term["must_stay"] = True
        elif kind == "next_career":
            self._force_next(self.rules.career(text("career")).id, why)
        elif kind == "no_graduation":
            self.term["no_graduation"] = True
        elif kind == "promotion":
            self.term["promoted"] = True
        elif kind == "credits":
            self.credits += number("change")
        elif kind == "debt":
            self.debt += number("change")
        elif kind == "ship_shares":
            self.ship_shares = max(0, self.ship_shares + number("change"))
        elif kind == "item":
            self.items.append(text("name")[:120])
        elif kind == "parole":
            if self.parole is None:
                raise RuleError("Only a prisoner has a parole threshold.")
            self._parole_change(number("change"))
        elif kind == "psi":
            self.psi = number("value")
        elif kind == "table":
            if held is None:
                raise RuleError("A table roll belongs to an open event.")
            table = text("table")
            # "mishap" is the career's own mishap list, not a rules table.
            if table == "mishap":
                held["rolls"].append({"table": "mishap"})
            elif table == WAR_DRAFT:
                if war_draft_careers(str(held.get("text", ""))) is None:
                    raise RuleError("This event drafts no one.")
                held["rolls"].append({"table": WAR_DRAFT})
            else:
                found = self.rules.table(table)
                held["rolls"].append({"table": found.id, **roll_options(args, found, why)})
        else:
            raise RuleError(f"Unknown adjustment {kind!r}.")
        if done is not None:
            done.setdefault("applied", []).append({"kind": kind, "args": dict(args)})
        self._note("adjusted", kind=kind, args={k: v for k, v in args.items()}, why=why)

    @staticmethod
    def _step_record(held: dict[str, Any], step: int | None) -> dict[str, Any] | None:
        """What the screen's step `step` of a worded event has done: its check's result, its
        injury roll, the changes tapped. Kept on the event, so an earlier term's identical
        event never reads as done, and a step's roll is made once."""
        if step is None:
            return None
        if not 0 <= step < STEP_MAX:
            raise RuleError("No such step in the event.")
        return held.setdefault("steps", {}).setdefault(str(step), {})

    def injury_roll(
        self, characteristic: str, faces: Sequence[int], step: int | None = None
    ) -> int:
        """An injury that costs 1D of a physical characteristic: the die is rolled once the
        characteristic is named, and the loss counts as an injury for medical care."""
        held = self._held_event()
        char = name(characteristic)
        if char not in ("STR", "DEX", "END"):
            raise RuleError("An injury reduces STR, DEX or END.")
        record = self._step_record(held, step)
        if record is not None and "injury" in record:
            raise RuleError("That injury is already rolled.")
        lost = dice.read("1D", faces).total
        self.change(char, -lost, injury=True)
        if record is not None:
            record["injury"] = {"characteristic": char, "lost": lost}
        self._note("injury", characteristic=char, lost=lost)
        return lost

    def event_check(
        self,
        faces: Sequence[int],
        target: int,
        *,
        characteristic: str | None = None,
        skill: str | None = None,
        step: int | None = None,
    ) -> bool:
        """A roll an event asks for in words ('throw Gambler 8+', 'roll SOC 8+'). Named by
        its step, it is made once: a step's result stands."""
        held = self._held_event()
        record = self._step_record(held, step)
        if record is not None and "check" in record:
            raise RuleError("That step's roll is already made.")
        dms: list[DM] = []
        if characteristic:
            char = name(characteristic) if characteristic.upper() != "PSI" else "PSI"
            dms.append(DM(char, self._char_dm(char)))
        if skill:
            dms.append(DM(skill, self.skills.check_dm(skill)))
        ok, total, _ = self._roll(
            f"check for {held['source']}", faces, None, dms, target_number=target
        )
        outcome = "success" if ok else "failure"
        held["outcome"] = outcome
        if record is not None:
            record["check"] = outcome
            record["total"] = total
            record["target"] = target
        return ok

    def close_event(self) -> None:
        """Finish an event once its rolls and choices are done."""
        if not self.pending or self.pending[0]["kind"] != "event":
            raise RuleError("Settle the choices first." if self.pending else "No event is open.")
        held = self.pending[0]
        if held["rolls"]:
            raise RuleError("The event still has a roll to make.")
        self.pending.pop(0)
        then = Step(held["then"])
        # A mishap's close (EVENT; ADVANCEMENT on sheets saved before) ends a term it ejects.
        if then in (Step.EVENT, Step.ADVANCEMENT) and self.term.get("ejected"):
            self.step = Step.AGEING
            self._ageing_or_end()
            return
        if then is Step.COMMISSION and not self._commission_open():
            then = Step.ADVANCEMENT
        self.step = then

    def _commission_open(self) -> bool:
        record, career = self._record(), self._career()
        if not career.military or record.officer:
            return False
        edu = self.education
        failed_academy = edu.get("academy") == career.id and not edu.get("graduated")
        # p14: entering by academy without graduating bars the first term's commission.
        if failed_academy and self._first_after_education(entered=1) and record.terms == 0:
            return False
        return record.terms == 0 or self._body().full["SOC"] >= COMMISSION_ANY_TERM_SOC

    def commission(self, faces: Sequence[int]) -> bool:
        """p16: optional, in the first term or with SOC 9+; DM-1 per term after the first. An
        event that grants "a promotion or a commission" may be spent here instead: the commission
        comes without a roll. p16: "If you gain a commission, you may not roll for advancement
        in the same term", so a commission gained here ends the term's rolls."""
        self._ready(Step.COMMISSION)
        if self.term.pop("promoted", None):
            self._note("commissioned by an event")
            self._commission()
            self._commissioned()
            return True
        record, career = self._record(), self._career()
        assert career.commission is not None
        dms = [DM("terms after the first", -record.terms)] if record.terms else []
        # p16: an event's advancement DM may also be used on the commission roll, and is used
        # up there like any event DM, so it can't count again on a later advancement roll.
        dms += self._take_dm("advancement")
        dms += self._take_dm("commission")
        ok, _, _ = self._roll("commission", faces, career.commission, dms)
        if ok:
            self._commission()
            self._commissioned()
        else:
            self.step = Step.ADVANCEMENT
        return ok

    def _commissioned(self) -> None:
        # No advancement roll, so neither its must-leave on a low total nor its skill roll.
        self.step = Step.AGEING
        self._ageing_or_end()

    def skip_commission(self) -> None:
        self._ready(Step.COMMISSION)
        self.step = Step.ADVANCEMENT

    def _commission(self) -> None:
        record = self._record()
        self._rank_bonus(1, officer=True)
        record.enlisted_rank = record.rank
        record.officer_rank = 1

    def advancement(self, faces: Sequence[int] = (), characteristic: str | None = None) -> bool:
        """p16: mandatory. Success is a rank and an extra skill roll. A total no higher than
        the terms served ends the career; a natural 12 keeps the Traveller in it. A prisoner is
        released only by beating the parole threshold (p53)."""
        self._ready(Step.ADVANCEMENT)
        record, career = self._record(), self._career()
        target = career.assignment(record.assignment).advancement
        if self.term.get("promoted"):
            ok, total, natural = True, 99, 0
            self.dms.pop("advancement", None)
            self._note("promoted by an event")
        else:
            ok, total, natural = self._roll(
                "advancement",
                faces,
                target,
                self._take_dm("advancement"),
                characteristic=characteristic,
            )
        served = record.terms + 1
        if career.id == "prisoner":
            if total > (self.parole if self.parole is not None else PAROLE_MAX):
                self.term["must_leave"] = True
            else:
                self.term["must_stay"] = True
        elif natural == 12:
            self.term["must_stay"] = True
        elif not self.term.get("promoted") and total <= served:
            self.term["must_leave"] = True
        if ok:
            # Rank 6 is the top of every table; success there still earns the skill roll.
            if record.officer and (record.officer_rank or 0) < MAX_RANK:
                rank = (record.officer_rank or 0) + 1
                self._rank_bonus(rank, officer=True)
                record.officer_rank = rank
            elif not record.officer and record.rank < MAX_RANK:
                self._rank_bonus(record.rank + 1, officer=False)
                record.rank += 1
            self.term["after_roll"] = Step.AGEING.value
            self.step = Step.SKILL_ROLL
            return True
        self.step = Step.AGEING
        self._ageing_or_end()
        return False

    def _rank_bonus(self, rank: int, *, officer: bool) -> None:
        record, career = self._record(), self._career()
        table = career.rank_table(record.assignment, officer=officer)
        found = next((r for r in table if r.rank == rank), None)
        if found and found.bonus:
            self._entry(found.bonus, f"{career.name} rank {rank} bonus")

    # ---------- aging and the end of a term ----------

    def _ageing_or_end(self) -> None:
        if aging.ages(self.terms + 1):
            self.step = Step.AGEING
            return
        self._end_term()

    def age_roll(self, faces: Sequence[int]) -> aging.Ageing:
        """p47: 2D minus total terms, at the end of the fourth term and each after."""
        self._ready(Step.AGEING)
        if not aging.ages(self.terms + 1):
            raise RuleError("No aging roll yet.")
        result = check(faces, aging.ageing_dms(self.terms + 1), 0)
        effect = aging.ageing(result.total)
        self._note("ageing", **result.to_dict())
        if effect == aging.NO_EFFECT:
            self._end_term()
        else:
            self.pending.append(
                {
                    "kind": "ageing",
                    "source": "ageing",
                    "effect": [effect.physical_2, effect.physical_1, effect.mental_1],
                }
            )
        return effect

    def age_picks(
        self, by_two: Sequence[str] = (), by_one: Sequence[str] = (), mental: Sequence[str] = ()
    ) -> bool:
        if not self.pending or self.pending[0]["kind"] != "ageing":
            raise RuleError("No aging to apply.")
        p2, p1, m1 = self.pending[0]["effect"]
        crisis = aging.apply_ageing(
            self._body(), aging.Ageing(p2, p1, m1), by_two=by_two, by_one=by_one, mental=mental
        )
        self.pending.pop(0)
        self._note("aged", by_two=list(by_two), by_one=list(by_one), mental=list(mental))
        if crisis:
            self.pending.append(
                {"kind": "crisis", "source": "aging crisis", "aged": [*by_two, *by_one, *mental]}
            )
            return True
        self._end_term()
        return False

    def ageing_crisis(self, face: int | None) -> None:
        """Pay 1D x Cr10000 for care (into debt, if need be) or die (p47)."""
        if not self.pending or self.pending[0]["kind"] != "crisis":
            raise RuleError("No aging crisis.")
        if face is not None:
            dice.check_face(face)
        held = self.pending.pop(0)
        if face is None:
            self.step = Step.DEAD
            self._note("died of old age")
            return
        self.debt += aging.crisis_cost(face)
        aging.survive_crisis(self._body(), held["aged"])
        self.crisis = True
        self._note("survived an aging crisis", dice=[face])
        self._end_term()

    def _end_term(self) -> bool:
        self.terms += 1
        self.between = True
        self.age += TERM_YEARS
        if self.term.get("kind") == "education":
            self.step = Step.TERM
            self.term = {}
            return bool(self.education.get("graduated"))
        record = self._record()
        # A term cut short by a mishap still counts in full (p16); only its benefit is lost.
        record.terms += 1
        forced_out = self.term.get("ejected") or self.term.get("must_leave")
        if self.forced_next and self.forced_next["career"] != record.career:
            forced_out = True
        elif self.forced_next:
            # Named during this term, it binds the next one: the Traveller stays on.
            if self.forced_next.get("term") == self.terms - 1:
                self.term["must_stay"] = True
            self.forced_next = None
        if forced_out and not (self.term.get("must_stay") and not self.term.get("ejected")):
            self._leave()
        else:
            self.step = Step.TERM_END
        return True

    def stay(self) -> None:
        """Stay in the career; the next term starts with a choice to carry on or to try a
        new assignment."""
        self._ready(Step.TERM_END)
        self.term = {"must_stay": True} if self.term.get("must_stay") else {}
        self.step = Step.TERM

    def leave(self) -> None:
        self._ready(Step.TERM_END)
        if self.term.get("must_stay"):
            raise RuleError("The Traveller must stay in this career another term.")
        self._leave()

    # ---------- mustering out ----------

    def _leave(self) -> None:
        record, career = self._record(), self._career()
        rolls = record.terms - record.lost_benefits + record.extra_benefits
        rolls += rank_bonus_rolls(record.benefit_rank)
        if record.no_benefits:
            rolls = 0
        self.muster = {"rolls": max(0, rolls), "dm": 1 if record.benefit_rank >= 5 else 0}
        if record.terms >= aging.PENSION_MIN_TERMS:
            self.pension += aging.pension(record.terms, eligible=career.id not in NO_PENSION)
        self._note(f"left {career.name}", benefit_rolls=self.muster["rolls"])
        self.last_left = {
            "career": career.id,
            "assignment": record.assignment,
            "after_term": self.terms,
            "ejected": bool(self.term.get("ejected") or self.term.get("must_leave")),
        }
        self.term = {}
        self.step = Step.MUSTER
        if not self.muster["rolls"]:
            self._mustered()

    def muster_roll(self, column: str, face: int) -> str:
        """p17, p44: one roll on the Cash or Benefits column; cash at most three times in a
        life; DM+1 on cash with Gambler, and on both at rank 5+."""
        self._ready(Step.MUSTER)
        career = self._career()
        if column not in ("cash", "benefits"):
            raise RuleError("Roll on cash or benefits.")
        dms = [DM("rank 5+", 1)] if self.muster["dm"] else []
        if column == "cash":
            if self.cash_rolls >= CASH_ROLLS_MAX:
                raise RuleError("Cash is rolled at most three times in a life.")
            if self.skills.level("gambler") is not None:
                dms.append(DM("Gambler", 1))
        if self.muster["rolls"] <= 0:
            raise RuleError("No benefit rolls are left.")
        natural = dice.read("1D", [face]).total
        dms += self._take_dm("benefit")
        total = natural + sum(d.value for d in dms)
        row = max(1, min(7, total)) - 1
        if column == "cash":
            self.cash_rolls += 1
            self.credits += career.cash[row]
            result = f"Cr{career.cash[row]}"
        else:
            result = career.benefits[row]
            try:
                # The entry is checked whole before it changes anything, so a refusal here
                # leaves the roll unspent.
                self._entry(result, f"{career.name} benefit")
            except RuleError:
                self._spend = []
                raise
        self._spend_dms()
        self.muster["rolls"] -= 1
        self._note(column, dice=[face], dms=[d.__dict__ for d in dms], result=result)
        if self.muster["rolls"] <= 0:
            self._mustered()
        return result

    def _mustered(self) -> None:
        record = self._record()
        record.mustered = True
        self.muster = {}
        self.step = Step.DONE if self.finishing else Step.TERM

    # ---------- finishing ----------

    def finish(self) -> None:
        """End the lifepath: leave any career (and muster out), then the group steps."""
        self._ready(Step.TERM)
        if self.forced_next or self.term.get("must_stay"):
            raise RuleError("This term is already decided.")
        self.finishing = True
        if self.current is not None and not self._record().mustered:
            self.term = {"kind": "career"}
            self._leave()
            return
        self.step = Step.DONE

    def medical_care(self, injury: int, faces: Sequence[int]) -> int:
        """Restore an injury's points at Cr5000 each; the employer pays a share on 2D + rank
        (p47, p50). Unpaid cost becomes debt. Returns what the Traveller owes."""
        self._ready(Step.DONE)
        if not 0 <= whole(injury, "The injury") < len(self.injuries):
            raise RuleError("No such injury.")
        total = dice.read("2D", faces).total + int(self.injuries[injury]["rank"])
        hurt = self.injuries.pop(injury)
        share = medical_cover(str(hurt["career"] or ""), total) if hurt["career"] else 0
        cost = hurt["points"] * RESTORE_COST * (100 - share) // 100
        self._body().full[hurt["characteristic"]] += hurt["points"]
        paid = min(self.credits, cost)
        self.credits -= paid
        self.debt += cost - paid
        self._note("medical care", dice=list(faces), covered=share, cost=cost)
        return cost - paid

    def settle_debt(self) -> int:
        """p50: debts are paid from cash before play; what is left stays owed."""
        paid = min(self.credits, self.debt)
        self.credits -= paid
        self.debt -= paid
        return self.debt

    def connection(self, skill: str, with_traveller: str) -> int:
        """p17: a skill for an event shared with another Traveller; two at most, each with a
        different Traveller, never Jack-of-all-Trades, never above 3."""
        self._ready(Step.DONE)
        who = with_traveller.strip()
        if not who or who in self.connections or len(self.connections) >= CONNECTIONS_MAX:
            raise RuleError("Up to two connections, each with a different Traveller.")
        base, spec = _split(skill)
        if fold(base) == JOAT:
            raise RuleError("A connection cannot give Jack-of-all-Trades.")
        key = fold(base)
        canon = self.rules.speciality(key, fold(spec)) if spec else None
        held = self.skills.level(label(key, canon)) or 0
        if held >= CONNECTION_SKILL_MAX:
            raise RuleError(f"A connection cannot raise a skill above {CONNECTION_SKILL_MAX}.")
        got = self.gain(base, spec, None, cap=CONNECTION_SKILL_MAX)
        if got <= held:
            raise RuleError("The skill limits leave no room for this connection.")
        self.connections.append(who)
        self._note("connection", skill=skill, with_traveller=who)
        return got

    def package_skill(self, package: str, index: int, speciality: str | None = None) -> int:
        """A turn's pick from the group's skill package (p48): the skill at its listed level,
        if that is higher. Each entry goes to one Traveller, so one lifepath takes it once."""
        self._ready(Step.DONE)
        entries = self.rules.packages.get(package)
        if entries is None:
            raise RuleError(f"There is no skill package {package!r}.")
        if not 0 <= whole(index, "The pick") < len(entries):
            raise RuleError(f"Pick a skill from 1 to {len(entries)}.")
        picked = f"{package}:{index}"
        if any(not p.startswith(f"{package}:") for p in self.package_skills):
            raise RuleError("A group takes its skills from one package.")
        if picked in self.package_skills:
            raise RuleError("That package skill is already taken.")
        text = entries[index].strip()
        level = int(text[-1]) if text[-1:].isdigit() else 1
        base, spec = _split(text[:-1].strip() if text[-1:].isdigit() else text)
        got = self.gain(base, speciality or spec, level)
        self.package_skills.append(picked)
        self._note("package skill", package=package, skill=text)
        return got

    # ---------- training between adventures (`training.py`) ----------

    def _trainable(self) -> None:
        if self.step is not Step.DONE:
            raise RuleError("Training comes once the Traveller is made.")
        if self.pending:
            raise RuleError(f"Resolve this first: {self.pending[0]['source']}.")

    def train(self, skill: str, speciality: str | None = None) -> dict[str, Any]:
        """Start studying a skill. A course already under way is dropped with its progress."""
        self._trainable()
        if any(c in f"{skill}{speciality or ''}" for c in "<>"):
            # The name is saved on the sheet and read into every later prompt.
            raise RuleError("A skill's name has no angle brackets.")
        base, spec = _split(skill)
        key = fold(base)
        if not key:
            raise RuleError("Name the skill to train.")
        if self.rules.skill_names and key not in self.rules.skill_names:
            raise RuleError(f"The rules have no skill {base!r}.")
        given = speciality or spec
        canon = None
        if given and fold(given) != "any":
            if not self._takes_speciality(key):
                raise RuleError(f"{key} has no specialties.")
            canon = self.rules.speciality(key, fold(given))
        planned = training.plan(
            self.skills, self._body(), key, canon, specialised=self._takes_speciality(key)
        )
        dropped = self.training
        if dropped and dropped.get("skill") == planned["skill"]:
            # Naming the skill already under study carries on with it, never starts over.
            return dict(dropped)
        self.training = planned
        parts: dict[str, Any] = {"skill": planned["skill"], "level": planned["level"]}
        if dropped:
            parts["dropped"] = dropped.get("skill")
        self._note("training", **parts)
        return planned

    def stop_training(self) -> None:
        self._trainable()
        dropped = training.current(self.training)
        self.training = None
        self._note("training stopped", skill=dropped["skill"])

    def study(self, weeks: int) -> int:
        """Weeks given wholly to study; returns how many counted toward the period."""
        self._trainable()
        self.training, used = training.add_weeks(self.training, weeks)
        self._note("studied", skill=self.training["skill"], weeks=used)
        return used

    def study_check(self, faces: Sequence[int]) -> bool:
        """The period's Average (8+) EDU check, rolled here."""
        self._trainable()
        state = training.current(self.training)
        if not training.due(state):
            raise RuleError(f"A study period is {training.PERIOD_WEEKS} weeks; it is not over.")
        if self.limits_block(state):
            raise RuleError("The skill limits leave no room for this level now.")
        body = self._body()
        char = training.characteristic_of(state)
        parts = [DM(f"{char} {body.current(char)}", body.dm(char))]
        result = check(faces, parts, training.TARGET)
        self._note("study check", skill=state["skill"], **result.to_dict())
        self.study_result(result.succeeded)
        return result.succeeded

    def limits_block(self, state: Mapping[str, Any]) -> bool:
        """Whether one more won period would finish a level the limits have no room for."""
        last = int(state.get("periods") or 0) + 1 >= int(state.get("needed") or 1)
        return last and int(state["level"]) > 0 and training.room(self.skills, self._body()) < 1

    def study_result(self, succeeded: bool, rolled: Mapping[str, Any] | None = None) -> bool:
        """Count a study period's check and raise the skill when enough are won. A check made
        elsewhere (called at the table) comes with its record, logged here as the sheet's own.
        Returns whether it rose."""
        self._trainable()
        state = training.current(self.training)
        if rolled is not None:
            self._note("study check", skill=state["skill"], **rolled)
        blocked = self.limits_block(state)
        self.training, finished = training.settle(state, succeeded)
        if not finished:
            return False
        if blocked:
            # INT or EDU fell since the study began: as with any gain, the limits win (p16).
            self._note("skill gain lost to the limits", skill=state["skill"])
            return False
        base, spec = _split(state["skill"])
        key = fold(base)
        self.skills.set(
            label(key, fold(spec) if spec else None),
            int(state["level"]),
            has_specialities=self._takes_speciality(key),
        )
        if spec:
            self.skills.base.setdefault(key, 0)
        self._note("trained", skill=state["skill"], level=int(state["level"]))
        return True


_PLAIN_FIELDS: Final = (
    "name",
    "rolled",
    "psi",
    "age",
    "terms",
    "current",
    "term",
    "education",
    "pending",
    "dms",
    "associates",
    "items",
    "credits",
    "debt",
    "pension",
    "ship_shares",
    "cash_rolls",
    "drafted",
    "forced_next",
    "crisis",
    "parole",
    "injuries",
    "connections",
    "package_skills",
    "muster",
    "finishing",
    "last_left",
    "notes",
    "between",
    "training",
    "log",
)


def to_dict(path: Lifepath) -> dict[str, Any]:
    """The lifepath as JSON, to keep on the character between requests."""
    data: dict[str, Any] = {k: copy.deepcopy(getattr(path, k)) for k in _PLAIN_FIELDS}
    data["step"] = path.step.value
    data["chars"] = path.chars.to_dict() if path.chars else None
    data["skills"] = path.skills.to_dict()
    data["careers"] = [vars(c).copy() for c in path.careers]
    return data


def from_dict(data: Mapping[str, Any], rules: Rules) -> Lifepath:
    path = Lifepath(str(data["name"]), rules)
    for k in _PLAIN_FIELDS:
        if k in data:
            setattr(path, k, copy.deepcopy(data[k]))
    path.step = Step(data["step"])
    path.chars = Characteristics.from_dict(data["chars"]) if data.get("chars") else None
    path.skills = Skills.from_dict(data.get("skills") or {})
    path.careers = [CareerRecord(**c) for c in data.get("careers") or ()]
    if "between" not in data:
        # Saved before the engine kept the gap between terms: move leaving and mustering
        # out back to the term they closed, and carry on from where the log stands.
        path.between = regroup_legacy(path.log) or path.step is Step.TERM_END
    return path


def _count(value: Any, *, signed: bool = False) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if signed or value >= 0 else None


def _split(text: str) -> tuple[str, str | None]:
    raw = str(text).strip()
    if "(" in raw and raw.endswith(")"):
        base, spec = raw[:-1].split("(", 1)
        spec = spec.strip()
        return base.strip(), None if fold(spec) == "any" else spec
    return raw, None


def _strip_any(text: str) -> str:
    base, spec = _split(text)
    return fold(label(base, spec) if spec else base)


__all__ = ["BACKGROUND_SKILLS", "MENTAL", "PHYSICAL", "CareerRecord", "Lifepath", "Step"]
