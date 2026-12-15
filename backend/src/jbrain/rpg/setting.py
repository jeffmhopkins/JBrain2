"""Setting packs: the world a campaign is played in, as YAML.

A pack names the premise, the crew's ship, the playbooks a character can take (each with the
special abilities it offers), the factions and places, the starter hooks for the early stage's
single-session games, and the GM's hidden notes. The built-in packs ship beside this module,
as the drills' scenarios do. A pack the owner loads from his own files (plan §7) is
text he did not write, so every pack goes through `parse_setting`, which is size-capped and
uses `yaml.safe_load`, and is marked `private` so the GM's prompt fences it as data.

Beyond the starter hooks, a pack may carry `plots`: outlines for the later stages' games
(plan §6), each a `mid` game of a few sessions, an `end` arc of three to five, or a `one_off`
for a quick evening. A plot may name a campaign `thread`, the long clock it opens or moves.

A published campaign the owner adapts for his own table (plan §7) needs more than a pitch per
game: the secrets of one chapter must reach the GM only in that chapter's games, or every turn
of the first session carries the finale's twist. So a hook or plot may carry its own hidden
`gm_notes`, and the pack a `cast` of recurring people that a hook or plot names by id, seeded
into the campaign's NPC roster when its game is built.

A pack names its `ruleset` (`docs/plans/TRAVELLER_PLAN.md` T0): `fitd`, the dice-pool game this
module was written for and the default, or `traveller`, which runs on a private rules pack
(`rules_pack`, `rpg/traveller/pack.py`) and so has no playbooks and no FitD ship systems.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import yaml

from jbrain.rpg.engine import SHIP_SYSTEMS, RuleError, new_clock
from jbrain.rpg.traveller import ship as traveller_ship

_DIR = Path(__file__).parent / "settings"
MAX_PACK_CHARS: Final = 200_000
# A plot's notes ride in every GM turn of its game, and its cast is written to the roster, so
# both are bounded below the pack's own cap (npc_add's limits for a name and a field).
PLOT_NOTES_MAX: Final = 12_000
CAST_MAX: Final = 200
CAST_NAME_MAX: Final = 120
NAMES_MAX: Final = 40
SECTION_NAME_MAX: Final = 300
# A pack's look rides in every picture prompt beside the scene's own words, so it stays a line.
ART_LOOK_MAX: Final = 300
# A mood picture or place is painted from its own words, a paragraph like a scene's.
ART_WORDS_MAX: Final = 600
ART_MOOD_MAX: Final = 2
ART_PLACES_MAX: Final = 40


RULESETS: Final = ("fitd", "traveller")
_PACK_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
DEFAULT_RULESET: Final = "fitd"


class SettingError(ValueError):
    """A pack that does not parse into a playable setting."""


class _NoAliasLoader(yaml.SafeLoader):
    """`safe_load` with no anchors or aliases. An alias is cheap to parse but expands when the
    value is used, so a small pack could otherwise unfold into gigabytes (a billion-laughs pack
    from a file the owner did not write)."""

    def compose_node(self, parent: Any, index: Any) -> Any:  # type: ignore[override]
        if self.check_event(yaml.AliasEvent):
            raise SettingError(_ALIASES)
        return super().compose_node(parent, index)


_ALIASES: Final = "a pack may not use YAML anchors or aliases"
MAX_DEPTH: Final = 64
_CLoader: Any = getattr(yaml, "CSafeLoader", None)


def _load(text: str) -> Any:
    """libyaml where the box has it: a rules pack runs to megabytes, which the pure-Python loader
    takes many seconds over. Its events are scanned for an alias first, since the C composer
    can't be hooked as `_NoAliasLoader` hooks the Python one."""
    if _CLoader is None:
        return yaml.load(text, Loader=_NoAliasLoader)  # noqa: S506 — a SafeLoader subclass
    depth = 0
    for event in yaml.parse(text, Loader=_CLoader):
        if isinstance(event, yaml.AliasEvent):
            raise SettingError(_ALIASES)
        if isinstance(event, yaml.MappingStartEvent | yaml.SequenceStartEvent):
            depth += 1
            # libyaml's composer recurses in C, unchecked: tens of thousands of levels
            # overflow the stack and kill the process, where Python would raise.
            if depth > MAX_DEPTH:
                raise SettingError("nested too deeply")
        elif isinstance(event, yaml.MappingEndEvent | yaml.SequenceEndEvent):
            depth -= 1
    return yaml.load(text, Loader=_CLoader)  # noqa: S506 — libyaml's SafeLoader


def _free_text(raw: dict[str, Any], key: str, where: str) -> str:
    value = raw.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SettingError(f"{where}: `{key}` must be text")
    return value.strip()


@dataclass(frozen=True)
class Playbook:
    name: str
    blurb: str
    abilities: tuple[str, ...]


@dataclass(frozen=True)
class Named:
    name: str
    about: str


@dataclass(frozen=True)
class CastMember:
    """A recurring person in a pack. `known` is what the crew knows on meeting them; an empty
    one keeps them off the table's roster until the GM records what the crew has learned."""

    id: str
    name: str
    faction: str
    known: str
    wants: str
    notes: str


@dataclass(frozen=True)
class Hook:
    id: str
    title: str
    pitch: str
    clocks: tuple[tuple[str, int], ...]
    gm_notes: str = ""
    cast: tuple[str, ...] = ()
    sections: tuple[str, ...] = ()


PLOT_KINDS: Final = ("mid", "end", "one_off")
# How many sessions a plot of each kind is paced for (owner, 2026-12-08): a mid game is a real
# story but not a long arc, an end arc runs three to five, and a one-off fits one evening.
PLOT_SESSIONS: Final[dict[str, tuple[int, int]]] = {"mid": (2, 3), "end": (3, 5), "one_off": (1, 1)}
THREAD_SEGMENTS: Final = 12


@dataclass(frozen=True)
class Thread:
    name: str
    pitch: str


@dataclass(frozen=True)
class Plot:
    id: str
    kind: str
    title: str
    pitch: str
    sessions: int
    clocks: tuple[tuple[str, int], ...]
    thread: Thread | None
    gm_notes: str = ""
    cast: tuple[str, ...] = ()
    sections: tuple[str, ...] = ()


@dataclass(frozen=True)
class ArtPiece:
    """A picture a pack's art block asks the box to paint once (RPG_PACK_ART_PLAN.md): a mood
    picture of the adventure's feel, or one of its places, GM-only, from the book's words."""

    id: str
    words: str
    name: str = ""
    # A place's chapter (a starter hook or plot id): the GM is offered only the current one's.
    chapter: str = ""


@dataclass(frozen=True)
class Art:
    look: str = ""
    mood: tuple[ArtPiece, ...] = ()
    places: tuple[ArtPiece, ...] = ()


@dataclass(frozen=True)
class Setting:
    id: str
    name: str
    premise: str
    ship_name: str
    ship_systems: dict[str, int]
    playbooks: tuple[Playbook, ...]
    factions: tuple[Named, ...]
    places: tuple[Named, ...]
    starter_hooks: tuple[Hook, ...]
    gm_notes: str
    plots: tuple[Plot, ...] = ()
    credit: str = ""
    private: bool = False
    cast: tuple[CastMember, ...] = ()
    ruleset: str = DEFAULT_RULESET
    rules_pack: str = ""
    # A Traveller campaign's GM-only book corpora (TRAVELLER_PLAN.md §5): the referee reads
    # and searches these and no other, so one adventure's game never reads another's pages.
    books: tuple[str, ...] = ()
    # A Traveller ship's name, class and the stats the setting gives (traveller/ship.py).
    ship_spec: dict[str, Any] = field(default_factory=dict)
    # The adventure's own art (RPG_PACK_ART_PLAN.md): a style line added to the house style
    # of every picture painted in a game on this pack, mood pictures and GM-only places.
    art: Art = field(default_factory=Art)

    @property
    def look(self) -> str:
        return self.art.look

    @property
    def playbook_names(self) -> tuple[str, ...]:
        return tuple(p.name for p in self.playbooks)

    def playbook(self, name: str) -> Playbook:
        for p in self.playbooks:
            if p.name == name:
                return p
        raise SettingError(f"{self.name} has no playbook {name!r}.")

    def source(self, plot_id: str | None) -> Hook | Plot | None:
        """The starter hook or plot by that id."""
        return next((h for h in self.starter_hooks if h.id == plot_id), None) or next(
            (p for p in self.plots if p.id == plot_id), None
        )

    def cast_of(self, source: Hook | Plot) -> tuple[CastMember, ...]:
        by_id = {c.id: c for c in self.cast}
        return tuple(by_id[i] for i in source.cast)


def _text(raw: dict[str, Any], key: str, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SettingError(f"{where}: missing `{key}`")
    return " ".join(value.split())


def _list(raw: dict[str, Any], key: str, where: str) -> list[dict[str, Any]]:
    value = raw.get(key)
    if not isinstance(value, list) or not value or not all(isinstance(v, dict) for v in value):
        raise SettingError(f"{where}: `{key}` must be a non-empty list of mappings")
    return value


def _abilities(raw: dict[str, Any], where: str) -> tuple[str, ...]:
    value = raw.get("abilities") or []
    if not isinstance(value, list) or not all(isinstance(a, str) for a in value):
        raise SettingError(f"{where}: a playbook's `abilities` are a list of names")
    return tuple(a.strip() for a in value if a.strip())


def _named(
    raw: dict[str, Any],
    key: str,
    where: str,
    lists: Callable[[dict[str, Any], str, str], list[dict[str, Any]]] = _list,
) -> tuple[Named, ...]:
    return tuple(
        Named(_text(n, "name", f"{where} {key}"), _text(n, "about", f"{where} {key}"))
        for n in lists(raw, key, where)
    )


def _clocks(raw: dict[str, Any], where: str) -> tuple[tuple[str, int], ...]:
    clocks: list[tuple[str, int]] = []
    for c in raw.get("clocks") or []:
        if not isinstance(c, dict):
            raise SettingError(f"{where}: a clock must be a mapping")
        try:
            clock = new_clock(str(c.get("name") or ""), int(c.get("segments") or 0))
        except (RuleError, ValueError, TypeError) as exc:
            raise SettingError(f"{where}: {exc}") from None
        if clock.segments > 8:
            # 12 is for a campaign's plot threads and arcs, never a single game's clock.
            raise SettingError(f"{where}: a game's clock has 4, 6 or 8 segments")
        clocks.append((clock.name, clock.segments))
    return tuple(clocks)


def _cast_ids(raw: dict[str, Any], where: str) -> tuple[str, ...]:
    value = raw.get("cast") or []
    if not isinstance(value, list) or not all(isinstance(c, str) and c.strip() for c in value):
        raise SettingError(f"{where}: `cast` is a list of cast ids")
    return tuple(c.strip() for c in value)


def _cast(raw: dict[str, Any], where: str) -> tuple[CastMember, ...]:
    value = raw.get("cast") or []
    if not isinstance(value, list) or not all(isinstance(c, dict) for c in value):
        raise SettingError(f"{where}: `cast` must be a list of mappings")
    cast = tuple(
        CastMember(
            id=_text(c, "id", f"{where} cast"),
            name=_text(c, "name", f"{where} cast"),
            faction=" ".join(_free_text(c, "faction", f"{where} cast").split()),
            known=" ".join(_free_text(c, "known", f"{where} cast").split()),
            wants=" ".join(_free_text(c, "wants", f"{where} cast").split()),
            notes=" ".join(_free_text(c, "notes", f"{where} cast").split()),
        )
        for c in value
    )
    if len({c.id for c in cast}) != len(cast):
        raise SettingError(f"{where}: cast ids must be unique")
    if len(cast) > CAST_MAX:
        raise SettingError(f"{where}: at most {CAST_MAX} cast members")
    for c in cast:
        if len(c.name) > CAST_NAME_MAX or max(len(c.known), len(c.wants), len(c.notes)) > 1000:
            raise SettingError(
                f"{where}: {c.id}'s name runs past {CAST_NAME_MAX} characters, or a field past 1000"
            )
    # The roster files people by a key made from the name (`sheet.npc_key`, which imports this
    # module), so two names that make one key would leave the second off it.
    keys = [
        "-".join("".join(ch for ch in c.name.lower() if ch.isalnum() or ch == " ").split())[:40]
        or "npc"
        for c in cast
    ]
    if len(set(keys)) != len(keys):
        raise SettingError(f"{where}: cast names must differ by more than case and punctuation")
    return cast


def _plot_notes(raw: dict[str, Any], where: str) -> str:
    notes = _free_text(raw, "gm_notes", where)
    if len(notes) > PLOT_NOTES_MAX:
        raise SettingError(f"{where}: `gm_notes` runs past {PLOT_NOTES_MAX} characters")
    return notes


def _hook(raw: dict[str, Any], where: str) -> Hook:
    return Hook(
        _text(raw, "id", where),
        _text(raw, "title", where),
        _text(raw, "pitch", where),
        _clocks(raw, where),
        gm_notes=_plot_notes(raw, where),
        cast=_cast_ids(raw, where),
        sections=_names(raw, "sections", where, SECTION_NAME_MAX),
    )


def _plot(raw: dict[str, Any], where: str) -> Plot:
    kind = raw.get("kind")
    if kind not in PLOT_KINDS:
        raise SettingError(f"{where}: `kind` is one of {', '.join(PLOT_KINDS)}")
    low, high = PLOT_SESSIONS[kind]
    sessions = raw.get("sessions", low)
    if isinstance(sessions, bool) or not isinstance(sessions, int) or not low <= sessions <= high:
        raise SettingError(f"{where}: a {kind} plot runs {low} to {high} sessions")
    thread = raw.get("thread")
    if thread is not None and not isinstance(thread, dict):
        raise SettingError(f"{where}: `thread` must be a mapping")
    if kind == "end" and thread is None:
        raise SettingError(f"{where}: an end arc closes a thread, so it names one")
    if kind == "one_off" and thread is not None:
        # A one-off stays outside the long plot lines (owner, 2026-12-08).
        raise SettingError(f"{where}: a one-off opens no thread")
    return Plot(
        id=_text(raw, "id", where),
        kind=kind,
        title=_text(raw, "title", where),
        pitch=_text(raw, "pitch", where),
        sessions=sessions,
        clocks=_clocks(raw, where),
        thread=None
        if thread is None
        else Thread(
            _text(thread, "name", f"{where} thread"), _text(thread, "pitch", f"{where} thread")
        ),
        gm_notes=_plot_notes(raw, where),
        cast=_cast_ids(raw, where),
        sections=_names(raw, "sections", where, SECTION_NAME_MAX),
    )


def _names(raw: dict[str, Any], key: str, where: str, longest: int) -> tuple[str, ...]:
    """An optional list of short names (book ids, book section names), at most `NAMES_MAX`."""
    value = raw.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise SettingError(f"{where}: `{key}` must be a list of names")
    if len(value) > NAMES_MAX or any(len(v) > longest for v in value):
        raise SettingError(f"{where}: `{key}` holds at most {NAMES_MAX} names of {longest} chars")
    return tuple(" ".join(v.split()) for v in value)


def read_yaml(text: str, where: str, max_chars: int) -> dict[str, Any]:
    """A pack's YAML as a mapping: size-capped, safe, with no anchors or aliases. Shared with the
    Traveller rules pack, which is text the owner did not write either."""
    if len(text) > max_chars:
        raise SettingError(f"{where}: larger than {max_chars} characters")
    try:
        raw = _load(text)
    except SettingError as exc:
        raise SettingError(f"{where}: {exc}") from None
    except ValueError:
        # Python's integer-string limit, from a number thousands of digits long.
        raise SettingError(f"{where}: holds a number too large to read") from None
    except yaml.YAMLError as exc:
        raise SettingError(f"{where}: not valid YAML ({exc.__class__.__name__})") from None
    except RecursionError:
        raise SettingError(f"{where}: nested too deeply") from None
    if not isinstance(raw, dict):
        raise SettingError(f"{where}: not a mapping")
    return raw


def _fitd_ship(raw: dict[str, Any], where: str) -> tuple[str, dict[str, int]]:
    ship = raw.get("ship")
    if not isinstance(ship, dict) or not isinstance(ship.get("systems"), dict):
        raise SettingError(f"{where}: `ship` needs a name and systems")
    systems = {str(k): v for k, v in ship["systems"].items()}
    if set(systems) != set(SHIP_SYSTEMS) or not all(
        isinstance(v, int) and 0 <= v <= 3 for v in systems.values()
    ):
        raise SettingError(f"{where}: ship systems are drive, comms and weapons, each 0 to 3")
    return _text(ship, "name", f"{where} ship"), {k: int(v) for k, v in systems.items()}


# A rules pack's entry id (`traveller/pack.py`), which a ship's `class` names.
_ENTRY_ID: Final = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")


def _traveller_ship(raw: dict[str, Any], where: str) -> dict[str, Any]:
    """The ship's name, its `class` (a spacecraft id in the rules pack, whose stats fill any the
    setting leaves out) and any stats the setting gives itself (`traveller/ship.py`)."""
    ship = raw.get("ship")
    if ship is None:
        return {}
    if not isinstance(ship, dict):
        raise SettingError(f"{where}: `ship` must be a mapping")
    if "systems" in ship:
        raise SettingError(f"{where}: a Traveller ship has no FitD systems")
    _text(ship, "name", f"{where} ship")
    unknown = set(ship) - {"name", "class", "account", "sensors", "weapons", *traveller_ship.STATS}
    if unknown:
        raise SettingError(f"{where}: a Traveller ship has no {sorted(unknown)[0]!r}")
    if ship.get("class") is not None and not _ENTRY_ID.match(str(ship["class"])):
        raise SettingError(f"{where}: the ship's `class` is a spacecraft id in the rules pack")
    try:
        return traveller_ship.spec(ship)
    except RuleError as exc:
        raise SettingError(f"{where}: {exc}") from None


def _optional_list(raw: dict[str, Any], key: str, where: str) -> list[dict[str, Any]]:
    return _list(raw, key, where) if raw.get(key) else []


def _pieces(art: dict[str, Any], key: str, where: str, most: int) -> tuple[ArtPiece, ...]:
    raw = art.get(key)
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(p, dict) for p in raw):
        raise SettingError(f"{where}: `art.{key}` must be a list of mappings")
    if len(raw) > most:
        raise SettingError(f"{where}: `art.{key}` holds at most {most}")
    place = key == "places"
    pieces = []
    for p in raw:
        at = f"{where} art {key}"
        piece_id = _text(p, "id", at)
        if not _PACK_ID.match(piece_id):
            raise SettingError(f"{at}: an id is 2 to 40 lower-case letters, digits or underscores")
        words = " ".join(_text(p, "words", at).split())
        if len(words) > ART_WORDS_MAX:
            raise SettingError(f"{at}: `words` is at most {ART_WORDS_MAX} characters")
        name = " ".join(_text(p, "name", at).split()) if place else ""
        if len(name) > CAST_NAME_MAX:
            raise SettingError(f"{at}: `name` is at most {CAST_NAME_MAX} characters")
        chapter = _free_text(p, "chapter", at) if place else ""
        pieces.append(ArtPiece(piece_id, words, name, chapter))
    if len({p.id for p in pieces}) != len(pieces):
        raise SettingError(f"{where}: `art.{key}` ids must be unique")
    return tuple(pieces)


def _art(raw: dict[str, Any], where: str, chapters: set[str]) -> Art:
    """The pack's `art` block: its look, mood pictures and places. Any other key is refused
    rather than ignored, so a pack written for a later wave fails loudly here."""
    art = raw.get("art")
    if art is None:
        return Art()
    if not isinstance(art, dict):
        raise SettingError(f"{where}: `art` must be a mapping")
    extra = sorted(str(k) for k in art if k not in ("look", "mood", "places"))
    if extra:
        raise SettingError(f"{where}: `art` holds look, mood and places, not `{extra[0]}`")
    look = " ".join(_free_text(art, "look", f"{where} art").split())
    if len(look) > ART_LOOK_MAX:
        raise SettingError(f"{where}: `art.look` is at most {ART_LOOK_MAX} characters")
    places = _pieces(art, "places", where, ART_PLACES_MAX)
    for p in places:
        if p.chapter and p.chapter not in chapters:
            raise SettingError(f"{where}: place {p.id} is in no chapter {p.chapter!r}")
    return Art(
        # Its own sentence: a bare "frost on steel" would run on into the scene's words.
        look if not look or look[-1] in ".!?" else f"{look}.",
        _pieces(art, "mood", where, ART_MOOD_MAX),
        places,
    )


def parse_setting(text: str, where: str = "pack", *, private: bool = False) -> Setting:
    raw = read_yaml(text, where, MAX_PACK_CHARS)
    ruleset = raw.get("ruleset", DEFAULT_RULESET)
    if ruleset not in RULESETS:
        raise SettingError(f"{where}: `ruleset` is one of {', '.join(RULESETS)}")
    traveller = ruleset == "traveller"
    if traveller:
        ship_spec = _traveller_ship(raw, where)
        ship_name, ship_systems = str(ship_spec.get("name") or ""), {}
        rules_pack = _text(raw, "rules_pack", where)
        if not _PACK_ID.match(rules_pack):
            raise SettingError(f"{where}: `rules_pack` is a rules pack's id")
        lists = _optional_list
        books = _names(raw, "books", where, 40)
        if any(not _PACK_ID.match(b) for b in books):
            raise SettingError(f"{where}: `books` are book ids")
    else:
        ship_name, ship_systems = _fitd_ship(raw, where)
        ship_spec = {}
        if raw.get("rules_pack") is not None:
            raise SettingError(f"{where}: only a Traveller setting names a `rules_pack`")
        rules_pack = ""
        lists = _list
        if raw.get("books") is not None:
            raise SettingError(f"{where}: only a Traveller setting reads `books`")
        books = ()
    playbooks = tuple(
        Playbook(
            _text(p, "name", where),
            _text(p, "blurb", where),
            _abilities(p, where),
        )
        for p in lists(raw, "playbooks", where)
    )
    if traveller and playbooks:
        raise SettingError(f"{where}: a Traveller character takes a career, not a playbook")
    if any(not p.abilities for p in playbooks):
        raise SettingError(f"{where}: every playbook needs at least one ability")
    if len({p.name for p in playbooks}) != len(playbooks):
        raise SettingError(f"{where}: playbook names must be unique")
    hooks = tuple(_hook(h, f"{where} hook") for h in lists(raw, "starter_hooks", where))
    if len({h.id for h in hooks}) != len(hooks):
        raise SettingError(f"{where}: starter hook ids must be unique")
    plots_raw = raw.get("plots") or []
    if not isinstance(plots_raw, list) or not all(isinstance(p, dict) for p in plots_raw):
        raise SettingError(f"{where}: `plots` must be a list of mappings")
    plots = tuple(_plot(p, f"{where} plot") for p in plots_raw)
    if len({p.id for p in plots} | {h.id for h in hooks}) != len(plots) + len(hooks):
        raise SettingError(f"{where}: hook and plot ids must be unique")
    cast = _cast(raw, where)
    known = {c.id for c in cast}
    for source in (*hooks, *plots):
        missing = [c for c in source.cast if c not in known]
        if missing:
            raise SettingError(f"{where}: {source.id} names cast not in the pack: {missing[0]}")
    return Setting(
        id=_text(raw, "id", where),
        name=_text(raw, "name", where),
        premise=_text(raw, "premise", where),
        ship_name=ship_name,
        ship_systems=ship_systems,
        playbooks=playbooks,
        factions=_named(raw, "factions", where, lists),
        places=_named(raw, "places", where, lists),
        starter_hooks=hooks,
        gm_notes=_free_text(raw, "gm_notes", where),
        plots=plots,
        credit=" ".join(_free_text(raw, "credit", where).split()),
        private=private,
        cast=cast,
        ruleset=ruleset,
        rules_pack=rules_pack,
        books=books,
        ship_spec=ship_spec,
        # Only a Traveller game pins a chapter, so only its places can name one.
        art=_art(raw, where, {h.id for h in hooks} | {p.id for p in plots} if traveller else set()),
    )


def load_settings(directory: Path = _DIR) -> dict[str, Setting]:
    settings: dict[str, Setting] = {}
    for path in sorted(directory.glob("*.yaml")):
        setting = parse_setting(path.read_text(encoding="utf-8"), path.name)
        if setting.id != path.stem or setting.id in settings:
            raise SettingError(f"{path.name}: id must match the file name and be unique")
        settings[setting.id] = setting
    return settings
