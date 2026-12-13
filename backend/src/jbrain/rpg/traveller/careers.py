"""Careers and pre-career education, typed from the private rules pack, and the grammar of
the pack's skill-table, rank-bonus and benefit entries.

The pack holds what the book prints (tables, targets, titles); the rules that act on it live
in `lifepath.py`. The shape is the one agreed for T2 (`docs/reference/TRAVELLER_RULES_PACK.md`
"Careers"). Anything this module cannot type is kept as text, for the player to apply.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller.characteristics import NAMES
from jbrain.rpg.traveller.skills import fold

if TYPE_CHECKING:
    from jbrain.rpg.traveller.pack import RulesPack

TABLE_SIZE: Final = 6
EVENT_ROLLS: Final = range(2, 13)
MUSTER_ROWS: Final = 7
MAX_RANK: Final = 6
# Careers whose pension rule, medical bills and basic training differ by name in the book.
NO_PENSION: Final = frozenset({"scout", "rogue", "prisoner", "drifter"})
ASSIGNMENT_TRAINING: Final = frozenset({"citizen", "drifter"})
MEDICAL_COVER: Final = {
    # p50: share of medical bills an employer pays on 2D + rank of 4+, 8+, 12+.
    "military": (75, 100, 100),
    "civil": (50, 75, 100),
    "freelance": (0, 50, 75),
}
MEDICAL_GROUP: Final = {
    "army": "military",
    "navy": "military",
    "marine": "military",
    "agent": "civil",
    "noble": "civil",
    "scholar": "civil",
    "entertainer": "civil",
    "merchant": "civil",
    "citizen": "civil",
    "scout": "freelance",
    "rogue": "freelance",
    "drifter": "freelance",
}


# ---------- effects: what an entry does ----------


@dataclass(frozen=True)
class SkillGain:
    """`level` None raises the skill by one (or to 1); a level sets it, if higher (p16)."""

    skill: str
    speciality: str | None = None
    choices: tuple[str, ...] = ()
    level: int | None = None


@dataclass(frozen=True)
class CharChange:
    characteristic: str
    change: int
    at_least: int | None = None


@dataclass(frozen=True)
class ShipShares:
    count: int = 0
    dice: str | None = None


@dataclass(frozen=True)
class Item:
    """A benefit the player picks within the book's limits, kept by name (Weapon, Yacht)."""

    name: str


@dataclass(frozen=True)
class Associate:
    kind: str
    count: int = 1


@dataclass(frozen=True)
class Text:
    """What the grammar cannot type: shown to the player, who applies it by hand."""

    text: str


Effect = SkillGain | CharChange | ShipShares | Item | Associate | Text


@dataclass(frozen=True)
class Entry:
    """One table entry: a choice between options, each a set of effects taken together."""

    text: str
    options: tuple[tuple[Effect, ...], ...]

    @property
    def needs_choice(self) -> bool:
        return len(self.options) > 1


_CHAR_FIRST = re.compile(r"^([+-]\d+)\s+(STR|DEX|END|INT|EDU|SOC|PSI)$", re.I)
_CHAR_LAST = re.compile(r"^(STR|DEX|END|INT|EDU|SOC|PSI)\s*([+-]\d+)$", re.I)
_CHAR_FLOOR = re.compile(
    r"^(STR|DEX|END|INT|EDU|SOC)\s+(\d+)\s+or\s+\1\s*\+(\d+),\s*whichever is higher$", re.I
)
_SKILL = re.compile(r"^([A-Za-z][A-Za-z' -]*?)\s*(?:\(([^()]+)\))?\s*(\d)?$")
_SHARES = re.compile(r"^(\d+|one|two|three|1D|2D)?\s*ship shares?$", re.I)
_WORDS: Final = {"one": 1, "two": 2, "three": 3}
ASSOCIATES: Final = ("contact", "ally", "rival", "enemy")
OPEN_SPECIALITIES: Final = frozenset({"language", "profession"})
_OUTSIDE: Final = r"\s+{}\s+(?![^()]*\))"


def _effect(text: str) -> Effect:
    raw = text.strip()
    if m := _CHAR_FIRST.match(raw):
        return CharChange(m[2].upper(), int(m[1]))
    if m := _CHAR_LAST.match(raw):
        return CharChange(m[1].upper(), int(m[2]))
    if m := _SHARES.match(raw):
        n = (m[1] or "1").lower()
        if n in ("1d", "2d"):
            return ShipShares(dice=n.upper())
        return ShipShares(count=_WORDS.get(n) or int(n))
    if raw.lower() in ASSOCIATES:
        return Associate(raw.lower())
    if m := _SKILL.match(raw):
        name, spec, level = m[1].strip(), m[2], m[3]
        if spec is not None:
            specs = [x.strip().lower() for x in re.split(r"\s+or\s+", spec)]
            lvl = int(level) if level else None
            if len(specs) > 1:
                return SkillGain(fold(name), None, tuple(specs), lvl)
            return SkillGain(fold(name), specs[0], (), lvl)
        return SkillGain(fold(name), None, (), int(level) if level else None)
    return Text(raw)


def parse_entry(text: str, *, items: frozenset[str] = frozenset()) -> Entry:
    """`"Pilot 1 or Gunner 1"`, `"+1 DEX"`, `"SOC +1 and EDU +1"`, `"Gain A, B or C"`.
    `items` names benefits that are things to pick (Weapon, Yacht), not skills."""
    raw = " ".join(str(text).split())
    if not raw:
        raise RuleError("An empty table entry.")
    if m := _CHAR_FLOOR.match(raw):
        floor = CharChange(m[1].upper(), int(m[3]), at_least=int(m[2]))
        return Entry(raw, ((floor,),))
    body = raw[5:] if raw.lower().startswith("gain ") else raw
    # Split only outside parentheses: "Pilot (small craft or spacecraft)" is one skill.
    if re.search(_OUTSIDE.format("or"), body):
        parts = re.split(r",\s*|" + _OUTSIDE.format("or"), body)
        return Entry(raw, tuple((_typed(p, items),) for p in parts if p))
    parts = re.split(r",\s*|" + _OUTSIDE.format("and"), body)
    return Entry(raw, (tuple(_typed(p, items) for p in parts if p),))


def _typed(text: str, items: frozenset[str]) -> Effect:
    if fold(text) in items:
        return Item(text.strip())
    found = _effect(text)
    if isinstance(found, SkillGain) and found.skill in items:
        return Item(text.strip())
    return found


# ---------- careers ----------


@dataclass(frozen=True)
class Target:
    """A roll of 2D + a characteristic DM; with two characteristics the player uses either."""

    characteristics: tuple[str, ...]
    target: int

    @property
    def characteristic(self) -> str:
        return self.characteristics[0]


@dataclass(frozen=True)
class TextDM:
    """A conditional DM the book states in words; the player says whether it applies."""

    value: int
    text: str


@dataclass(frozen=True)
class Assignment:
    id: str
    name: str
    survival: Target
    advancement: Target


@dataclass(frozen=True)
class Rank:
    rank: int
    title: str | None
    bonus: str | None


@dataclass(frozen=True)
class Event:
    text: str
    effects: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class Career:
    id: str
    name: str
    pages: str
    qualification: Target | None
    previous_career_dm: int
    qualification_dms: tuple[TextDM, ...]
    commission: Target | None
    assignments: tuple[Assignment, ...]
    tables: Mapping[str, tuple[str, ...]]
    advanced_min_edu: int | None
    ranks: Mapping[str, tuple[Rank, ...]]
    mishaps: tuple[Event, ...]
    events: Mapping[int, Event]
    cash: tuple[int, ...]
    benefits: tuple[str, ...]
    notes: str = ""
    optional: str | None = None
    automatic_at: tuple[str, int] | None = None
    forced_only: bool = False

    @property
    def military(self) -> bool:
        return self.commission is not None

    def assignment(self, assignment_id: str) -> Assignment:
        for a in self.assignments:
            if a.id == assignment_id:
                return a
        raise RuleError(f"{self.name} has no assignment {assignment_id!r}.")

    def rank_table(self, assignment_id: str, *, officer: bool) -> tuple[Rank, ...]:
        key = "officer" if officer else ("enlisted" if "enlisted" in self.ranks else assignment_id)
        if key not in self.ranks:
            raise RuleError(f"{self.name} has no rank table for {key}.")
        return self.ranks[key]

    def skill_tables(self, assignment_id: str, *, edu: int, officer: bool) -> list[str]:
        """The tables this Traveller may roll on this term (p16)."""
        names = ["personal_development", "service_skills", assignment_id]
        if self.advanced_min_edu is not None and edu >= self.advanced_min_edu:
            names.append("advanced_education")
        if officer and "officer" in self.tables:
            names.append("officer")
        return names


_DM = re.compile(r"DM\s*([+\-−–])\s*(\d+)", re.I)
_AUTO = re.compile(r"automatic qualification if your (\w{3}) is (\d+) or higher", re.I)


def text_dm(text: str) -> TextDM:
    m = _DM.search(text)
    if not m:
        raise RuleError(f"No DM in {text!r}.")
    return TextDM(-int(m[2]) if m[1] != "+" else int(m[2]), text)


def _target(raw: Any, where: str) -> Target:
    if not isinstance(raw, Mapping):
        raise RuleError(f"{where} needs a characteristic and a target.")
    chars = tuple(c.strip() for c in str(raw.get("characteristic", "")).upper().split(" OR "))
    target = raw.get("target")
    if not chars or any(c not in (*NAMES, "PSI") for c in chars):
        raise RuleError(f"{where} needs a characteristic.")
    if isinstance(target, bool) or not isinstance(target, int):
        raise RuleError(f"{where} needs a whole-number target.")
    return Target(chars, target)


def _six(raw: Any, where: str) -> tuple[str, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, str) or len(raw) != TABLE_SIZE:
        raise RuleError(f"{where} needs {TABLE_SIZE} entries.")
    return tuple(str(x) for x in raw)


def _event(raw: Any, where: str) -> Event:
    if not isinstance(raw, Mapping) or not str(raw.get("text", "")).strip():
        raise RuleError(f"{where} needs text.")
    effects = raw.get("effects") or ()
    if not isinstance(effects, Sequence) or not all(isinstance(e, Mapping) for e in effects):
        raise RuleError(f"{where}'s effects must be a list of mappings.")
    return Event(str(raw["text"]), tuple(dict(e) for e in effects))


def parse_career(raw: Mapping[str, Any]) -> Career:
    cid = str(raw.get("id", ""))
    where = f"career {cid or '?'}"
    q = raw.get("qualification") or {}
    # No characteristic means no roll: always open (Drifter) or entered only by sentence.
    qualification = _target(q, f"{where} qualification") if q.get("characteristic") else None
    per_previous = q.get("dm_per_previous_career", 0)
    dms: list[TextDM] = []
    automatic_at: tuple[str, int] | None = None
    for t in q.get("dms") or ():
        text = str(t)
        # The pack repeats the per-career DM in words; the code applies it, so it is not offered.
        if "previous career" in text.lower():
            continue
        if m := _AUTO.search(text):
            automatic_at = (m[1].upper(), int(m[2]))
        elif _DM.search(text):
            dms.append(text_dm(text))
    commission = raw.get("commission")
    assignments = tuple(
        Assignment(
            str(a["id"]),
            str(a["name"]),
            _target(a.get("survival"), f"{where} {a['id']} survival"),
            _target(a.get("advancement"), f"{where} {a['id']} advancement"),
        )
        for a in raw.get("assignments") or ()
    )
    if len(assignments) < 1:
        raise RuleError(f"{where} needs assignments.")
    tables: dict[str, tuple[str, ...]] = {}
    advanced_min: int | None = None
    for name, table in (raw.get("skill_tables") or {}).items():
        if table is None:
            continue
        if name == "advanced_education":
            advanced_min = int(table["min_edu"])
            tables[name] = _six(table["entries"], f"{where} {name}")
        else:
            tables[name] = _six(table, f"{where} {name}")
    for need in ("personal_development", "service_skills", *(a.id for a in assignments)):
        if need not in tables:
            raise RuleError(f"{where} is missing its {need} table.")
    ranks: dict[str, tuple[Rank, ...]] = {}
    for key, rows in (raw.get("ranks") or {}).items():
        ranks[key] = tuple(Rank(int(r["rank"]), r.get("title"), r.get("bonus")) for r in rows or ())
    mishaps = tuple(_event(m, f"{where} mishap") for m in raw.get("mishaps") or ())
    if len(mishaps) != TABLE_SIZE:
        raise RuleError(f"{where} needs six mishaps.")
    events = {int(k): _event(v, f"{where} event {k}") for k, v in (raw.get("events") or {}).items()}
    if set(events) != set(EVENT_ROLLS):
        raise RuleError(f"{where} needs events 2 to 12.")
    muster = raw.get("mustering_out") or {}
    cash = tuple(int(x) for x in muster.get("cash") or ())
    benefits = tuple(str(x) for x in muster.get("benefits") or ())
    if len(cash) != MUSTER_ROWS or len(benefits) != MUSTER_ROWS:
        raise RuleError(f"{where} needs seven cash and seven benefit rows.")
    return Career(
        id=cid,
        name=str(raw.get("name", cid)),
        pages=str(raw.get("pages", "")),
        qualification=qualification,
        previous_career_dm=int(per_previous or 0),
        qualification_dms=tuple(dms),
        automatic_at=automatic_at,
        forced_only=qualification is None and not q.get("automatic"),
        commission=_target(commission, f"{where} commission") if commission else None,
        assignments=assignments,
        tables=tables,
        advanced_min_edu=advanced_min,
        ranks=ranks,
        mishaps=mishaps,
        events=events,
        cash=cash,
        benefits=benefits,
        notes=str(raw.get("notes", "")),
        optional=raw.get("optional"),
    )


@dataclass(frozen=True)
class Education:
    id: str
    name: str
    entry: Target
    entry_dms: tuple[TextDM, ...]
    skills: tuple[str, ...]
    graduation: Target
    honours: int
    academy_of: str | None = None


def parse_education(raw: Mapping[str, Any]) -> Education:
    eid = str(raw.get("id", ""))
    where = f"education {eid}"
    entry = raw.get("entry") or {}
    grad = raw.get("graduation") or {}
    academy = eid.removeprefix("military_academy_") if eid.startswith("military_academy_") else None
    # The academy's own tied career is named in the plural ("marines") by the pack's id.
    if academy == "marines":
        academy = "marine"
    return Education(
        id=eid,
        name=str(raw.get("name", eid)),
        entry=_target(entry, f"{where} entry"),
        entry_dms=tuple(text_dm(t) for t in entry.get("dms") or ()),
        skills=tuple(str(s) for s in raw.get("skills") or ()),
        graduation=_target(grad, f"{where} graduation"),
        honours=int(grad.get("honours_target", 11)),
        academy_of=academy,
    )


# ---------- dice tables and the rules a lifepath reads ----------


@dataclass(frozen=True)
class Row:
    low: int
    high: int
    text: str
    effects: tuple[Mapping[str, Any], ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RollTable:
    id: str
    dice: str
    rows: tuple[Row, ...]

    def row(self, total: int) -> Row:
        found = self.row_or_none(total)
        if found is None:
            raise RuleError(f"The {self.id} table has no row for {total}.")
        return found

    def row_or_none(self, total: int) -> Row | None:
        return next((r for r in self.rows if r.low <= total <= r.high), None)


_ROLL = re.compile(r"^\s*(-?\d+)\s*(?:-\s*(-?\d+)|(\+)|(-))?\s*$")
_ROW_KEYS: Final = frozenset({"roll", "text", "effects"})


def _span(text: str) -> tuple[int, int]:
    m = _ROLL.match(str(text))
    if not m:
        raise RuleError(f"{text!r} is not a roll like 7, 3-4, 12+ or 2-.")
    low = int(m[1])
    if m[2]:
        return low, int(m[2])
    if m[3]:
        return low, 99
    if m[4]:
        return -99, low
    return low, low


def parse_table(raw: Mapping[str, Any]) -> RollTable:
    rows = []
    for r in raw.get("rows") or ():
        low, high = _span(r.get("roll", ""))
        text = str(r.get("text") or r.get("event") or "")
        extra = {k: v for k, v in r.items() if k not in _ROW_KEYS}
        rows.append(Row(low, high, text, tuple(dict(e) for e in r.get("effects") or ()), extra))
    return RollTable(str(raw.get("id", "")), str(raw.get("dice", "2D")), tuple(rows))


@dataclass(frozen=True)
class Gear:
    """One thing a budget benefit can buy, from the pack's weapons, armor or equipment."""

    id: str
    name: str
    section: str
    category: str | None
    cost: int
    tl: int
    summary: str = ""
    # What a picker shows beside the name: a weapon's damage, armor's protection.
    stats: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "section": self.section,
            "category": self.category,
            "cost": self.cost,
            "tl": self.tl,
            "summary": self.summary,
            "stats": dict(self.stats),
        }


@dataclass(frozen=True)
class ItemPick:
    """A benefit the book gives as a budget: anything from these sections (and categories)
    costing at most `budget` at `tl` or lower. A repeat may instead raise one of
    `repeat_skills` (the book: "another item or a related skill level")."""

    name: str
    budget: int
    tl: int
    sources: tuple[tuple[str, str | None], ...]
    repeat_skills: tuple[str, ...] = ()

    def allows(self, gear: Gear) -> bool:
        return (
            gear.cost <= self.budget
            and gear.tl <= self.tl
            and any(
                gear.section == sec and (cat is None or gear.category == cat)
                for sec, cat in self.sources
            )
        )


_GEAR_SECTIONS: Final = ("weapons", "armour", "equipment")
_GEAR_STATS: Final = (
    "damage",
    "range",
    "protection",
    "protection_vs_lasers",
    "protection_note",
    "stacks_with_other_armour",
    "skill_required",
    "skill",
    "traits",
    "kg",
)


def _whole(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RuleError(f"{where} must be a whole number.")
    return value


def parse_item_pick(raw: Mapping[str, Any]) -> ItemPick | None:
    """A `benefit_items` entry with a budget; one with only a name is a plain item."""
    name = str(raw.get("name", "")).strip()
    if raw.get("budget") is None:
        return None
    where = f"benefit item {name!r}"
    sources: list[tuple[str, str | None]] = []
    raw_from, raw_skills = raw.get("from") or [], raw.get("repeat_skills") or []
    if not isinstance(raw_from, list) or not isinstance(raw_skills, list):
        raise RuleError(f"{where}: `from` and `repeat_skills` are lists.")
    for src in raw_from:
        sec, _, cat = str(src).partition(":")
        if sec not in _GEAR_SECTIONS:
            raise RuleError(f"{where}: `from` names one of {', '.join(_GEAR_SECTIONS)}.")
        sources.append((sec, cat or None))
    if not sources:
        raise RuleError(f"{where} needs `from`.")
    return ItemPick(
        name=name,
        budget=_whole(raw["budget"], f"{where} budget"),
        tl=_whole(raw.get("tl", 99), f"{where} tl"),
        sources=tuple(sources),
        repeat_skills=tuple(str(x) for x in raw_skills),
    )


def parse_gear(section: str, raw: Mapping[str, Any]) -> Gear | None:
    """A priced, TL-rated entry of a gear section; one without a price can't be bought."""
    cost, tl = raw.get("cost"), raw.get("tl")
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in (cost, tl)):
        return None
    assert isinstance(cost, int) and isinstance(tl, int)
    stats = {k: raw[k] for k in _GEAR_STATS if raw.get(k) not in (None, [], "")}
    return Gear(
        id=f"{section}:{raw['id']}",
        name=str(raw.get("name", raw["id"])),
        section=section,
        category=str(raw["category"]) if raw.get("category") else None,
        cost=cost,
        tl=tl,
        summary=str(raw.get("summary") or ""),
        stats=stats,
    )


@dataclass(frozen=True)
class Rules:
    """What a lifepath reads from the rules pack (and a campaign pack's skill packages)."""

    careers: Mapping[str, Career]
    education: Mapping[str, Education]
    tables: Mapping[str, RollTable]
    packages: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    items: frozenset[str] = frozenset()
    specialities: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # A benefit that is a budget ("Weapon: up to Cr1000, TL12"), by folded name, and the
    # pack's gear it is chosen from.
    item_picks: Mapping[str, ItemPick] = field(default_factory=dict)
    catalogue: Mapping[str, Gear] = field(default_factory=dict)
    # Every skill the pack lists, by folded name: what training may choose from. Empty for a
    # pack (or fixture) that lists none, which then trains any skill named.
    skill_names: frozenset[str] = frozenset()

    def gear_for(self, benefit: str) -> list[Gear]:
        """What a budget benefit may be: the pack's gear within its sections, cost and TL."""
        pick = self.item_picks.get(fold(benefit))
        if pick is None:
            return []
        return sorted(
            (g for g in self.catalogue.values() if pick.allows(g)),
            key=lambda g: (g.section, g.category or "", g.cost, g.name),
        )

    def speciality(self, skill: str, speciality: str) -> str:
        """The pack's own spelling of a specialty, or a refusal naming the real ones. The
        book's lists of languages and professions are examples, so any is allowed."""
        spec = fold(speciality)
        known = self.specialities.get(skill)
        if not known or skill in OPEN_SPECIALITIES:
            return spec
        for candidate in (spec, spec.removesuffix("s"), spec + "s"):
            if candidate in known:
                return candidate
        raise RuleError(f"{skill} specialties are {', '.join(sorted(known))}.")

    def career(self, career_id: str) -> Career:
        if career_id not in self.careers:
            raise RuleError(f"There is no career {career_id!r}.")
        return self.careers[career_id]

    def table(self, table_id: str) -> RollTable:
        if table_id not in self.tables:
            raise RuleError(f"The rules pack has no {table_id!r} table.")
        return self.tables[table_id]


def rules_from_pack(raw: Mapping[str, Any]) -> Rules:
    """Type the parts of a rules pack's YAML that character creation reads."""
    careers = {c.id: c for c in (parse_career(c) for c in raw.get("careers") or ())}
    education = {e.id: e for e in (parse_education(e) for e in raw.get("education") or ())}
    tables = {t.id: t for t in (parse_table(t) for t in raw.get("tables") or ())}
    packages = {
        str(p["id"]): tuple(str(s) for s in p.get("skills") or ())
        for p in raw.get("packages") or ()
    }
    items = frozenset(
        fold(str(i.get("name", ""))) for i in raw.get("benefit_items") or () if i.get("name")
    )
    specialities = {
        fold(str(sk["name"])): frozenset(fold(str(x["name"])) for x in sk["specialities"])
        for sk in raw.get("skills") or ()
        if sk.get("specialities")
    }
    picks = {
        fold(p.name): p for p in (parse_item_pick(i) for i in raw.get("benefit_items") or ()) if p
    }
    catalogue = {
        g.id: g
        for sec in _GEAR_SECTIONS
        for g in (parse_gear(sec, x) for x in raw.get(sec) or ())
        if g
    }
    rules = Rules(
        careers,
        education,
        tables,
        packages,
        # A pack's list adds to the book's: one naming only its budgets keeps a Yacht an item.
        items | BENEFIT_ITEMS,
        specialities,
        picks,
        catalogue,
        frozenset(fold(str(sk["name"])) for sk in raw.get("skills") or () if sk.get("name")),
    )
    _check_references(rules)
    return rules


# Tables an event may send the Traveller to that are not named tables in the pack.
_BUILT_IN_ROLLS: Final = frozenset({"mishap"})
# How many times a "roll twice (or more) and take the lower" may roll.
LOWEST_OF_MAX: Final = 3


def roll_options(e: Mapping[str, Any], table: RollTable | None, where: str) -> dict[str, int]:
    """A table roll's alternatives, as the book words them: `or_result` takes that row
    without rolling ("the same as a result of 2"), `lowest_of` (`highest_of`) rolls that many
    times and keeps the lowest (highest). Checked at load so a bad pack fails there, not
    mid-lifepath."""
    out: dict[str, int] = {}
    if "or_result" in e:
        result = e["or_result"]
        if isinstance(result, bool) or not isinstance(result, int) or table is None:
            raise RuleError(f"{where}: or_result is a row of the table it rolls on.")
        table.row(result)
        out["result"] = result
    # "Roll twice ... take the higher result" (p27) is the same roll keeping the other end.
    for key in ("lowest_of", "highest_of"):
        if key not in e:
            continue
        times = e[key]
        if isinstance(times, bool) or not isinstance(times, int):
            raise RuleError(f"{where}: {key} is a whole number.")
        if not 2 <= times <= LOWEST_OF_MAX or table is None:
            raise RuleError(f"{where}: {key} rolls a table 2 to {LOWEST_OF_MAX} times.")
        out[key] = times
    return out


def _check_references(rules: Rules) -> None:
    """Refuse a pack whose events name careers or tables it does not have, so a typo fails
    at load and not halfway through someone's lifepath."""

    def effects(where: str, found: Sequence[Mapping[str, Any]]) -> None:
        for e in found:
            if "next_career" in e and str(e["next_career"]) not in rules.careers:
                raise RuleError(f"{where} names no career {e['next_career']!r}.")
            roll = str(e.get("roll", ""))
            if roll and roll not in rules.tables and roll not in _BUILT_IN_ROLLS:
                raise RuleError(f"{where} rolls on no table {roll!r}.")
            if roll:
                roll_options(e, rules.tables.get(roll), where)

    for career in rules.careers.values():
        for i, m in enumerate(career.mishaps, 1):
            effects(f"{career.id} mishap {i}", m.effects)
        for n, ev in career.events.items():
            effects(f"{career.id} event {n}", ev.effects)
    for table in rules.tables.values():
        for row in table.rows:
            effects(f"{table.id} {row.low}", row.effects)
            if "career" in row.extra and str(row.extra["career"]) not in rules.careers:
                raise RuleError(f"{table.id} names no career {row.extra['career']!r}.")
    for edu in rules.education.values():
        if edu.academy_of and edu.academy_of not in rules.careers:
            raise RuleError(f"{edu.id} is an academy for no career {edu.academy_of!r}.")


# The benefits that are things to choose within limits (p44-46); everything else on a
# benefits table is a skill, a characteristic, ship shares or an associate.
BENEFIT_ITEMS: Final = frozenset(
    {
        "weapon",
        "armour",
        "blade",
        "gun",
        "combat implant",
        "free trader",
        "lab ship",
        "scout ship",
        "ship's boat",
        "tas membership",
        "yacht",
        "scientific equipment",
        "personal vehicle",
    }
)


def rules_from_rules_pack(pack: RulesPack) -> Rules:
    """The creation rules from a loaded rules pack (`pack.py`), which keeps each table row's
    typed fields beside its words."""
    return rules_from_pack(
        {
            "careers": list(pack.section("careers").values()),
            "education": list(pack.section("education").values()),
            "packages": list(pack.section("packages").values()),
            "tables": [
                {
                    "id": t.id,
                    "dice": t.dice,
                    "rows": [{"roll": r.roll, "text": r.text, **r.fields} for r in t.rows],
                }
                for t in pack.tables
            ],
            "skills": [
                {"name": s.name, "specialities": [{"name": x.name} for x in s.specialities]}
                for s in pack.skills
            ],
            "benefit_items": list(pack.section("benefit_items").values()),
            **{sec: list(pack.section(sec).values()) for sec in _GEAR_SECTIONS},
        }
    )
