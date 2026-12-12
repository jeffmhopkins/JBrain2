"""The Traveller rules pack: the rulebook's data, private to the owner's box (plan §2, T0).

The pack is the owner's own extraction from a book he bought, so none of it is committed here:
it is uploaded through the debug API, kept in the box's blob store and indexed in
`app.settings`, as the private setting packs are. It is text the owner did not write, so it is
read by `setting.read_yaml` (size-capped, safe, no aliases), every name and id is checked, and
it is marked private so a prompt fences it as data.

What this module checks strictly is what everything reads: the envelope, the glossary, the
skill list and the dice tables. The other sections (careers, equipment, ships and the rest) are
checked only as lists of named entries with unique ids; the wave that plays a section types it
strictly (careers in T2, ships in T5). The schema is `docs/reference/TRAVELLER_RULES_PACK.md`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Protocol

from jbrain.db.session import SessionContext
from jbrain.rpg.setting import SettingError, read_yaml

MAX_PACK_CHARS: Final = 4_000_000
PACKS_KEY: Final = "rpg_rules_packs"
PACKS_MAX: Final = 5
SUMMARY_MAX: Final = 800
NAME_MAX: Final = 120
ROW_TEXT_MAX: Final = 4000
GLOSSARY_KINDS: Final = (
    "term",
    "rule",
    "tech",
    "skill",
    "characteristic",
    "career",
    "item",
    "ship",
    "world",
    "trade",
)
CHARACTERISTICS: Final = ("STR", "DEX", "END", "INT", "EDU", "SOC")
# Checked only as named lists here; `tables` and `skills` have their own shapes below.
SECTIONS: Final = (
    "education",
    "careers",
    "equipment",
    "weapons",
    "armour",
    "vehicles",
    "spacecraft",
    "trade",
    "packages",
    # Benefits named as things ("Weapon"), with a budget where the book gives one.
    "benefit_items",
    # Tables read by lookup, not by a roll (DM bands, difficulty, range bands, trade codes):
    # their rows are labels and typed columns, so they keep the section shape.
    "reference_tables",
    # What each UWP code means, in the owner's own words: an entry per field (starport, size,
    # atmosphere, hydrographics, population, government, law, tech) with `codes: {B: "..."}`.
    "uwp",
)
UWP_CODE_MAX: Final = 160
_PACK_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_ID = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")
# "56", "56-57", or a list of either: "56, 60-61".
_PAGES = re.compile(r"^\d{1,4}(?:-\d{1,4})?(?:, ?\d{1,4}(?:-\d{1,4})?)*$")
# 1D, 2D, 3D+2, D3, D66, 2D-1, and a characteristic added by name: 2D-7+Size.
_DICE = re.compile(r"^(?:[1-9]?D(?:3|66)?)(?:[+-](?:\d{1,3}|[A-Z][A-Za-z]{1,19})){0,3}$")
# A table row's roll: "7", "3-4", "12+", "2-" (2 or less), or a negative number after DMs.
_ROLL = re.compile(r"^(-?\d{1,3})(?:-(-?\d{1,3})|(\+)|(-))?$")
_SPECIALITY = re.compile(r"\s*\(.*\)\s*$")
# What the referee rolls a table for in play: a random encounter, how an NPC reacts, a quick
# patron, mission or NPC (a generator, p86-88), or how far off an encounter starts (p79).
TABLE_USES: Final = ("encounter", "reaction", "generator", "distance")
# A pack marked before `use` existed still names its tables plainly: these names read as one.
_REACTION_NAMES: Final = frozenset({"reaction", "reactions", "npc reaction", "npc reactions"})
# The rulebook's own headings for its p86-88 quick-generation tables.
_GENERATOR_NAMES: Final = frozenset(
    {
        "allies and enemies",
        "character quirks",
        "random opposition",
        "random patrons",
        "random mission",
        "random missions",
        "random targets",
    }
)
_DISTANCE_NAMES: Final = frozenset({"encounter distance"})


class RulesPackError(SettingError):
    """A rules pack that does not parse."""


@dataclass(frozen=True)
class GlossaryEntry:
    id: str
    term: str
    kind: str
    summary: str
    pages: str
    aka: tuple[str, ...] = ()
    see: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "term": self.term,
            "kind": self.kind,
            "summary": self.summary,
            "pages": self.pages,
            "aka": list(self.aka),
            "see": list(self.see),
        }


@dataclass(frozen=True)
class Speciality:
    id: str
    name: str
    summary: str = ""


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    summary: str
    pages: str
    specialities: tuple[Speciality, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "summary": self.summary,
            "pages": self.pages,
            "specialities": [
                {"id": s.id, "name": s.name, "summary": s.summary} for s in self.specialities
            ],
        }


@dataclass(frozen=True)
class TableRow:
    """One row of a dice table. `high` is None for an open end ("12+" or "2-")."""

    roll: str
    low: int | None
    high: int | None
    text: str
    # What the row does beyond its words, as the pack typed it (`effects`, a draft row's
    # `career` and `assignment`): plain JSON, read by character creation (`careers.py`).
    fields: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def matches(self, total: int) -> bool:
        return (self.low is None or total >= self.low) and (self.high is None or total <= self.high)


@dataclass(frozen=True)
class DiceTable:
    id: str
    name: str
    pages: str
    dice: str
    rows: tuple[TableRow, ...]
    # What play rolls it for (`TABLE_USES`), as the pack marks it; "" for creation's own tables.
    use: str = ""

    def row(self, total: int) -> TableRow | None:
        return next((r for r in self.rows if r.matches(total)), None)


@dataclass(frozen=True)
class RulesPack:
    id: str
    name: str
    edition: str
    credit: str
    glossary: tuple[GlossaryEntry, ...]
    skills: tuple[Skill, ...]
    tables: tuple[DiceTable, ...]
    # Each section's entries, keyed by id, as the pack gave them (JSON-shaped).
    sections: Mapping[str, Mapping[str, Mapping[str, Any]]]
    ruleset: str = "traveller"
    private: bool = True
    _names: Mapping[str, GlossaryEntry] = field(default_factory=dict, repr=False, compare=False)

    def uwp_codes(self) -> dict[str, dict[str, str]]:
        """Each UWP field's codes in words, for the world card; a malformed one is left out,
        so the card shows the digit and its field's name instead."""
        out: dict[str, dict[str, str]] = {}
        for field_id, entry in (self.sections.get("uwp") or {}).items():
            codes = entry.get("codes")
            if not isinstance(codes, Mapping):
                continue
            out[field_id] = {
                str(code).upper()[:2]: " ".join(str(text).split())[:UWP_CODE_MAX]
                for code, text in codes.items()
                if isinstance(text, str | int)
            }
        return out

    def term(self, name: str) -> GlossaryEntry | None:
        """A glossary entry by its id, its term or any of its other names, in any case."""
        return self._names.get(_fold(name))

    def find_terms(self, query: str, limit: int = 20) -> list[GlossaryEntry]:
        """Entries whose names start with the query first, then those that hold it anywhere
        (summary included)."""
        q = _fold(query)
        if not q:
            return list(self.glossary[:limit])
        starts: list[GlossaryEntry] = []
        holds: list[GlossaryEntry] = []
        for e in self.glossary:
            names = (e.term.casefold(), *(a.casefold() for a in e.aka))
            if any(n.startswith(q) for n in names):
                starts.append(e)
            elif any(q in n for n in names) or q in e.summary.casefold():
                holds.append(e)
        return (starts + holds)[:limit]

    def skill(self, name: str) -> Skill | None:
        """A skill by id or name in any case, ignoring a specialty: "gun combat (slug)" and
        "Gun Combat" are both Gun Combat."""
        key = _fold(_SPECIALITY.sub("", name))
        return next((s for s in self.skills if key in (s.id, s.name.casefold())), None)

    def table(self, table_id: str) -> DiceTable | None:
        return next((t for t in self.tables if t.id == table_id), None)

    def encounter_tables(self) -> list[DiceTable]:
        """The tables a referee rolls random encounters on: those the pack marks `use:
        encounter`, or, in a pack that marks none, those whose id or name ends "encounters"."""
        marked = [t for t in self.tables if t.use == "encounter"]
        if marked:
            return marked
        return [
            t
            for t in self.tables
            # "Starport Encounters", not "Encounter Distance": a table of encounters.
            if not t.use and (t.id.endswith("encounters") or _fold(t.name).endswith("encounters"))
        ]

    def generator_tables(self) -> list[DiceTable]:
        """The quick patron, mission and NPC tables the referee may roll through `encounter`:
        those marked `use: generator`, or, in a pack that marks none, those the book's
        headings name."""
        return self._marked_or_named("generator", _GENERATOR_NAMES)

    def distance_table(self) -> DiceTable | None:
        """The Encounter Distance table (p79): marked `use: distance`, or so named."""
        return next(iter(self._marked_or_named("distance", _DISTANCE_NAMES)), None)

    def _marked_or_named(self, use: str, names: frozenset[str]) -> list[DiceTable]:
        marked = [t for t in self.tables if t.use == use]
        if marked:
            return marked
        return [
            t
            for t in self.tables
            if not t.use
            and (t.id.replace("_", " ") in names or _fold(_table_name(t.name)) in names)
        ]

    def reaction_table(self) -> DiceTable | None:
        """The table an NPC's reaction is read from, marked `use: reaction` or so named."""
        marked = next((t for t in self.tables if t.use == "reaction"), None)
        if marked is not None:
            return marked
        return next(
            (
                t
                for t in self.tables
                if not t.use
                and (t.id in _REACTION_NAMES or _fold(_table_name(t.name)) in _REACTION_NAMES)
            ),
            None,
        )

    def section(self, name: str) -> Mapping[str, Mapping[str, Any]]:
        return self.sections.get(name, MappingProxyType({}))

    def counts(self) -> dict[str, int]:
        return {
            "glossary": len(self.glossary),
            "skills": len(self.skills),
            "tables": len(self.tables),
            **{name: len(entries) for name, entries in self.sections.items()},
        }


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def _plain(value: Any, where: str, depth: int = 0) -> Any:
    """The pack as JSON would hold it: YAML's dates become text, its integer keys strings (an
    events table keyed 2 to 12), and anything else non-JSON is refused."""
    if depth > 12:
        raise RulesPackError(f"{where}: nested too deeply")
    if isinstance(value, dict):
        return {str(k): _plain(v, where, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v, where, depth + 1) for v in value]
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float) and value != value:  # NaN
        raise RulesPackError(f"{where}: holds a value that is not a number")
    if value is None or isinstance(value, str | int | float | bool):
        return value
    raise RulesPackError(f"{where}: holds a {type(value).__name__}, which a pack can't")


def _text(raw: Mapping[str, Any], key: str, where: str, cap: int = NAME_MAX) -> str:
    value = raw.get(key)
    if isinstance(value, int | float) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not value.strip():
        raise RulesPackError(f"{where}: missing `{key}`")
    text = " ".join(value.split())
    if len(text) > cap:
        raise RulesPackError(f"{where}: `{key}` runs past {cap} characters")
    return text


def _optional(raw: Mapping[str, Any], key: str, where: str, cap: int) -> str:
    return _text(raw, key, where, cap) if raw.get(key) not in (None, "") else ""


def _id(raw: Mapping[str, Any], where: str) -> str:
    value = raw.get("id")
    if not isinstance(value, str) or not _ID.match(value):
        raise RulesPackError(
            f"{where}: `id` is 1 to 64 lower-case letters, digits or underscores (got {value!r})"
        )
    return value


def _pages(raw: Mapping[str, Any], where: str, *, required: bool) -> str:
    value = raw.get("pages")
    if value is None and not required:
        return ""
    text = str(value).strip() if isinstance(value, str | int) else ""
    if not _PAGES.match(text):
        raise RulesPackError(f'{where}: `pages` is like "56" or "56-57" (got {value!r})')
    return text


def _mappings(raw: Mapping[str, Any], key: str, where: str) -> list[dict[str, Any]]:
    value = raw.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise RulesPackError(f"{where}: `{key}` must be a list of mappings")
    return value


def _names(raw: Mapping[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = raw.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise RulesPackError(f"{where}: `{key}` is a list of names")
    return tuple(" ".join(v.split()) for v in value)


def _unique(ids: list[str], where: str) -> None:
    seen: set[str] = set()
    for i in ids:
        if i in seen:
            raise RulesPackError(f"{where}: the id {i!r} is used twice")
        seen.add(i)


def _glossary(raw: Mapping[str, Any]) -> tuple[GlossaryEntry, ...]:
    entries: list[GlossaryEntry] = []
    for item in _mappings(raw, "glossary", "glossary"):
        entry_id = _id(item, "glossary")
        where = f"glossary {entry_id}"
        kind = item.get("kind")
        if kind not in GLOSSARY_KINDS:
            raise RulesPackError(f"{where}: `kind` is one of {', '.join(GLOSSARY_KINDS)}")
        entries.append(
            GlossaryEntry(
                id=entry_id,
                term=_text(item, "term", where),
                kind=kind,
                summary=_text(item, "summary", where, SUMMARY_MAX),
                pages=_pages(item, where, required=True),
                aka=_names(item, "aka", where),
                see=_names(item, "see", where),
            )
        )
    _unique([e.id for e in entries], "glossary")
    ids = {e.id for e in entries}
    for e in entries:
        missing = [s for s in e.see if s not in ids]
        if missing:
            raise RulesPackError(f"glossary {e.id}: `see` names no entry {missing[0]!r}")
    return tuple(entries)


def _name_index(entries: tuple[GlossaryEntry, ...]) -> dict[str, GlossaryEntry]:
    # One name, one entry: the GM's term bound (plan §5) looks a named term up here, so a name
    # two entries share would make which one it meant a guess.
    index: dict[str, GlossaryEntry] = {}
    for e in entries:
        for name in {e.id, _fold(e.term), *(_fold(a) for a in e.aka)}:
            other = index.get(name)
            if other is not None and other is not e:
                raise RulesPackError(f"glossary: {name!r} names both {other.id} and {e.id}")
            index[name] = e
    return index


def _skills(raw: Mapping[str, Any]) -> tuple[Skill, ...]:
    skills: list[Skill] = []
    for item in _mappings(raw, "skills", "skills"):
        skill_id = _id(item, "skills")
        where = f"skill {skill_id}"
        specialities = tuple(
            Speciality(
                _id(s, f"{where} specialty"),
                _text(s, "name", f"{where} specialty"),
                _optional(s, "summary", f"{where} specialty", SUMMARY_MAX),
            )
            for s in _mappings(item, "specialities", where)
        )
        _unique([s.id for s in specialities], f"{where} specialties")
        skills.append(
            Skill(
                id=skill_id,
                name=_text(item, "name", where),
                summary=_text(item, "summary", where, SUMMARY_MAX),
                pages=_pages(item, where, required=True),
                specialities=specialities,
            )
        )
    _unique([s.id for s in skills], "skills")
    _unique([s.name.casefold() for s in skills], "skills (by name)")
    return tuple(skills)


def _row(raw: Mapping[str, Any], where: str) -> TableRow:
    roll = str(raw.get("roll", "")).strip()
    match = _ROLL.match(roll)
    if match is None:
        raise RulesPackError(f'{where}: a row\'s `roll` is like "7", "3-4", "12+" or "2-"')
    first = int(match.group(1))
    if match.group(2) is not None:
        low, high = first, int(match.group(2))
        if high < low:
            raise RulesPackError(f"{where}: the roll {roll!r} runs backwards")
    elif match.group(3):
        low, high = first, None
    elif match.group(4):
        low, high = None, first
    else:
        low = high = first
    extra = {k: v for k, v in raw.items() if k not in ("roll", "text")}
    return TableRow(
        roll, low, high, _text(raw, "text", where, ROW_TEXT_MAX), MappingProxyType(extra)
    )


def _table_name(name: str) -> str:
    return re.sub(r"\s+table$", "", name.strip(), flags=re.IGNORECASE)


def _overlap(a: TableRow, b: TableRow) -> bool:
    a_low = a.low if a.low is not None else -(10**6)
    a_high = a.high if a.high is not None else 10**6
    b_low = b.low if b.low is not None else -(10**6)
    b_high = b.high if b.high is not None else 10**6
    return a_low <= b_high and b_low <= a_high


def _tables(raw: Mapping[str, Any]) -> tuple[DiceTable, ...]:
    tables: list[DiceTable] = []
    for item in _mappings(raw, "tables", "tables"):
        table_id = _id(item, "tables")
        where = f"table {table_id}"
        dice = str(item.get("dice", "")).strip()
        if not _DICE.match(dice):
            raise RulesPackError(f'{where}: `dice` is like "1D", "2D", "D66" or "2D+1"')
        rows = tuple(_row(r, where) for r in _mappings(item, "rows", where))
        if not rows:
            raise RulesPackError(f"{where}: a table needs rows")
        for i, a in enumerate(rows):
            clash = next((b for b in rows[i + 1 :] if _overlap(a, b)), None)
            if clash is not None:
                raise RulesPackError(f"{where}: the rows {a.roll!r} and {clash.roll!r} overlap")
        use = item.get("use", "")
        if use not in ("", *TABLE_USES):
            raise RulesPackError(f"{where}: `use` is one of {', '.join(TABLE_USES)}")
        tables.append(
            DiceTable(
                id=table_id,
                name=_text(item, "name", where),
                pages=_pages(item, where, required=True),
                dice=dice,
                rows=rows,
                use=use,
            )
        )
    _unique([t.id for t in tables], "tables")
    return tuple(tables)


def _section(raw: Mapping[str, Any], name: str) -> Mapping[str, Mapping[str, Any]]:
    entries: dict[str, Mapping[str, Any]] = {}
    for item in _mappings(raw, name, name):
        entry_id = _id(item, name)
        where = f"{name} {entry_id}"
        _text(item, "name", where)
        _optional(item, "summary", where, SUMMARY_MAX)
        _pages(item, where, required=False)
        if entry_id in entries:
            raise RulesPackError(f"{name}: the id {entry_id!r} is used twice")
        entries[entry_id] = MappingProxyType(item)
    return MappingProxyType(entries)


def parse_rules_pack(text: str, where: str = "rules pack") -> RulesPack:
    try:
        raw = read_yaml(text, where, MAX_PACK_CHARS)
    except SettingError as exc:
        raise RulesPackError(str(exc)) from None
    try:
        return _pack(_plain(raw, where))
    except RulesPackError as exc:
        raise RulesPackError(f"{where}: {exc}") from None


def _pack(raw: dict[str, Any]) -> RulesPack:
    if raw.get("kind") != "rules":
        raise RulesPackError("`kind` must be rules (a setting pack goes to /settings)")
    if raw.get("ruleset") != "traveller":
        raise RulesPackError("`ruleset` must be traveller")
    pack_id = raw.get("id")
    if not isinstance(pack_id, str) or not _PACK_ID.match(pack_id):
        raise RulesPackError("`id` is 2 to 40 lower-case letters, digits or underscores")
    unknown = set(raw) - {"kind", "ruleset", "id", "name", "edition", "credit", "skills"}
    unknown -= {"glossary", "tables", *SECTIONS}
    if unknown:
        # A misspelt section would otherwise load as an empty one and fail only in play.
        raise RulesPackError(f"unknown section {sorted(unknown)[0]!r}")
    glossary = _glossary(raw)
    return RulesPack(
        id=pack_id,
        name=_text(raw, "name", "pack"),
        edition=_optional(raw, "edition", "pack", NAME_MAX),
        credit=_optional(raw, "credit", "pack", SUMMARY_MAX),
        glossary=glossary,
        skills=_skills(raw),
        tables=_tables(raw),
        sections=MappingProxyType({name: _section(raw, name) for name in SECTIONS}),
        _names=MappingProxyType(_name_index(glossary)),
    )


class Blobs(Protocol):
    async def put(self, data: bytes) -> str: ...
    async def get(self, sha256: str) -> bytes: ...


class KeyValues(Protocol):
    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any: ...
    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None: ...


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class RulesLibrary:
    """The owner's rules packs, in the box's blob store and indexed in `app.settings` under
    `rpg_rules_packs`, as `campaign.SettingLibrary` keeps his private settings. A parsed pack is
    held per digest, so a re-upload swaps it and a restart parses it again on first use."""

    def __init__(self, blobs: Blobs, kv: KeyValues) -> None:
        self._blobs = blobs
        self._kv = kv
        self._parsed: dict[str, RulesPack] = {}

    async def _index(self, ctx: SessionContext) -> dict[str, str]:
        raw = await self._kv.get(ctx, PACKS_KEY, {})
        if not isinstance(raw, dict):
            return {}
        # Only a digest the blob store wrote reaches `get`: anything else could name a path.
        return {str(k): str(v) for k, v in raw.items() if _SHA256.match(str(v))}

    async def _load(self, sha: str, pack_id: str) -> RulesPack | None:
        if sha in self._parsed:
            return self._parsed[sha]
        try:
            text = (await self._blobs.get(sha)).decode("utf-8")
            # Megabytes of YAML: off the event loop.
            pack = await asyncio.to_thread(parse_rules_pack, text, pack_id)
        except (OSError, UnicodeDecodeError, SettingError):
            return None
        self._parsed[sha] = pack
        return pack

    async def all(self, ctx: SessionContext) -> dict[str, RulesPack]:
        found: dict[str, RulesPack] = {}
        for pack_id, sha in (await self._index(ctx)).items():
            pack = await self._load(sha, pack_id)
            if pack is not None:
                found[pack_id] = pack
        return found

    async def get(self, ctx: SessionContext, pack_id: str) -> RulesPack | None:
        sha = (await self._index(ctx)).get(pack_id)
        return None if sha is None else await self._load(sha, pack_id)

    async def add(self, ctx: SessionContext, text: str) -> RulesPack:
        """Parse, store and index a pack, replacing one of the same id. Raises `RulesPackError`
        for a pack that does not parse and `LibraryFullError` past `PACKS_MAX`."""
        pack = await asyncio.to_thread(parse_rules_pack, text)
        index = await self._index(ctx)
        if pack.id not in index and len(index) >= PACKS_MAX:
            raise LibraryFullError(f"The box holds at most {PACKS_MAX} rules packs.")
        sha = await self._blobs.put(text.encode("utf-8"))
        index = {**index, pack.id: sha}
        await self._kv.upsert(ctx, PACKS_KEY, index)
        self._prune(index)
        self._parsed[sha] = pack
        return pack

    async def remove(self, ctx: SessionContext, pack_id: str) -> bool:
        index = await self._index(ctx)
        if pack_id not in index:
            return False
        # The blob stays: it is content-addressed and may be shared; only the index forgets it.
        index = {k: v for k, v in index.items() if k != pack_id}
        await self._kv.upsert(ctx, PACKS_KEY, index)
        self._prune(index)
        return True

    def _prune(self, index: dict[str, str]) -> None:
        live = set(index.values())
        self._parsed = {k: v for k, v in self._parsed.items() if k in live}


class LibraryFullError(ValueError):
    """The box already holds as many rules packs as it keeps."""


def pack_view(pack: RulesPack) -> dict[str, Any]:
    """A pack as the owner's screens list it: what it is and how much it holds."""
    return {
        "id": pack.id,
        "name": pack.name,
        "edition": pack.edition,
        "credit": pack.credit,
        "ruleset": pack.ruleset,
        "counts": pack.counts(),
    }
