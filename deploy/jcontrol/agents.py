"""The `jcontrol mcp --remote` processes the sidecar keeps, one per PC JBrain pairs with.

Each is an MCP server on stdio (newline-delimited JSON-RPC) that relays to one PC over
JControl's agent link (ADR-0024). It asks that PC to pair once, when its MCP client says
it has started (`notifications/initialized`), and reports every step on stderr: which PC,
both short fingerprints and colour squares, and how the PC answered. So pairing again is
restarting the process, and what the owner needs to know is in its stderr lines, kept here
for the api to show.

A tool call opens its own link inside the process, so one long-lived process per PC
serves every call. The sidecar passes on only the tools in `allowed` (the api's own list
is the first gate; this is the second): the four that look and the seven that act, minus
the arguments `refused` names. Whether Jerv may act at all is the owner's Settings switch,
which the api holds; the sidecar's job is the hard floor under it.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import IO, Any

AGENT_NAME = "JBrain"
PROTOCOL_VERSION = "2025-06-18"
LOOK_TOOLS = frozenset(
    {"list_pcs", "list_monitors", "list_windows", "screenshot", "screenshot_window"}
)
# The acting tools the api may pass once the owner sets read and write. Never `send_file`
# (it reads files here), never a clipboard image, never the security screen or Task
# Manager. Windows-key combinations are the api's to gate: it puts them to the owner.
# focus_window (JControl 0.1.6) is an act on its side too: it needs the PC's Mouse switch.
ACT_TOOLS = frozenset(
    {
        "mouse_move", "mouse_click", "mouse_drag", "scroll", "key_press", "type_text",
        "set_clipboard", "focus_window",
    }
)
_KEYS_DENIED = (
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"ctrl", "shift", "esc"}),
)
# Every alias JControl's key parser takes for these (crates/jc-mcp/src/keys.rs).
_KEY_ALIASES = {
    "control": "ctrl", "lctrl": "ctrl", "rctrl": "ctrl",
    "lshift": "shift", "rshift": "shift",
    "option": "alt", "lalt": "alt", "ralt": "alt", "altgr": "alt",
    "windows": "win", "super": "win", "meta": "win", "cmd": "win", "command": "win",
    "rwin": "win",
    "escape": "esc",
    "del": "delete",
}
LOG_LINES = 60
INIT_TIMEOUT_S = 20.0
CALL_TIMEOUT_S = 90.0
LIST_TIMEOUT_S = 30.0
# A PC name is shown on the PC's This PC page; JControl caps its own at 63 characters.
MAX_PC_CHARS = 63
# One process per PC served; the owner has a handful, and each is ~10 MB of RAM.
MAX_PCS = 8

Spawn = Callable[[list[str], dict[str, str]], "Child"]


class AgentError(RuntimeError):
    """The process isn't running, didn't answer in time, or refused the request."""


class Child:
    """A started process: what `Agent` needs of `subprocess.Popen`, so tests can fake it."""

    def __init__(self, argv: list[str], env: dict[str, str]) -> None:
        self._p = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )

    @property
    def stdin(self) -> IO[bytes]:
        assert self._p.stdin is not None
        return self._p.stdin

    @property
    def stdout(self) -> IO[bytes]:
        assert self._p.stdout is not None
        return self._p.stdout

    @property
    def stderr(self) -> IO[bytes]:
        assert self._p.stderr is not None
        return self._p.stderr

    def poll(self) -> int | None:
        return self._p.poll()

    def stop(self) -> None:
        self._p.terminate()
        try:
            self._p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._p.kill()


def refused(tool: str, arguments: dict[str, Any]) -> str | None:
    """Why the sidecar won't pass these arguments on, whatever the api allowed."""
    if tool == "key_press":
        names = {k.strip().lower() for k in str(arguments.get("keys", "")).split("+")}
        names = {_KEY_ALIASES.get(n, n) for n in names}
        if any(denied <= names for denied in _KEYS_DENIED):
            return "that key combination is never pressed from JBrain"
    if tool == "set_clipboard" and arguments.get("image_png_base64") is not None:
        return "JBrain puts text on the clipboard, not images"
    return None


def valid_pc(name: Any) -> str | None:
    """A PC name as JBrain may pass it on a command line: printable, at most 63 chars."""
    if not isinstance(name, str):
        return None
    cleaned = name.strip()
    if not cleaned or len(cleaned) > MAX_PC_CHARS or cleaned.startswith("-"):
        return None
    if any(not c.isprintable() for c in cleaned):
        return None
    return cleaned


def pin_file(key_dir: Path, pc: str) -> Path:
    """Where JControl's headless build keeps its record of a paired PC (identity, tag secret,
    last address): crates/jcontrol/src/remote/pins.rs `account` and keys.rs `file_for`."""
    account = f"pinned-pc:{pc.strip().lower()}"
    readable = "".join(c if c.isascii() and c.isalnum() else "-" for c in account)[:48]
    short = hashlib.sha256(account.encode()).hexdigest()[:8]
    return key_dir / f"{readable}.{short}.key"


def pairing_said(line: str) -> str | None:
    """What one stderr line says of the pairing, if anything."""
    if " is paired with " in line:
        return "paired"
    if "Approve it in JControl's prompt" in line:
        return "waiting"
    if "was declined on" in line:
        return "declined"
    if line.startswith("couldn't ask") or ("protocol" in line.lower() and "update" in line):
        return "failed"
    return None


def pairing_of(lines: Iterable[str]) -> str:
    """Where the pairing stands, from the newest stderr line that says: `paired`,
    `waiting` (the PC shows the prompt), `declined`, `failed` or `unknown`."""
    for line in reversed(list(lines)):
        said = pairing_said(line)
        if said is not None:
            return said
    return "unknown"


class Agent:
    """One `jcontrol mcp --remote <pc>` process and the MCP session with it."""

    def __init__(self, binary: Path, pc: str, key_dir: Path, spawn: Spawn = Child) -> None:
        self.pc = pc
        self.binary = binary
        self.log: deque[tuple[float, str]] = deque(maxlen=LOG_LINES)
        self._lock = threading.Lock()
        # Writes have their own lock: a child slow to drain stdin must not stop the reader
        # from delivering replies, which needs `_lock`.
        self._write_lock = threading.Lock()
        # Sticky, set as each line arrives: the log keeps only the newest lines, and the
        # "is paired with" line must not scroll out of it after a few calls.
        self.pairing = "unknown"
        self._pending: dict[int, tuple[threading.Event, list[dict[str, Any]]]] = {}
        self._next = 1
        self.exit_code: int | None = None
        env = {"JCONTROL_KEY_DIR": str(key_dir), "HOME": str(key_dir.parent), "PATH": "/usr/bin:/bin"}
        argv = [str(binary), "mcp", "--remote", pc, "--name", AGENT_NAME]
        self._child = spawn(argv, env)
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _note(self, line: str) -> None:
        self.log.append((time.time(), line))

    def _read_err(self) -> None:
        for raw in self._child.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                line = line.removeprefix("jcontrol mcp: ")
                self.pairing = pairing_said(line) or self.pairing
                self._note(line)

    def _read_out(self) -> None:
        for raw in self._child.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(message, dict) or not isinstance(message.get("id"), int):
                continue
            with self._lock:
                waiting = self._pending.pop(message["id"], None)
            if waiting is not None:
                waiting[1].append(message)
                waiting[0].set()
        self.exit_code = self._child.poll()
        self._note(f"the agent process stopped (exit {self.exit_code})")
        with self._lock:
            pending, self._pending = self._pending, {}
        for event, _ in pending.values():
            event.set()

    def _send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, separators=(",", ":")).encode() + b"\n"
        with self._write_lock:
            self._child.stdin.write(line)
            self._child.stdin.flush()

    def request(self, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        if not self.running:
            raise AgentError(f"the agent for {self.pc} isn't running")
        event = threading.Event()
        box: list[dict[str, Any]] = []
        with self._lock:
            rid = self._next
            self._next += 1
            self._pending[rid] = (event, box)
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        except OSError as exc:
            raise AgentError(f"the agent for {self.pc} stopped: {exc}") from exc
        answered = event.wait(timeout)
        if not answered or not box:
            with self._lock:
                self._pending.pop(rid, None)
            if answered:
                raise AgentError(f"the agent for {self.pc} stopped (exit {self.exit_code})")
            raise AgentError(f"the agent for {self.pc} didn't answer {method} in time")
        reply = box[0]
        if "error" in reply:
            error = reply["error"]
            detail = error.get("message") if isinstance(error, dict) else error
            raise AgentError(f"{method} refused: {detail}")
        result = reply.get("result")
        if not isinstance(result, dict):
            raise AgentError(f"{method} came back with no result")
        return result

    def start(self) -> None:
        """The MCP handshake; its `initialized` is what makes the process ask to pair."""
        self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": AGENT_NAME, "version": "1"},
            },
            INIT_TIMEOUT_S,
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool: str, arguments: dict[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
        if tool not in allowed:
            raise AgentError(f"{tool} isn't allowed from JBrain")
        why = refused(tool, arguments)
        if why is not None:
            raise AgentError(why)
        return self.request(
            "tools/call", {"name": tool, "arguments": arguments}, CALL_TIMEOUT_S
        )

    @property
    def running(self) -> bool:
        return self._child.poll() is None

    def stop(self) -> None:
        self._child.stop()

    def state(self) -> dict[str, Any]:
        return {
            "pc": self.pc,
            "running": self.running,
            "exit_code": None if self.running else self._child.poll(),
            "pairing": self.pairing,
            "log": [{"at": at, "line": line} for at, line in self.log],
        }


class Agents:
    """Every PC JBrain serves, kept in `targets.json` so a restart serves them again."""

    def __init__(
        self,
        data: Path,
        binary: Callable[[], Path | None],
        spawn: Spawn = Child,
        allowed: frozenset[str] = LOOK_TOOLS | ACT_TOOLS,
    ) -> None:
        self.data = data
        self.key_dir = data / "keys"
        self._binary = binary
        self._spawn = spawn
        self.allowed = allowed
        # `_lock` guards the dict alone, held for moments, so `state` and `call` never wait
        # on a start; `_ops` serialises the slow changes (stop, spawn, the 20 s handshake).
        self._lock = threading.Lock()
        self._ops = threading.Lock()
        self._agents: dict[str, Agent] = {}

    @property
    def _targets_file(self) -> Path:
        return self.data / "targets.json"

    def targets(self) -> list[str]:
        try:
            names = json.loads(self._targets_file.read_text())
        except (OSError, ValueError):
            return []
        if not isinstance(names, list):
            return []
        return [n for n in (valid_pc(x) for x in names) if n]

    def _save(self, names: list[str]) -> None:
        self.data.mkdir(parents=True, exist_ok=True)
        tmp = self._targets_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(set(names))))
        tmp.replace(self._targets_file)

    def ensure_key_dir(self) -> None:
        # JControl refuses to start unless its key folder is 0700 (and each key 0600).
        self.key_dir.mkdir(parents=True, exist_ok=True)
        self.key_dir.chmod(0o700)

    def _launch(self, pc: str) -> Agent:
        binary = self._binary()
        if binary is None:
            raise AgentError("JControl's headless build isn't installed yet")
        try:
            self.ensure_key_dir()
            agent = Agent(binary, pc, self.key_dir, self._spawn)
        except OSError as exc:
            # Not executable, the wrong build, a full disk: said, never a dead thread.
            raise AgentError(f"couldn't start JControl's agent for {pc}: {exc}") from exc
        try:
            agent.start()
        except AgentError as exc:
            agent.log.append((time.time(), f"couldn't start the MCP session: {exc}"))
        # Listed only once the handshake is done, so no call reaches an uninitialised one.
        with self._lock:
            self._agents[pc] = agent
        return agent

    def pair(self, pc: str) -> dict[str, Any]:
        """Serve `pc`, asking it to pair: a fresh process, since the ask is made at start."""
        with self._ops:
            names = self.targets()
            if pc not in names and len(names) >= MAX_PCS:
                raise AgentError(f"JBrain already serves {MAX_PCS} PCs; forget one first")
            with self._lock:
                old = self._agents.pop(pc, None)
            if old is not None:
                old.stop()
            agent = self._launch(pc)
            self._save([*names, pc])
        return agent.state()

    def forget(self, pc: str) -> bool:
        with self._ops:
            with self._lock:
                agent = self._agents.pop(pc, None)
            if agent is not None:
                agent.stop()
            names = self.targets()
            self._save([n for n in names if n != pc])
            # JControl's own record goes too. Kept, it pins the PC as it was: a PC whose
            # identity or tag secret changed is then only ever looked for at its old address
            # and old tags, never by its offer to pair, so pairing it again can't succeed.
            pin = pin_file(self.key_dir, pc)
            known = pin.exists()
            pin.unlink(missing_ok=True)
            return agent is not None or pc in names or known

    def resume(self) -> None:
        """Serve every saved PC whose process isn't running (start-up, a new binary)."""
        with self._ops:
            self._resume()

    def _resume(self) -> None:
        for pc in self.targets():
            with self._lock:
                agent = self._agents.get(pc)
            if agent is None or not agent.running:
                try:
                    self._launch(pc)
                except AgentError:
                    return

    def restart_all(self) -> None:
        with self._ops:
            with self._lock:
                agents, self._agents = list(self._agents.values()), {}
            for agent in agents:
                agent.stop()
            self._resume()

    def call(self, pc: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            agent = self._agents.get(pc)
        if agent is None:
            raise AgentError(f"JBrain doesn't serve a PC named {pc!r}; pair with it first")
        return agent.call(tool, arguments, self.allowed)

    def state(self) -> list[dict[str, Any]]:
        with self._lock:
            agents = dict(self._agents)
        return [
            agents[pc].state()
            if pc in agents
            else {"pc": pc, "running": False, "exit_code": None, "pairing": "unknown", "log": []}
            for pc in self.targets()
        ]


def parse_list(text: str) -> list[dict[str, Any]]:
    """`jcontrol mcp --remote --list`'s lines: name, fingerprint and squares, addresses."""
    found = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        name, shown, addresses = (p.strip() for p in parts)
        fingerprint, _, squares = shown.removeprefix("fingerprint ").partition(", squares ")
        found.append(
            {
                "name": name,
                "fingerprint": fingerprint.strip(),
                "squares": [s.strip() for s in squares.split(",") if s.strip()],
                "addresses": addresses.split(),
            }
        )
    return found


def discover(binary: Path, key_dir: Path, timeout: float = LIST_TIMEOUT_S) -> dict[str, Any]:
    """The PCs offering to pair right now, and JControl's own words when there are none."""
    try:
        done = subprocess.run(
            [str(binary), "mcp", "--remote", "--list"],
            capture_output=True,
            timeout=timeout,
            env={
                "JCONTROL_KEY_DIR": str(key_dir),
                "HOME": str(key_dir.parent),
                "PATH": "/usr/bin:/bin",
            },
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AgentError(f"couldn't list the PCs offering to pair: {exc}") from exc
    text = done.stderr.decode("utf-8", "replace").strip()
    return {"pcs": parse_list(text), "said": text[:2000]}
