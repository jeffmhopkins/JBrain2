"""Setting packs: the world a campaign is played in, as YAML.

A pack names the premise, the crew's ship, the playbooks a character can take (each with the
special abilities it offers), the factions and places, the starter hooks for the early stage's
single-session games, and the GM's hidden notes. The built-in packs ship beside this module,
as the drills' scenarios do. A pack the owner loads from his own files later (plan §7) is
text he did not write, so every pack goes through `parse_setting`, which is size-capped and
uses `yaml.safe_load`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml

from jbrain.rpg.engine import SHIP_SYSTEMS, RuleError, new_clock

_DIR = Path(__file__).parent / "settings"
MAX_PACK_CHARS: Final = 200_000


class SettingError(ValueError):
    """A pack that does not parse into a playable setting."""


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
class Hook:
    id: str
    title: str
    pitch: str
    clocks: tuple[tuple[str, int], ...]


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

    @property
    def playbook_names(self) -> tuple[str, ...]:
        return tuple(p.name for p in self.playbooks)

    def playbook(self, name: str) -> Playbook:
        for p in self.playbooks:
            if p.name == name:
                return p
        raise SettingError(f"{self.name} has no playbook {name!r}.")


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


def _named(raw: dict[str, Any], key: str, where: str) -> tuple[Named, ...]:
    return tuple(
        Named(_text(n, "name", f"{where} {key}"), _text(n, "about", f"{where} {key}"))
        for n in _list(raw, key, where)
    )


def _hook(raw: dict[str, Any], where: str) -> Hook:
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
            raise SettingError(f"{where}: a starter clock has 4, 6 or 8 segments")
        clocks.append((clock.name, clock.segments))
    return Hook(
        _text(raw, "id", where),
        _text(raw, "title", where),
        _text(raw, "pitch", where),
        tuple(clocks),
    )


def parse_setting(text: str, where: str = "pack") -> Setting:
    if len(text) > MAX_PACK_CHARS:
        raise SettingError(f"{where}: larger than {MAX_PACK_CHARS} characters")
    try:
        raw = yaml.safe_load(text)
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
            tuple(str(a).strip() for a in p.get("abilities") or [] if str(a).strip()),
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
        gm_notes=str(raw.get("gm_notes") or "").strip(),
    )


def load_settings(directory: Path = _DIR) -> dict[str, Setting]:
    settings: dict[str, Setting] = {}
    for path in sorted(directory.glob("*.yaml")):
        setting = parse_setting(path.read_text(encoding="utf-8"), path.name)
        if setting.id != path.stem or setting.id in settings:
            raise SettingError(f"{path.name}: id must match the file name and be unique")
        settings[setting.id] = setting
    return settings
