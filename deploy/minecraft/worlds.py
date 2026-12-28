"""World slots and the backup index (docs/plans/MINECRAFT_BEDROCK_PLAN.md §M2, §M3).

The server holds several worlds, one loaded at a time. A **slot** is a folder under
`worlds/` plus a record here (name, seed, per-world game settings). Slot 1's folder is
`world`, the name the M0a rig already used, so the existing world becomes slot 1 with
nothing moved. Every other slot's folder is its id.

Backups are `.mcworld` files in the snapshot folder. This index adds what a filename
can't hold: which slot a backup belongs to, whether it is automatic or the owner's,
whether it is pinned, and when a copy last left the box (Minecraft backups are kept
apart from the box backups, so a download is the only off-box copy).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import struct
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

DEFAULT_SLOTS = 5
# Newest N unpinned backups kept per world; automatic ones go before the owner's.
KEEP_PER_SLOT = 20
# An imported .mcworld is a zip of a world; bigger than this is not a family world.
MAX_IMPORT_BYTES = 1024 * 1024 * 1024
GAMEMODES = ("survival", "creative", "adventure")
# The world rules this BDS version reports (`gamerule` on 1.26.52.3), with its defaults.
# Used to validate a change for a world that isn't loaded; a loaded world's live list
# (parsed from the console) supersedes it, so a new rule in a later version just works.
DEFAULT_RULES: dict[str, bool | int | str] = {
    "commandBlockOutput": True,
    "doDayLightCycle": True,
    "doEntityDrops": True,
    "doFireTick": True,
    "recipesUnlock": True,
    "doLimitedCrafting": False,
    "doMobLoot": True,
    "doMobSpawning": True,
    "doTileDrops": True,
    "doWeatherCycle": True,
    "drowningDamage": True,
    "fallDamage": True,
    "fireDamage": True,
    "keepInventory": False,
    "mobGriefing": True,
    "pvp": True,
    "showCoordinates": False,
    "playerWaypoints": "everyone",
    "locatorbar": True,
    "showDaysPlayed": False,
    "naturalRegeneration": True,
    "tntExplodes": True,
    "sendCommandFeedback": True,
    "maxCommandChainLength": 65535,
    "doInsomnia": True,
    "commandBlocksEnabled": True,
    "randomTickSpeed": 1,
    "doImmediateRespawn": False,
    "showDeathMessages": True,
    "functionCommandLimit": 10000,
    "spawnRadius": 10,
    "showTags": True,
    "freezeDamage": True,
    "respawnBlocksExplode": True,
    "showBorderEffect": True,
    "showRecipeMessages": True,
    "playersSleepingPercentage": 100,
    "projectilesCanBreakBlocks": True,
    "tntExplosionDropDecay": False,
}
_RULE_TOKEN = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
_SEED_MAX = 64
DIFFICULTIES = ("peaceful", "easy", "normal", "hard")
# "skipped": the build passed the world over (made before it shipped, or already played).
WRECK_STATES = (None, "armed", "done", "skipped")


def slot_ids(count: int) -> list[str]:
    return [f"slot{i}" for i in range(1, count + 1)]


def folder_of(slot_id: str) -> str:
    return "world" if slot_id == "slot1" else slot_id


class SlotStore:
    def __init__(
        self, path: Path, worlds_dir: Path, count: int = DEFAULT_SLOTS
    ) -> None:
        self.path = path
        self.worlds_dir = worlds_dir
        self.count = count
        # Writers on several threads (world jobs, the tracker marking a wreck built): an
        # update is read-modify-write, so they take turns, and each write lands whole.
        self._lock = threading.Lock()

    def _write(self, raw: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(raw, indent=2, sort_keys=True))
        os.replace(tmp, self.path)

    def _raw(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            raw = {}
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}

    def all(self) -> list[dict[str, Any]]:
        raw = self._raw()
        out = []
        for sid in slot_ids(self.count):
            rec = {
                "id": sid,
                "folder": folder_of(sid),
                "name": None,
                "seed": None,
                "gamemode": "survival",
                "difficulty": "normal",
                "cheats": False,
                "origin": None,
                # The spawn wreck (§SW1): "armed" until the pack reports it built, then
                # "done" ("skipped" when it passed the world over); None for a world the
                # box didn't generate, which never gets one.
                "wreck": None,
                # Made over the debug API for testing (§SW4): only such a world can be
                # reset or emptied there. The owner resetting, importing or restoring
                # over it clears it.
                "test": False,
                # The Power Pack charm (§M10): off is a vanilla world; on, the world's
                # keepInventory is held on and the jbrain pack drops for a player who
                # died without both a Power Pack and their own Tricorder.
                "power_pack_keep": False,
                # Transport on request (§M10): on by default; off, the jbrain pack
                # refuses every Power Pack teleport in this world.
                "power_pack_transport": True,
                # The bot's switch (MINECRAFT_BOT_PLAN.md §B0): its pack goes in
                # only while this, the `test` mark and level.dat's Beta APIs flag all
                # hold, each checked at every load.
                "bot": False,
                **raw.get(sid, {}),
            }
            rec["exists"] = self.exists(rec["folder"])
            if rec["exists"] and not rec["name"]:
                # A world that predates the slot records (the M0a rig's) gets a name.
                rec["name"] = "World" if sid == "slot1" else sid
            out.append(rec)
        return out

    def get(self, slot_id: str) -> dict[str, Any]:
        for rec in self.all():
            if rec["id"] == slot_id:
                return rec
        raise ValueError(f"no such slot: {slot_id}")

    def by_folder(self, folder: str) -> dict[str, Any] | None:
        return next((r for r in self.all() if r["folder"] == folder), None)

    def update(self, slot_id: str, **fields: Any) -> dict[str, Any]:
        self.get(slot_id)  # validates the id
        with self._lock:
            raw = self._raw()
            rec = raw.get(slot_id, {})
            for key, value in fields.items():
                if key == "gamemode" and value not in GAMEMODES:
                    raise ValueError(
                        f"game mode must be one of {', '.join(GAMEMODES)}"
                    )
                if key in (
                    "power_pack_keep",
                    "power_pack_transport",
                    "bot",
                ) and not isinstance(
                    value, bool
                ):
                    raise ValueError(f"{key} is true or false")
                if key == "wreck" and value not in WRECK_STATES:
                    raise ValueError(f"wreck must be one of {WRECK_STATES}")
                if key == "difficulty" and value not in DIFFICULTIES:
                    raise ValueError(
                        f"difficulty must be one of {', '.join(DIFFICULTIES)}"
                    )
                if key == "name" and value is not None:
                    value = " ".join(str(value).split())[:40] or None
                rec[key] = value
            raw[slot_id] = rec
            self._write(raw)
        return self.get(slot_id)

    def clear(self, slot_id: str) -> None:
        with self._lock:
            raw = self._raw()
            raw.pop(slot_id, None)
            self._write(raw)

    def exists(self, folder: str) -> bool:
        d = self.worlds_dir / folder
        return (d / "level.dat").is_file() or (d / "db").is_dir()


def new_seed() -> str:
    # A seed chosen here rather than by BDS, so "reset with the same seed" stays
    # possible for every world this box created.
    return str(secrets.randbelow(2**63))


def dir_size(path: Path) -> int:
    return (
        sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        if path.is_dir()
        else 0
    )


class SnapshotIndex:
    def __init__(self, path: Path, snapshot_dir: Path) -> None:
        self.path = path
        self.dir = snapshot_dir

    def _raw(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            raw = {}
        raw.setdefault("snapshots", {})
        raw.setdefault("downloads", {})
        return raw

    def _save(self, raw: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(raw, indent=2, sort_keys=True))

    def record(
        self, name: str, folder: str, label: str, auto: bool, note: str = ""
    ) -> None:
        raw = self._raw()
        raw["snapshots"][name] = {
            "folder": folder,
            "label": label,
            "auto": auto,
            "pinned": False,
            "note": note,
        }
        self._save(raw)

    def entry(self, name: str) -> dict[str, Any]:
        """A snapshot's record. Files with no record predate the index: their folder
        is the filename prefix, and a `pre-` label marks the automatic ones."""
        rec = self._raw()["snapshots"].get(name)
        if rec:
            return {"downloaded_at": None, "note": "", **rec}
        folder = name.split("-2", 1)[0] if "-2" in name else "world"
        return {
            "folder": folder,
            "label": "",
            "auto": "-pre-" in name,
            "pinned": False,
            "downloaded_at": None,
            "note": "",
        }

    def set_pinned(self, name: str, pinned: bool) -> None:
        raw = self._raw()
        rec = raw["snapshots"].setdefault(name, self.entry(name))
        rec["pinned"] = pinned
        self._save(raw)

    def forget(self, name: str) -> None:
        raw = self._raw()
        raw["snapshots"].pop(name, None)
        self._save(raw)

    def note_download(self, name: str, folder: str) -> None:
        raw = self._raw()
        now = time.time()
        raw["downloads"][folder] = now
        raw["snapshots"].setdefault(name, self.entry(name))["downloaded_at"] = now
        self._save(raw)

    def last_download(self, folder: str) -> float | None:
        return self._raw()["downloads"].get(folder)

    def listing(self, folder: str | None = None) -> list[dict[str, Any]]:
        if not self.dir.is_dir():
            return []
        out = []
        for p in sorted(
            self.dir.glob("*.mcworld"), key=lambda p: p.stat().st_mtime, reverse=True
        ):
            rec = self.entry(p.name)
            if folder is not None and rec["folder"] != folder:
                continue
            st = p.stat()
            out.append(
                {"name": p.name, "bytes": st.st_size, "created": st.st_mtime, **rec}
            )
        return out

    def prune(self, folder: str, keep: int = KEEP_PER_SLOT) -> list[str]:
        """Keep the newest `keep` unpinned backups of one world. Automatic ones are
        removed before the owner's; pinned ones are never counted or removed."""
        unpinned = [s for s in self.listing(folder) if not s["pinned"]]
        excess = len(unpinned) - keep
        removed: list[str] = []
        if excess <= 0:
            return removed
        oldest_first = sorted(unpinned, key=lambda s: s["created"])
        for pick_auto in (True, False):
            for s in oldest_first:
                if len(removed) == excess:
                    break
                if s["auto"] == pick_auto and s["name"] not in removed:
                    (self.dir / s["name"]).unlink(missing_ok=True)
                    self.forget(s["name"])
                    removed.append(s["name"])
        return removed


def check_world_zip(path: Path) -> str:
    """Validate an uploaded .mcworld; return the prefix its world sits under ("" when
    level.dat is at the root, "Name/" when the zip wraps one folder). Refuses anything
    that isn't a Bedrock world or that would write outside the slot."""
    if path.stat().st_size > MAX_IMPORT_BYTES:
        raise ValueError("that file is too big to be a Bedrock world (over 1 GB)")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError("that isn't a .mcworld (not a zip file)") from exc
    with zf:
        names = zf.namelist()
        for n in names:
            parts = Path(n).parts
            if n.startswith("/") or ".." in parts:
                raise ValueError(f"the file has an unsafe path inside it: {n}")
        if "level.dat" in names:
            return ""
        tops = {n.split("/", 1)[0] for n in names if "/" in n}
        if len(tops) == 1:
            top = next(iter(tops))
            if f"{top}/level.dat" in names:
                return f"{top}/"
    raise ValueError("that isn't a Bedrock world (no level.dat inside)")


def extract_world(path: Path, prefix: str, dest: Path) -> None:
    dest.mkdir(parents=True)
    root = dest.resolve()
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if not info.filename.startswith(prefix) or info.filename == prefix:
                continue
            rel = info.filename[len(prefix) :]
            target = (root / rel).resolve()
            if root not in target.parents:
                raise ValueError(f"unsafe path inside the world: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)


def level_name(world: Path) -> str | None:
    try:
        return (world / "levelname.txt").read_text(encoding="utf-8").strip()[
            :40
        ] or None
    except (FileNotFoundError, UnicodeDecodeError):
        return None


def parse_gamerules(lines: list[str]) -> dict[str, bool | int | str]:
    """`gamerule` with no arguments prints every rule on one line:
    "doFireTick = true, randomTickSpeed = 1, playerWaypoints = everyone, …"."""
    out: dict[str, bool | int | str] = {}
    for line in lines:
        body = line.split("]", 1)[1] if line.startswith("[") else line
        for part in body.split(","):
            if "=" not in part:
                continue
            key, value = (x.strip() for x in part.split("=", 1))
            if not _RULE_TOKEN.match(key):
                continue
            out[key] = coerce_rule(value)
    return out


def coerce_rule(value: Any) -> bool | int | str:
    if isinstance(value, bool):
        return value
    text = str(value).strip()
    if text in ("true", "false"):
        return text == "true"
    try:
        return int(text)
    except ValueError:
        return text


def check_rules(
    changes: dict[str, Any], known: dict[str, bool | int | str]
) -> dict[str, bool | int | str]:
    """Validate a change set against the known rules: the name must exist and the value
    must have the rule's type (a choice rule takes a single lowercase word)."""
    out: dict[str, bool | int | str] = {}
    for key, raw in changes.items():
        if key not in known:
            raise ValueError(f"unknown world rule: {key}")
        current, value = known[key], coerce_rule(raw)
        if type(value) is not type(current):
            raise ValueError(f"{key} takes a {type(current).__name__}")
        if isinstance(value, int) and not isinstance(value, bool) and value < 0:
            raise ValueError(f"{key} can't be negative")
        if isinstance(value, str) and not re.fullmatch(r"[a-z_]{1,32}", value):
            raise ValueError(f"{key}: not a valid choice")
        out[key] = value
    return out


def rule_command(key: str, value: bool | int | str) -> str:
    shown = ("true" if value else "false") if isinstance(value, bool) else str(value)
    return f"gamerule {key} {shown}"


def check_seed(seed: str) -> str:
    """Bedrock's create-world box takes any text as a seed; BDS hashes non-numbers."""
    seed = seed.strip()
    if len(seed) > _SEED_MAX or any(c in seed for c in "\r\n"):
        raise ValueError(f"a seed is up to {_SEED_MAX} characters on one line")
    return seed


# level.dat is Bedrock's world header: an 8-byte prefix (format version, length), then
# one little-endian NBT compound. The world's own seed, game mode, difficulty, cheats
# and rules live here, so an imported or restored world describes itself.
_LEVEL_DAT_MAX = 1 << 20
_NBT_FIXED = {1: "<b", 2: "<h", 3: "<i", 4: "<q", 5: "<f", 6: "<d"}
_NBT_ARRAY = {7: 1, 11: 4, 12: 8}
_GAMETYPES = {0: "survival", 1: "creative", 2: "adventure"}


class _Nbt:
    def __init__(self, data: bytes) -> None:
        self.data, self.pos = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise ValueError("level.dat is truncated")
        out = self.data[self.pos : self.pos + n]
        self.pos += n
        return out

    def unpack(self, fmt: str) -> Any:
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self) -> str:
        return self.take(self.unpack("<H")).decode("utf-8", "replace")

    def payload(self, tag: int, depth: int) -> Any:
        """A tag's value. Only the top level's scalars are kept: nested compounds and
        lists are walked past (depth-limited) and read as None."""
        if depth > 32:
            raise ValueError("level.dat nests too deep")
        if tag in _NBT_FIXED:
            return self.unpack(_NBT_FIXED[tag])
        if tag in _NBT_ARRAY:
            self.take(self.unpack("<i") * _NBT_ARRAY[tag])
            return None
        if tag == 8:
            return self.string()
        if tag == 9:
            inner, count = self.unpack("<b"), self.unpack("<i")
            for _ in range(max(count, 0)):
                self.payload(inner, depth + 1)
            return None
        if tag == 10:
            while (inner := self.unpack("<b")) != 0:
                self.string()
                self.payload(inner, depth + 1)
            return None
        raise ValueError(f"level.dat has an unknown tag {tag}")

    def top(self) -> dict[str, Any]:
        self.take(8)
        if self.unpack("<b") != 10:
            raise ValueError("level.dat does not start with a compound")
        self.string()
        out: dict[str, Any] = {}
        while (tag := self.unpack("<b")) != 0:
            name = self.string()
            out[name] = self.payload(tag, 1)
        return out


def read_level_dat(world: Path) -> dict[str, Any]:
    """The top-level values of a world's level.dat; {} when it is missing or not one."""
    path = world / "level.dat"
    try:
        if path.stat().st_size > _LEVEL_DAT_MAX:
            return {}
        return _Nbt(path.read_bytes()).top()
    except (OSError, ValueError, struct.error):
        return {}


def world_facts(world: Path) -> dict[str, Any]:
    """What a world says about itself, as slot fields: seed, game mode, difficulty,
    cheats, and the rules it was saved with (level.dat keeps rule names lowercased).
    Only the fields it actually holds are returned."""
    top = read_level_dat(world)
    out: dict[str, Any] = {}
    if isinstance(top.get("RandomSeed"), int):
        out["seed"] = str(top["RandomSeed"])
    if top.get("GameType") in _GAMETYPES:
        out["gamemode"] = _GAMETYPES[top["GameType"]]
    if isinstance(top.get("Difficulty"), int) and 0 <= top["Difficulty"] < 4:
        out["difficulty"] = DIFFICULTIES[top["Difficulty"]]
    if isinstance(top.get("commandsEnabled"), int):
        out["cheats"] = bool(top["commandsEnabled"])
    lowered = {k.lower(): v for k, v in top.items()}
    rules: dict[str, bool | int | str] = {}
    for key, default in DEFAULT_RULES.items():
        value = lowered.get(key.lower())
        if isinstance(default, bool) and isinstance(value, int):
            rules[key] = bool(value)
        elif isinstance(default, int) and isinstance(value, int):
            rules[key] = value
        elif isinstance(default, str) and isinstance(value, str) and value:
            rules[key] = value
    if rules:
        out["rules_known"] = {**DEFAULT_RULES, **rules}
    return out


# The Beta APIs experiment (docs/plans/MINECRAFT_BOT_PLAN.md §B0): the game's own
# toggle is a compound in level.dat, so turning it on means writing level.dat back. The
# reader above keeps only top-level scalars; this pair keeps every tag with its type,
# because BDS rejects a level.dat whose tags changed type (a byte read back as an int).
BETA_APIS = "gametest"
_EXPERIMENTS = "experiments"
# What the game itself writes when a world is saved with a toggle on: the toggle, and
# the two markers that make the world list show it as experimental for good.
_BETA_TAGS = (BETA_APIS, "experiments_ever_used", "saved_with_toggled_experiments")
_TAG_BYTE, _TAG_LIST, _TAG_COMPOUND = 1, 9, 10


class LevelDat:
    """A whole level.dat: the header's storage version, the root's name, and the root
    compound as {name: (tag, value)}. A list's value is (element tag, [values]); a
    compound's is another such dict, in file order."""

    def __init__(self, version: int, name: str, root: dict[str, tuple[int, Any]]):
        self.version, self.name, self.root = version, name, root


class _TreeReader(_Nbt):
    # Strings round-trip byte for byte even when they aren't valid UTF-8.
    def string(self) -> str:
        return self.take(self.unpack("<H")).decode("utf-8", "surrogateescape")

    def payload(self, tag: int, depth: int) -> Any:
        if depth > 32:
            raise ValueError("level.dat nests too deep")
        if tag in _NBT_FIXED:
            return self.unpack(_NBT_FIXED[tag])
        if tag in _NBT_ARRAY:
            width = _NBT_ARRAY[tag]
            count = self.unpack("<i")
            raw = self.take(count * width)
            fmt = {1: "b", 4: "i", 8: "q"}[width]
            return list(struct.unpack(f"<{count}{fmt}", raw))
        if tag == 8:
            return self.string()
        if tag == _TAG_LIST:
            inner, count = self.unpack("<b"), self.unpack("<i")
            return (inner, [self.payload(inner, depth + 1) for _ in range(count)])
        if tag == _TAG_COMPOUND:
            return self.compound(depth)
        raise ValueError(f"level.dat has an unknown tag {tag}")

    def compound(self, depth: int) -> dict[str, tuple[int, Any]]:
        out: dict[str, tuple[int, Any]] = {}
        while (inner := self.unpack("<b")) != 0:
            name = self.string()
            out[name] = (inner, self.payload(inner, depth + 1))
        return out


def parse_level_dat(data: bytes) -> LevelDat:
    if len(data) > _LEVEL_DAT_MAX:
        raise ValueError("level.dat is too big")
    r = _TreeReader(data)
    try:
        version, length = struct.unpack("<ii", r.take(8))
        if length != len(data) - 8:
            raise ValueError("level.dat's length doesn't match its header")
        if r.unpack("<b") != _TAG_COMPOUND:
            raise ValueError("level.dat does not start with a compound")
        name = r.string()
        root = r.compound(0)
    except struct.error as exc:
        raise ValueError("level.dat is truncated") from exc
    if r.pos != len(data):
        raise ValueError("level.dat has bytes after its compound")
    return LevelDat(version, name, root)


def _put_string(out: list[bytes], text: str) -> None:
    raw = text.encode("utf-8", "surrogateescape")
    out.append(struct.pack("<H", len(raw)) + raw)


def _put(out: list[bytes], tag: int, value: Any) -> None:
    if tag in _NBT_FIXED:
        out.append(struct.pack(_NBT_FIXED[tag], value))
    elif tag in _NBT_ARRAY:
        fmt = {1: "b", 4: "i", 8: "q"}[_NBT_ARRAY[tag]]
        out.append(struct.pack(f"<i{len(value)}{fmt}", len(value), *value))
    elif tag == 8:
        _put_string(out, value)
    elif tag == _TAG_LIST:
        inner, items = value
        out.append(struct.pack("<bi", inner, len(items)))
        for item in items:
            _put(out, inner, item)
    elif tag == _TAG_COMPOUND:
        for name, (inner, item) in value.items():
            out.append(struct.pack("<b", inner))
            _put_string(out, name)
            _put(out, inner, item)
        out.append(b"\x00")
    else:
        raise ValueError(f"can't write tag {tag}")


def dump_level_dat(level: LevelDat) -> bytes:
    """The file back: the header keeps its storage version and gets the new length."""
    out: list[bytes] = [struct.pack("<b", _TAG_COMPOUND)]
    _put_string(out, level.name)
    _put(out, _TAG_COMPOUND, level.root)
    body = b"".join(out)
    return struct.pack("<ii", level.version, len(body)) + body


def beta_apis_in(data: bytes) -> bool:
    """Whether a level.dat's bytes carry the Beta APIs toggle; False for any file that
    isn't a readable level.dat."""
    try:
        root = parse_level_dat(data).root
    except ValueError:
        return False
    tag, experiments = root.get(_EXPERIMENTS, (0, None))
    if tag != _TAG_COMPOUND:
        return False
    flag_tag, flag = experiments.get(BETA_APIS, (0, 0))
    return flag_tag == _TAG_BYTE and flag == 1


def beta_apis(world: Path) -> bool:
    path = world / "level.dat"
    try:
        if path.stat().st_size > _LEVEL_DAT_MAX:
            return False
        return beta_apis_in(path.read_bytes())
    except OSError:
        return False


def zip_beta_apis(path: Path, member: str) -> bool:
    """The same answer for a world still inside a .mcworld, before it is unpacked."""
    try:
        with zipfile.ZipFile(path) as zf:
            info = zf.getinfo(member)
            if info.file_size > _LEVEL_DAT_MAX:
                return False
            return beta_apis_in(zf.read(info))
    except (OSError, KeyError, zipfile.BadZipFile):
        return False


def set_beta_apis(world: Path) -> None:
    """Turn the Beta APIs toggle on in a stopped world's level.dat, atomically: a file
    that can't be parsed is refused rather than rewritten, so a world BDS can read is
    never replaced by one it can't."""
    path = world / "level.dat"
    level = parse_level_dat(path.read_bytes())
    tag, experiments = level.root.get(_EXPERIMENTS, (_TAG_COMPOUND, {}))
    if tag != _TAG_COMPOUND:
        raise ValueError("level.dat's experiments isn't a compound")
    for key in _BETA_TAGS:
        experiments[key] = (_TAG_BYTE, 1)
    level.root[_EXPERIMENTS] = (_TAG_COMPOUND, experiments)
    tmp = path.with_name("level.dat.tmp")
    with open(tmp, "wb") as out:
        out.write(dump_level_dat(level))
        # On disk before the rename, so a power cut can't leave an empty level.dat.
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)
