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
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml

from jbrain.rpg.engine import SHIP_SYSTEMS, RuleError, new_clock

_DIR = Path(__file__).parent / "settings"
MAX_PACK_CHARS: Final = 200_000
# A plot's notes ride in every GM turn of its game, and its cast is written to the roster, so
# both are bounded below the pack's own cap (npc_add's limits for a name and a field).
PLOT_NOTES_MAX: Final = 12_000
CAST_MAX: Final = 200
CAST_NAME_MAX: Final = 120


class SettingError(ValueError):
    """A pack that does not parse into a playable setting."""


class _NoAliasLoader(yaml.SafeLoader):
    """`safe_load` with no anchors or aliases. An alias is cheap to parse but expands when the
    value is used, so a small pack could otherwise unfold into gigabytes (a billion-laughs pack
    from a file the owner did not write)."""

    def compose_node(self, parent: Any, index: Any) -> Any:  # type: ignore[override]
        if self.check_event(yaml.AliasEvent):
            raise SettingError("a pack may not use YAML anchors or aliases")
        return super().compose_node(parent, index)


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


def _named(raw: dict[str, Any], key: str, where: str) -> tuple[Named, ...]:
    return tuple(
        Named(_text(n, "name", f"{where} {key}"), _text(n, "about", f"{where} {key}"))
        for n in _list(raw, key, where)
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
    )


def parse_setting(text: str, where: str = "pack", *, private: bool = False) -> Setting:
    if len(text) > MAX_PACK_CHARS:
        raise SettingError(f"{where}: larger than {MAX_PACK_CHARS} characters")
    try:
        raw = yaml.load(text, Loader=_NoAliasLoader)  # noqa: S506 — a SafeLoader subclass
    except SettingError as exc:
        raise SettingError(f"{where}: {exc}") from None
    except ValueError:
        # Python's integer-string limit, from a number thousands of digits long.
        raise SettingError(f"{where}: holds a number too large to read") from None
    except yaml.YAMLError as exc:
        raise SettingError(f"{where}: not valid YAML ({exc.__class__.__name__})") from None
    if not isinstance(raw, dict):
        raise SettingError(f"{where}: not a mapping")
    ship = raw.get("ship")
    if not isinstance(ship, dict) or not isinstance(ship.get("systems"), dict):
        raise SettingError(f"{where}: `ship` needs a name and systems")
    systems = {str(k): v for k, v in ship["systems"].items()}
    if set(systems) != set(SHIP_SYSTEMS) or not all(
        isinstance(v, int) and 0 <= v <= 3 for v in systems.values()
    ):
        raise SettingError(f"{where}: ship systems are drive, comms and weapons, each 0 to 3")
    playbooks = tuple(
        Playbook(
            _text(p, "name", where),
            _text(p, "blurb", where),
            _abilities(p, where),
        )
        for p in _list(raw, "playbooks", where)
    )
    if any(not p.abilities for p in playbooks):
        raise SettingError(f"{where}: every playbook needs at least one ability")
    if len({p.name for p in playbooks}) != len(playbooks):
        raise SettingError(f"{where}: playbook names must be unique")
    hooks = tuple(_hook(h, f"{where} hook") for h in _list(raw, "starter_hooks", where))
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
        ship_name=_text(ship, "name", f"{where} ship"),
        ship_systems={k: int(v) for k, v in systems.items()},
        playbooks=playbooks,
        factions=_named(raw, "factions", where),
        places=_named(raw, "places", where),
        starter_hooks=hooks,
        gm_notes=_free_text(raw, "gm_notes", where),
        plots=plots,
        credit=" ".join(_free_text(raw, "credit", where).split()),
        private=private,
        cast=cast,
    )


def load_settings(directory: Path = _DIR) -> dict[str, Setting]:
    settings: dict[str, Setting] = {}
    for path in sorted(directory.glob("*.yaml")):
        setting = parse_setting(path.read_text(encoding="utf-8"), path.name)
        if setting.id != path.stem or setting.id in settings:
            raise SettingError(f"{path.name}: id must match the file name and be unique")
        settings[setting.id] = setting
    return settings
