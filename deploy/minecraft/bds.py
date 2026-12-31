"""The running Bedrock server: its process, its console, and hot snapshots.

BDS has no RCON. Its one control channel is the console — commands on stdin, replies
and logs on stdout — so whoever owns that pipe owns graceful stop, consistent backups
and (later) the companion bridge. This module is that owner; nothing else writes to
the server's stdin.
"""

from __future__ import annotations

import collections
import contextlib
import io
import json
import os
import re
import subprocess
import threading
import time
import uuid
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import botverbs

LOG_LINES = 5000
# Join/leave events kept for the api's drain. It polls every few seconds, so this is
# hours of headroom; a gap (the api down longer than that) loses only events the api
# would reconcile anyway from `/status`'s online list.
EVENTS_KEPT = 2000
# Changes on every wrapper start, so the api can tell "event ids restarted" from "no new
# events" and close any session the restart cut off.
BOOT_ID = uuid.uuid4().hex
# BDS's own lines open `[<date time> INFO] `. Every lifecycle line is matched only right
# after that prefix, never searched for: the pack logs a player's raw `/jb:dave` text
# inside its own line, so `Player connected: Me, xuid: <victim>` anywhere else in a line
# would otherwise hand Me the victim's xuid, and with it their Dave (N3).
# Some BDS builds prefix every line with this when file logging is off.
_NO_LOG = r"(?:NO LOG FILE! - )?"
_BDS = _NO_LOG + r"\[[^\[\]]* INFO\] "
_CONNECTED = re.compile(_BDS + r"Player connected: ([^,]+), xuid: ?(\d*)")
_DISCONNECTED = re.compile(_BDS + r"Player disconnected: ([^,]+), xuid")
# Script output, `[… INFO] [Scripting] [jbrain] {"ev": "death", …}`: read as the pack's
# and never as a BDS lifecycle line, whatever text it quotes. A gamertag can't hold
# `[`, so no line BDS writes about a player carries the pack's `[jbrain] ` tag either.
_SCRIPTING = re.compile(_NO_LOG + r"(?:\[[^\[\]]*\] )?\[Scripting\] ")
# Anchored: the event's JSON must be the WHOLE pack line, so a `say` line that quotes
# player-influenced text ending in a `[jbrain] {...}` can't pass as an event.
_PACK_LINE = re.compile(
    _NO_LOG + r"(?:\[[^\[\]]*\] )?(?:\[Scripting\] )?\[jbrain\] (\{.*\})\s*$"
)
# The bot pack's results (MINECRAFT_BOT_PLAN §B1a, §2), stricter than _PACK_LINE: only
# behind BDS's own full `[YYYY-MM-DD … INFO] [Scripting] ` prefix, so nothing another
# line quotes can pass as one. They go to the bot's own store, never the event ring.
_BOT_LINE = re.compile(
    _NO_LOG
    + r"\[\d{4}-\d{2}-\d{2} [^\[\]]* INFO\] \[Scripting\] \[jbrain\] "
    + r'(\{"ev":"bot",.*\})\s*$'
)
# A part of a bot `look`'s view (§B3), behind the same full prefix. Kept off the log
# ring, the console replies and the printed log: a stub stands in for each.
_VIEW_LINE = re.compile(
    _NO_LOG
    + r"\[\d{4}-\d{2}-\d{2} [^\[\]]* INFO\] \[Scripting\] \[jbrain\] "
    + r'(\{"ev":"view",.*\})\s*$'
)
# `wreck` is the spawn wreck reporting its build (plan §SW1): loaded, pod, ship, done.
# `beacon` and `gate` are a No-Spawn Beacon or a wormhole gate changing, `beacons` and
# `gates` every one of them, sent after each load (§M26): the map's and Dave's record.
MARKER_EVENTS = ("beacon", "gate", "beacons", "gates")
# `scan` is a player's Tricorder scan changing, `scans` every kept one after each load
# (§M25): the map's and Dave's read of what each scan is finding.
SCAN_EVENTS = ("scan", "scans")
# `spawnpoint` is a player's respawn point changing, and every join's resend (§M8, beds):
# the kind read from the block at it, `none` with no coordinates when there is none, and
# `unknown` when the pack couldn't read the blocks (the api judges it against its rows).
SPAWN_KINDS = ("bed", "anchor", "other", "none", "unknown")
PACK_EVENTS = (
    "death",
    "respawn",
    "dave",
    "wreck",
    "spawnpoint",
    *MARKER_EVENTS,
    *SCAN_EVENTS,
)
DIMENSIONS = ("overworld", "nether", "the_end")
BEACON_OPS = ("on", "off")
GATE_OPS = ("planted", "opened", "aimed", "dormant", "collapsed")
SCAN_OPS = ("set", "found", "none", "stop")
# The block ids one scan looks for (an ore and its twins), as the pack's own parser
# allows them; a longer list was not the pack's.
SCAN_IDS_MAX = 8
_BLOCK_ID = re.compile(r"(?:[a-z0-9_]{1,32}:)?[a-z0-9_.]{1,64}")
PLAYER_MAX = 32
# Bedrock's world border: a block coordinate is never further out.
COORD_MAX = 30_000_000
MARKER_TEXT_MAX = 40
# A snapshot longer than this is cut and marked, so the api patches instead of replacing.
SNAPSHOT_MAX = 256
# A `/jb:dave` question as the pack cuts it (§M5); anything longer was not the pack's.
QUESTION_MAX = 256
# The asker's Old Maker unlocks (§M19), as the pack names them; the backend keeps only
# the ones it knows, so this just bounds what a line can carry.
_KNOWN = re.compile(r"[a-z_]{1,32}")
# The asker's script `player.id` (§M4e), the number a pet's `OwnerNew` holds: accepted
# only as a decimal string, so nothing else rides in on it.
_PID = re.compile(r"-?\d{1,20}")
KNOWN_MAX = 16
_VERSION = re.compile(_BDS + r"Version:? ([0-9][0-9.]*[0-9])")
_STARTED = re.compile(_BDS + r"Server started\.\s*")
# `save query` prints this line, then the file list on the next line.
SAVE_READY_TEXT = "Data saved. Files are now ready to be copied."
_SAVE_READY = re.compile(_BDS + re.escape(SAVE_READY_TEXT) + r"\s*")
_SAVE_FILE = re.compile(r"\s*([^:,][^:]*?):(\d+)\s*$")

# The console is the owner's tool, not a player's; these are refused because each has
# a route of its own that does it safely. `stop` is the supervisor's lifecycle (a
# console stop would leave the container's restart policy to bring it straight back)
# and `save …` is the snapshot's hold/query/resume, which a stray `save hold` with no
# matching resume would leave the world unable to autosave.
REFUSED_COMMANDS = frozenset({"stop", "save"})


class ConsoleError(Exception):
    pass


def refusal(command: str) -> str | None:
    """Why a console command may not be sent, or None if it may."""
    if not command.strip():
        return "empty command"
    if any(c in command for c in "\r\n\x00"):
        return "one command per call (no line breaks)"
    verb = command.strip().lstrip("/").split()[0].lower()
    if verb in REFUSED_COMMANDS:
        return f"`{verb}` is refused on the console; use its own route"
    return None


@dataclass
class Line:
    seq: int
    at: float  # wall clock, for the log view
    mono: float  # monotonic, for the reply quiet window
    text: str


@dataclass
class Bds:
    """One BDS child process and the parsed view of its console.

    `spawn` is injectable so tests drive a fake server script instead of Mojang's
    binary."""

    server_dir: Path
    spawn: Callable[[Path], subprocess.Popen[str]] | None = None
    state: str = "stopped"
    version: str = ""
    # gamertag -> {"xuid", "joined_at"}; joined_at is what the Ops card's session timer
    # counts from.
    players: dict[str, dict[str, Any]] = field(default_factory=dict)
    started_at: float | None = None
    exit_code: int | None = None
    _proc: subprocess.Popen[str] | None = None
    _lines: collections.deque[Line] = field(
        default_factory=lambda: collections.deque(maxlen=LOG_LINES)
    )
    _seq: int = 0
    _cv: threading.Condition = field(default_factory=threading.Condition)
    _cmd_lock: threading.Lock = field(default_factory=threading.Lock)
    _events: collections.deque[dict[str, Any]] = field(
        default_factory=lambda: collections.deque(maxlen=EVENTS_KEPT)
    )
    _event_id: int = 0
    # The loaded world's folder, stamped on every event so the api files each one under
    # the world it happened in. The wrapper sets it before each start.
    world: str = "world"
    # Told each asker's (world, gamertag, player id) as a `/dave` reports it (§M4e).
    on_player_id: Callable[[str, str, str], None] | None = None
    # Bumped on every start: the output reader of an earlier process must not write
    # "stopped" over the state of the process that replaced it (a fast restart).
    _gen: int = 0
    _reader: threading.Thread | None = None
    # The verbs the wrapper issued to the bot and their answers (§B1a).
    bot: botverbs.BotResults = field(default_factory=botverbs.BotResults)

    def _default_spawn(self, server_dir: Path) -> subprocess.Popen[str]:
        return subprocess.Popen(
            ["./bedrock_server"],
            cwd=server_dir,
            env={**os.environ, "LD_LIBRARY_PATH": "."},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

    def start(self) -> None:
        with self._cv:
            if self._proc is not None and self._proc.poll() is None:
                return
            self.players.clear()
            self.exit_code = None
            self.version = ""  # re-read from the banner: an update changes it
            self.state = "starting"
            self._gen += 1
            gen = self._gen
            spawn = self.spawn or self._default_spawn
            self._proc = spawn(self.server_dir)
            self.started_at = time.time()
            proc = self._proc
        self._reader = threading.Thread(
            target=self._pump, args=(proc, gen), daemon=True
        )
        self._reader.start()

    def _pump(self, proc: subprocess.Popen[str], gen: int) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            self._record(raw.rstrip("\n"))
        code = proc.wait()
        with self._cv:
            if gen != self._gen:
                return  # a newer process owns the state now
            # A stopping server logs no disconnects, so the sessions it ends are closed
            # here — otherwise play time would run on through the downtime.
            for name, p in self.players.items():
                self._event("leave", name, p["xuid"])
            self._event("server_stop", "", "")
            self.exit_code = code
            self.state = "stopped"
            self.players.clear()
            self._cv.notify_all()

    def _record(self, text: str) -> None:
        if m := _VIEW_LINE.match(text):
            self.bot.offer_view(m.group(1))
            text = f"[jbrain] view part, {len(m.group(1))} chars"
        with self._cv:
            self._seq += 1
            self._lines.append(Line(self._seq, time.time(), time.monotonic(), text))
            if _SCRIPTING.match(text) or "[jbrain] " in text:
                if m := _BOT_LINE.match(text):
                    self.bot.offer(m.group(1))
                elif m := _PACK_LINE.match(text):
                    self._pack_event(m.group(1))
            elif _STARTED.fullmatch(text):
                self.state = "running"
                self._event("server_start", "", "")
                # A simulated player never outlives its server: the body on record is
                # gone, and listing it would show a bot that isn't there.
                self.bot.lost("the server restarted")
            elif not self.version and (m := _VERSION.match(text)):
                self.version = m.group(1)
            elif m := _CONNECTED.match(text):
                name, xuid = m.group(1).strip(), m.group(2)
                self.players[name] = {"xuid": xuid, "joined_at": time.time()}
                self._event("join", name, xuid)
            elif m := _DISCONNECTED.match(text):
                name = m.group(1).strip()
                gone = self.players.pop(name, None)
                self._event("leave", name, gone["xuid"] if gone else "")
            self._cv.notify_all()
        print(text, flush=True)

    def note_event(self, kind: str, name: str, xuid: str, **extra: Any) -> None:
        """An event from outside the console's own lines: the bot's body coming and
        going, which BDS never writes a `Player connected` line for."""
        with self._cv:
            self._event(kind, name, xuid, **extra)
            self._cv.notify_all()

    def _event(self, kind: str, name: str, xuid: str, **extra: Any) -> None:
        # Caller holds self._cv.
        self._event_id += 1
        self._events.append(
            {
                "id": self._event_id,
                "at": time.time(),
                "kind": kind,
                "name": name,
                "xuid": xuid,
                "world": self.world,
                **extra,
            }
        )

    def _pack_event(self, raw: str) -> None:
        """A death, respawn or `/jb:dave` question from the pack. Its text is
        player-influenced (a name, a question), so only known kinds and plain fields get
        through, each type-checked. The xuid is never the line's: it is the one BDS
        logged when that name connected, so a question is filed under the account that
        is really on the server."""
        try:
            data = json.loads(raw)
        except ValueError:
            return
        if not isinstance(data, dict) or data.get("ev") not in PACK_EVENTS:
            return
        if data["ev"] in MARKER_EVENTS:
            marker = marker_event(data)
            if marker is not None:
                self._event(str(data["ev"]), "", "", **marker)
            return
        if data["ev"] in SCAN_EVENTS:
            scan = scan_event(data)
            if scan is not None:
                self._event(str(data["ev"]), "", "", **scan)
            return
        if data["ev"] == "spawnpoint":
            point = spawnpoint_event(data)
            if point is not None:
                who = point.pop("player")
                seen = self.players.get(who)
                self._event("spawnpoint", who, seen["xuid"] if seen else "", **point)
            return
        name = str(data.get("name", ""))[:32]
        extra: dict[str, Any] = _place(data)
        for key in ("cause", "killer", "phase"):
            if isinstance(data.get(key), str):
                extra[key] = data[key][:64]
        known = self.players.get(name)
        if data["ev"] == "dave":
            text = data.get("text")
            if not isinstance(text, str) or not text.strip() or known is None:
                # An empty question, or one from a name the server never saw connect,
                # has nobody to answer.
                return
            extra["text"] = text[:QUESTION_MAX]
            spawn = data.get("spawn")
            extra["spawn"] = _place(spawn) if isinstance(spawn, dict) else None
            if extra["spawn"] is not None and len(extra["spawn"]) < 4:
                extra["spawn"] = None  # a spawn point is only useful whole
            unlocks = data.get("known")
            extra["known"] = sorted(
                {k for k in unlocks if isinstance(k, str) and _KNOWN.fullmatch(k)}
                if isinstance(unlocks, list)
                else set()
            )[:KNOWN_MAX]
            pid = data.get("pid")
            if isinstance(pid, str) and _PID.fullmatch(pid):
                extra["pid"] = pid
                if self.on_player_id is not None:
                    self.on_player_id(self.world, name, pid)
        self._event(str(data["ev"]), name, known["xuid"] if known else "", **extra)

    def note_world_replaced(self, folder: str) -> None:
        """A reset or import put different terrain in `folder`: the travel log of the
        world that was there describes ground that no longer exists."""
        with self._cv:
            world, self.world = self.world, folder
            self._event("world_replaced", "", "")
            self.world = world

    def events_after(self, after: int) -> list[dict[str, Any]]:
        with self._cv:
            return [dict(e) for e in self._events if e["id"] > after]

    def wait_running(self, timeout_s: float) -> bool:
        """Block until the server logs "Server started." or exits; True if started."""
        deadline = time.monotonic() + timeout_s
        with self._cv:
            while self.state != "running":
                left = deadline - time.monotonic()
                if left <= 0 or (
                    self._proc is not None and self._proc.poll() is not None
                ):
                    return False
                self._cv.wait(timeout=min(left, 1.0))
            return True

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def tail(self, n: int) -> list[Line]:
        with self._cv:
            return list(self._lines)[-n:]

    def _send(self, command: str) -> int:
        """Write one line to the console; return the log seq it was sent after."""
        if not self.running or self._proc is None or self._proc.stdin is None:
            raise ConsoleError("server is not running")
        with self._cv:
            mark = self._seq
        self._proc.stdin.write(command + "\n")
        self._proc.stdin.flush()
        return mark

    def _since(self, mark: int) -> list[Line]:
        return [ln for ln in self._lines if ln.seq > mark]

    def command(
        self, command: str, wait_s: float = 3.0, quiet_s: float = 0.4
    ) -> list[str]:
        """Send a console command and return the lines BDS printed in reply.

        BDS tags nothing with the command that caused it, so a reply is "what arrived
        after the send": up to `wait_s`, ending early once output has started and then
        gone quiet for `quiet_s`. A player joining mid-command can interleave a line;
        one command at a time (the lock) keeps replies from each other."""
        reason = refusal(command)
        if reason:
            raise ConsoleError(reason)
        with self._cmd_lock:
            return self._collect(self._send(command.strip()), wait_s, quiet_s)

    def _collect(self, mark: int, wait_s: float, quiet_s: float) -> list[str]:
        deadline = time.monotonic() + wait_s
        with self._cv:
            while True:
                got = self._since(mark)
                now = time.monotonic()
                if now >= deadline:
                    break
                if got and now - got[-1].mono >= quiet_s:
                    break
                self._cv.wait(timeout=min(quiet_s, deadline - now))
            return [ln.text for ln in self._since(mark)]

    def _wait_for(self, mark: int, pred: Callable[[str], bool], wait_s: float) -> int:
        """Block until a console line after `mark` matches; return its seq."""
        deadline = time.monotonic() + wait_s
        with self._cv:
            while True:
                for ln in self._since(mark):
                    if pred(ln.text):
                        return ln.seq
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ConsoleError("timed out waiting for the server")
                self._cv.wait(timeout=left)

    def snapshot(
        self, world_dir: Path, wait_s: float = 60.0
    ) -> tuple[bytes, list[str]]:
        """A consistent `.mcworld` of the running world, players left connected.

        `save hold` pauses autosave; `save query` reports, once the files are flushed,
        every file and the LENGTH that is valid — LevelDB keeps appending past it, so
        each file is copied then truncated to that length. `save resume` always runs,
        even on failure, or the world stops saving until the next restart."""
        with self._cmd_lock:
            self._send("save hold")
            try:
                files = self._query_files(wait_s)
                data = _mcworld(world_dir, files)
            finally:
                self._send("save resume")
        return data, [f"{name}:{length}" for name, length in files]

    def flush(self, wait_s: float = 10.0) -> None:
        """Have the running world written out to its files, players left connected:
        the snapshot's hold/query/resume with nothing copied, so a read of the files
        straight after sees what's in the chests now (§M23). Raises ConsoleError when the
        server doesn't confirm in time; `save resume` is sent either way."""
        with self._cmd_lock:
            self._send("save hold")
            try:
                self._query_files(wait_s)
            finally:
                with contextlib.suppress(ConsoleError, OSError):
                    self._send("save resume")

    def _query_files(self, wait_s: float) -> list[tuple[str, int]]:
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            mark = self._send("save query")
            try:
                ready = self._wait_for(mark, is_save_ready, 2.0)
                listing = self._wait_for(ready, _is_file_list, 5.0)
            except ConsoleError:
                continue  # "not ready yet" — ask again
            with self._cv:
                text = next(ln.text for ln in self._lines if ln.seq == listing)
            return parse_file_list(text)
        raise ConsoleError("save query never reported the files ready")

    def stop(self, wait_s: float = 45.0) -> None:
        """Graceful stop: `stop` on the console, then a kill if it never exits."""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        self.state = "stopping"
        try:
            self._send("stop")
            proc.wait(timeout=wait_s)
        except (ConsoleError, OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait(timeout=10)
        # The reader writes the closing leave/server_stop events after the exit; let it
        # finish before anyone starts the next process.
        if self._reader is not None:
            self._reader.join(timeout=10)


def _place(data: dict[str, Any]) -> dict[str, Any]:
    """The x/y/z numbers and dimension name in a pack line, type-checked."""
    out: dict[str, Any] = {}
    for key in ("x", "y", "z"):
        value = data.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = float(value)
    if isinstance(data.get("dim"), str):
        out["dim"] = data["dim"][:64]
    return out


def is_save_ready(text: str) -> bool:
    """BDS's own `save query` "files ready" line, not a pack line quoting it."""
    return _SAVE_READY.fullmatch(text) is not None


def _coord(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return max(-COORD_MAX, min(int(value), COORD_MAX))


def _text(value: Any) -> str:
    return value[:MARKER_TEXT_MAX] if isinstance(value, str) else ""


def _spot(data: Any) -> dict[str, Any] | None:
    """A whole block position in a known dimension, or None."""
    if not isinstance(data, dict) or data.get("dim") not in DIMENSIONS:
        return None
    xyz = {k: _coord(data.get(k)) for k in ("x", "y", "z")}
    if any(v is None for v in xyz.values()):
        return None
    return {"dim": data["dim"], **xyz}


def _beacon(data: Any) -> dict[str, Any] | None:
    spot = _spot(data)
    return None if spot is None else {**spot, "by": _text(data.get("by"))}


def _gate(data: Any) -> dict[str, Any] | None:
    spot = _spot(data)
    gid = data.get("id") if isinstance(data, dict) else None
    if spot is None or isinstance(gid, bool) or not isinstance(gid, int) or gid < 1:
        return None
    if data.get("axis") not in ("x", "z"):
        return None
    raw = data.get("target")
    target = _spot(raw)
    if target is not None and isinstance(raw, dict):
        place = _text(raw.get("place")).strip()
        target = {"place": place, **target} if place else None
    return {
        "id": min(gid, 2**31 - 1),
        **spot,
        "axis": data["axis"],
        "planter": _text(data.get("planter")),
        "target": target,
    }


def marker_event(data: dict[str, Any]) -> dict[str, Any] | None:
    """A beacon or gate line's fields, every one type-checked and clamped, or None when
    the line can't be one. The names in it (who placed, planted or broke; a place's name)
    are gamertags and player-chosen words, so they are cut short and passed as text; the
    api matches them to the roster itself."""
    ev = data.get("ev")
    if ev in ("beacons", "gates"):
        items = data.get("all")
        if not isinstance(items, list):
            return None
        check = _beacon if ev == "beacons" else _gate
        good = [m for m in (check(i) for i in items[:SNAPSHOT_MAX]) if m is not None]
        return {"all": good, "truncated": len(items) > SNAPSHOT_MAX}
    op = data.get("op")
    if ev == "beacon" and op in BEACON_OPS:
        got = _beacon(data)
    elif ev == "gate" and op in GATE_OPS:
        got = _gate(data)
        if got is not None:
            got["by"] = _text(data.get("by"))
    else:
        return None
    return None if got is None else {"op": op, **got}


def _scan_who(data: Any) -> dict[str, Any] | None:
    """A scan's player and what it scans for: the gamertag cut short, the label cut to
    the marker limit, and only the ids shaped like block ids, at most SCAN_IDS_MAX."""
    if not isinstance(data, dict):
        return None
    player = data.get("player")
    if not isinstance(player, str) or not player.strip():
        return None
    ids = data.get("ids")
    good = (
        [i for i in ids if isinstance(i, str) and _BLOCK_ID.fullmatch(i)]
        if isinstance(ids, list)
        else []
    )
    return {
        "player": player.strip()[:PLAYER_MAX],
        "label": _text(data.get("label")),
        "ids": good[:SCAN_IDS_MAX],
    }


def scan_event(data: dict[str, Any]) -> dict[str, Any] | None:
    """A scan line's fields, type-checked and clamped, or None when the line can't be
    one. The player is a gamertag the pack heard (or Dave named), passed as text; the api
    matches it to the roster itself. A `found` without a whole block in a known
    dimension isn't one."""
    if data.get("ev") == "scans":
        items = data.get("all")
        if not isinstance(items, list):
            return None
        kept = (_scan_who(i) for i in items[:SNAPSHOT_MAX])
        good = [s for s in kept if s is not None]
        return {"all": good, "truncated": len(items) > SNAPSHOT_MAX}
    op = data.get("op")
    who = _scan_who(data)
    if op not in SCAN_OPS or who is None:
        return None
    if op == "stop":
        return {"op": op, "player": who["player"]}
    if op == "found":
        spot = _spot(data)
        return None if spot is None else {"op": op, **who, **spot}
    return {"op": op, **who}


def spawnpoint_event(data: dict[str, Any]) -> dict[str, Any] | None:
    """A spawn point line's fields, type-checked and clamped, or None when the line can't
    be one: the player a gamertag cut short, the kind from its list (as `spawn`: an
    event's `kind` is its own), and a whole block in a known dimension unless the kind is
    `none`, which carries no place."""
    player = data.get("player")
    kind = data.get("kind")
    if not isinstance(player, str) or not player.strip() or kind not in SPAWN_KINDS:
        return None
    who = player.strip()[:PLAYER_MAX]
    if kind == "none":
        return {"player": who, "spawn": kind}
    spot = _spot(data)
    return None if spot is None else {"player": who, "spawn": kind, **spot}


def _is_file_list(text: str) -> bool:
    # Log lines open with a bracketed timestamp; the file list is printed bare.
    return not text.startswith("[") and bool(_SAVE_FILE.match(text.split(",")[0]))


def parse_file_list(text: str) -> list[tuple[str, int]]:
    """`world/db/000005.ldb:1234, world/level.dat:5678` -> [(path, length), ...]."""
    out: list[tuple[str, int]] = []
    for part in text.split(","):
        m = _SAVE_FILE.match(part)
        if m:
            out.append((m.group(1).strip(), int(m.group(2))))
    if not out:
        raise ConsoleError(f"unreadable save query file list: {text[:200]}")
    return out


def _mcworld(world_dir: Path, files: Iterable[tuple[str, int]]) -> bytes:
    """Zip the queried files, each cut to its reported length, as a `.mcworld`.

    `save query` names files under the world's folder (`<level-name>/db/…`); a
    `.mcworld` has the world's contents at its root, so that first segment is dropped.
    A path that would escape the world folder is refused rather than followed."""
    root = world_dir.resolve()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, length in files:
            rel = name.split("/", 1)[1] if "/" in name else name
            src = (root / rel).resolve()
            if root not in src.parents:
                raise ConsoleError(f"file outside the world: {name}")
            with open(src, "rb") as fh:
                zf.writestr(rel, fh.read(length))
    return buf.getvalue()
