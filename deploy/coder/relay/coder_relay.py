#!/usr/bin/env python3
"""coder-relay: the sandbox side of a Coder session (docs/plans/CODER_SESSIONS_PLAN.md
§3 step 6, §5 C2).

It listens on port 7000 inside the sandbox, where only the session's own gateway can
reach it. The gateway is the only place a session secret is checked; the relay runs as
the same user as model-written code, so it trusts nothing and holds nothing worth
stealing. What it does hold is shape: the one command it will run is the create-time
`git clone`, argv fixed except for a validated branch and https URL, so the api's
control path cannot be grown into a remote shell by a malformed request — the shell is
`/pty`, which is the owner's terminal and exists on purpose.

Endpoints: `POST /cmd` (the clone, or `git init` for a session with no repo), `GET /pty`
(a WebSocket onto `bash -l` on a pty), `GET /health` (C2); `GET /relay` (the ACP bridge) and `/preview/<port>/...` (C3);
`POST /upload` (a file the owner attached in the chat, written under `~/uploads`).

The ACP bridge keeps one long-lived `opencode acp` child whatever the api does: every
line it writes is numbered and kept in a replay buffer (the last 128 MiB, more than
twice a turn's 48 MiB raw cap), so an api that restarts mid-turn reconnects and replays
the whole turn from the sequence it started at. Lines over 8 MiB (an ACP diff carries
whole files, far past asyncio's 64 KiB default) are dropped and marked. One `/relay`
client at a time: a new one replaces the old, which is how a restarted api takes over
from a socket the old process left half-open. The agent is started on a loopback port the
relay picks, and the relay's `SubagentTap` reads its event stream for the `task` calls'
child sessions, which OpenCode's ACP never forwards (`_jbrain/subagent` notifications).

In a desktop session (`CODER_DESKTOP=1`, C6b) the relay also keeps the desktop launcher
running, hands the agent the config overlay that adds the desktop's MCP server, and serves
`GET /vnc`: a WebSocket onto the desktop's loopback VNC port, byte for byte, for the
owner's viewer, and `POST /desktop`: one of the desktop MCP server's tools, run for the api
(Jerv's `desktop` tool, docs/plans/JERV_DESKTOP_PLAN.md D1) by starting `coder-desktop-mcp`
for that one call, so every argument meets the validation the Coder agent's own calls meet.
Without the desktop both are a 404.

Standard library only: the sandbox image carries no pip packages, so the WebSocket
server framing (RFC 6455) is implemented here, minimal and with a 1 MiB message cap.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import termios
import threading
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger("coder-relay")

PORT = 7000
HOME = "/home/coder"
WORK_DIR = "/home/coder/work"
PROXY = "http://gw:3128"

HEAD_LIMIT = 16 * 1024
BODY_LIMIT = 16 * 1024
# A file the owner attaches in the chat: the api caps it at the same size, and the
# gateway holds at most one such body per session in memory.
UPLOAD_LIMIT = 25 * 1024 * 1024
UPLOAD_DIR = "uploads"
UPLOAD_NAME_HEADER = "x-upload-name"
MAX_UPLOAD_NAME = 120
_UPLOAD_UNSAFE = re.compile(r"[^A-Za-z0-9._ ()+-]")
HEAD_TIMEOUT_S = 30.0
TAIL_BYTES = 16 * 1024
MAX_TIMEOUT_S = 900
FRAME_CAP = 1024 * 1024
READ_CHUNK = 64 * 1024
# The last of the agent's stderr carried on its exit event, and how long the exit waits
# for that stream to close.
ERR_TAIL_BYTES = 2048
ERR_DRAIN_S = 1.0
MAX_WINSIZE = 1000
HUP_GRACE_S = 2.0

# The ACP bridge. A relay frame is 8 bytes of sequence, 1 of kind, then the line.
ACP_LINE_LIMIT = 8 * 1024 * 1024
REPLAY_BYTES = 128 * 1024 * 1024
RELAY_FRAME_CAP = ACP_LINE_LIMIT + 16
KIND_AGENT, KIND_RELAY = 0, 1
FIRST_MESSAGE_TIMEOUT_S = 30.0
# The preview proxy: the dev servers' port pool (as jcode's), a request body cap, and
# the same per-response cap the gateway holds.
PREVIEW_PORTS = range(5173, 5200)
# The optional desktop (C6b): its launcher, kept running beside the relay, and the
# OpenCode config overlay that adds its MCP server, handed to the agent as
# OPENCODE_CONFIG_CONTENT (merged over the image's config and a repo's own).
DESKTOP_ARGV = ("/usr/local/bin/coder-desktop",)
DESKTOP_CONFIG = "/opt/coder/opencode-desktop.json"
DESKTOP_CONFIG_CAP = 16 * 1024
# The window OpenCode compacts against, from CODER_CONTEXT (the jcode slot's cap, which
# the supervisor sets): the image's config names a fixed 64k, which compacted a session
# every ~32k tokens on a slot that holds far more. Bounded as the supervisor bounds it.
CONTEXT_RANGE = range(4096, (1 << 20) + 1)
# The image config's output limit, kept to a quarter of a small window: OpenCode compacts
# once a prompt passes the window less the output, so 32k of a 32k window is every step.
CONTEXT_OUTPUT = 32768
# Checked as the supervisor checks it before it is a key in the agent's config.
MODEL_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# A launcher that ran this long before it died starts its backoff again.
DESKTOP_STABLE_S = 60.0
DESKTOP_BACKOFF_S = (2.0, 5.0, 15.0, 30.0, 60.0)
# Past the launcher's own shutdown (half a second to notice, five for its children).
DESKTOP_STOP_S = 10.0
# `POST /desktop`: the desktop MCP server, started for one call; the tools it serves
# (checked here too, so a typo is a 400 rather than an MCP error); how long a call may
# take; and the most its answer may be (a screenshot is at most 2 MiB of PNG, by the
# server's own cap, then base64 and JSON).
DESKTOP_MCP_ARGV = ("/usr/local/bin/coder-desktop-mcp",)
DESKTOP_TOOLS = frozenset({"screenshot", "click", "drag", "scroll", "type", "key"})
DESKTOP_CALL_S = 30.0
DESKTOP_ANSWER_LIMIT = 4 * 1024 * 1024
# x11vnc's port, bound to the sandbox's loopback by the launcher (coder_desktop.py).
VNC_ADDR = ("127.0.0.1", 5900)
VNC_CONNECT_TIMEOUT_S = 10.0
PREVIEW_BODY = 1024 * 1024
PREVIEW_RESPONSE_CAP = 32 * 1024 * 1024
PREVIEW_CONNECT_TIMEOUT_S = 10.0
_PREVIEW = re.compile(r"/preview/([0-9]{4})(/[\x21-\x7e]*)?")
_PREVIEW_METHODS = frozenset({"GET", "HEAD", "POST"})
_HOP_BY_HOP = frozenset(
    {
        "host",
        "connection",
        "keep-alive",
        "content-length",
        "transfer-encoding",
        "te",
        "trailer",
        "upgrade",
        "proxy-connection",
        "expect",
    }
)

_BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,200}")
_URL_CHARS = re.compile(r"[\x21-\x7e]{1,2048}")
_WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

REASONS = {
    101: "Switching Protocols",
    200: "OK",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    413: "Content Too Large",
    500: "Internal Server Error",
    502: "Bad Gateway",
    504: "Gateway Timeout",
    507: "Insufficient Storage",
}

OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


@dataclasses.dataclass(frozen=True)
class Config:
    host: str = "0.0.0.0"
    port: int = PORT
    home: str = HOME
    work_dir: str = WORK_DIR
    proxy: str = PROXY
    git: str = "/usr/bin/git"
    shell: tuple[str, ...] = ("bash", "-l")
    opencode_deps: str = "/opt/coder/opencode-deps"
    acp: tuple[str, ...] = ("opencode", "acp")
    replay_bytes: int = REPLAY_BYTES
    line_limit: int = ACP_LINE_LIMIT
    preview_hosts: tuple[str, ...] = ("127.0.0.1", "::1")
    # Empty without the desktop; `main` sets both from CODER_DESKTOP.
    desktop: tuple[str, ...] = ()
    desktop_config: str = DESKTOP_CONFIG
    desktop_mcp: tuple[str, ...] = DESKTOP_MCP_ARGV
    # The session model and its window for OpenCode; no window keeps the image config's.
    model: str = ""
    context: int | None = None
    apt_restore: str = "/usr/local/bin/coder-apt-restore"
    # Off in tests that fake the agent; `main` turns it on: the agent then serves its
    # HTTP API on a loopback port the relay picks, and `SubagentTap` reads its events.
    subagent_tap: bool = False


class HttpError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class WsClose(Exception):
    """The peer broke the protocol or the cap; `code` is the close status to send."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def valid_https_url(url: str) -> bool:
    if not _URL_CHARS.fullmatch(url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    # Credentials or a query in the URL would be the clone's only way to carry anything
    # but a public repo address; `@` in the host is how userinfo hides.
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and "@" not in parts.netloc
        and "?" not in url
        and "#" not in url
        and port != 0
    )


def validate_cmd(body: object, config: Config) -> tuple[list[str], str, int]:
    """The C2 command surface: exactly the create-time clone, or for a session with no
    repo the create-time `git init` of an empty work dir -> (argv, cwd, timeout)."""
    if not isinstance(body, dict):
        raise HttpError(400, "body must be an object")
    extra = set(body) - {"argv", "cwd", "timeout_s"}
    if extra:
        raise HttpError(400, f"unknown field {sorted(extra)[0]}")
    argv = body.get("argv")
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise HttpError(400, "argv must be a list of strings")
    if len(argv) == 6 and argv[:4] == ["git", "init", "-q", "-b"]:
        branch, dest = argv[4], argv[5]
    elif len(argv) == 8 and argv[:5] == ["git", "clone", "--depth", "50", "--branch"]:
        branch, url, dest = argv[5], argv[6], argv[7]
        if not valid_https_url(url):
            raise HttpError(400, "bad repo url")
    else:
        raise HttpError(400, "argv is not the clone or init command")
    if not _BRANCH.fullmatch(branch) or branch.startswith("-"):
        raise HttpError(400, "bad branch")
    if dest != config.work_dir:
        raise HttpError(400, "bad destination")
    cwd = body.get("cwd", config.home)
    if cwd not in (config.home, config.work_dir):
        raise HttpError(400, "bad cwd")
    timeout = body.get("timeout_s", MAX_TIMEOUT_S)
    if type(timeout) is not int or not 1 <= timeout <= MAX_TIMEOUT_S:
        raise HttpError(400, "bad timeout_s")
    return [config.git, *argv[1:]], cwd, timeout


def clone_env(config: Config, base: Mapping[str, str]) -> dict[str, str]:
    env = {k: v for k, v in base.items() if not k.startswith("GIT_")}
    # The session disk is writable by model code, so its ~/.gitconfig (an insteadOf, a
    # credential helper) must not steer the clone; https is the only transport allowed.
    env.update(
        HOME=config.home,
        HTTPS_PROXY=config.proxy,
        https_proxy=config.proxy,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
    )
    return env


async def _tail(stream: asyncio.StreamReader) -> str:
    kept = bytearray()
    while chunk := await stream.read(READ_CHUNK):
        kept += chunk
        del kept[:-TAIL_BYTES]
    return kept.decode("utf-8", "replace")


def validate_desktop(body: object) -> tuple[str, dict[str, Any]]:
    """A desktop call's tool and arguments; what the arguments may hold is the MCP
    server's to check."""
    if not isinstance(body, dict):
        raise HttpError(400, "body must be an object")
    extra = set(body) - {"tool", "arguments"}
    if extra:
        raise HttpError(400, f"unknown field {sorted(extra)[0]}")
    tool = body.get("tool")
    if not isinstance(tool, str) or tool not in DESKTOP_TOOLS:
        raise HttpError(400, "tool must be one of " + ", ".join(sorted(DESKTOP_TOOLS)))
    arguments = body.get("arguments", {})
    if not isinstance(arguments, dict):
        raise HttpError(400, "arguments must be an object")
    return tool, arguments


def _rpc(msg_id: int | None, method: str, params: dict[str, Any]) -> bytes:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
    if msg_id is not None:
        msg["id"] = msg_id
    return json.dumps(msg).encode() + b"\n"


async def run_desktop_tool(
    argv: Sequence[str], tool: str, arguments: dict[str, Any], timeout: float
) -> dict[str, Any]:
    """One `tools/call` on a fresh desktop MCP server: its result (`content`, `isError`).
    The requests go in at once and stdin closes, so the server answers and exits; a
    server that hangs is killed at `timeout`."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=DESKTOP_ANSWER_LIMIT,
        start_new_session=True,
    )
    assert proc.stdin is not None and proc.stdout is not None
    stdout = proc.stdout

    async def answer() -> dict[str, Any]:
        while line := await stdout.readline():
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == 2:
                result = msg.get("result")
                if isinstance(result, dict):
                    return result
                error = msg.get("error")
                why = error.get("message") if isinstance(error, dict) else None
                raise HttpError(502, f"the desktop refused the call: {str(why)[:200]}")
        raise HttpError(502, "the desktop's tool server ended without answering")

    try:
        proc.stdin.write(
            _rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
            + _rpc(None, "notifications/initialized", {})
            + _rpc(2, "tools/call", {"name": tool, "arguments": arguments})
        )
        with contextlib.suppress(ConnectionError):
            await proc.stdin.drain()
        proc.stdin.close()
        return await asyncio.wait_for(answer(), timeout)
    except TimeoutError:
        raise HttpError(504, "the desktop took too long to answer") from None
    except ValueError:
        # A line past the reader's limit: no screenshot the server may send is that big.
        raise HttpError(502, "the desktop's answer was too big") from None
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


async def run_cmd(argv: list[str], cwd: str, timeout: int, config: Config) -> dict:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=clone_env(config, os.environ),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None and proc.stderr is not None
    pumps = asyncio.gather(_tail(proc.stdout), _tail(proc.stderr))
    timed_out = False
    try:
        await asyncio.wait_for(proc.wait(), timeout)
    except TimeoutError:
        timed_out = True
        # The group, not the pid: git's https helper is a grandchild holding the pipes.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
    out, err = await pumps
    return {
        "exit_code": proc.returncode,
        "stdout_tail": out,
        "stderr_tail": err,
        "timed_out": timed_out,
    }


def upload_name(encoded: str) -> str:
    """The file name from its header (base64url of UTF-8, so any name survives an HTTP
    header): only its last path part, with anything but a plain set of characters made
    `_`, so it can never leave `~/uploads` or start with a dot or a dash."""
    try:
        raw = base64.urlsafe_b64decode(encoded.encode("ascii") + b"==").decode("utf-8")
    except (ValueError, UnicodeError):
        raw = ""
    base = raw.replace("\\", "/").rsplit("/", 1)[-1]
    name = _UPLOAD_UNSAFE.sub("_", base).strip(" ").lstrip(".-")
    if not name:
        name = "attachment"
    if len(name) > MAX_UPLOAD_NAME:
        _, dot, ext = name.rpartition(".")
        keep = ext if dot and 0 < len(ext) <= 16 else ""
        room = MAX_UPLOAD_NAME - (len(keep) + 1 if keep else 0)
        name = name[:room].rstrip(". ") + ("." + keep if keep else "")
    return name


def write_new(folder: str, name: str, data: bytes) -> str:
    """Write `data` to `folder/name`, or `name (2)`, `name (3)`... when taken: O_EXCL and
    O_NOFOLLOW, so an existing file or a link the agent left there is never written
    through."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    for n in range(1, 1000):
        candidate = name if n == 1 else f"{stem} ({n})" + (f".{ext}" if ext else "")
        path = os.path.join(folder, candidate)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return path
    raise OSError(errno.EEXIST, "too many files with that name")


def response(status: int, body: dict) -> bytes:
    data = json.dumps(body).encode()
    head = (
        f"HTTP/1.1 {status} {REASONS[status]}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(data)}\r\n"
        "Connection: close\r\n\r\n"
    )
    return head.encode() + data


def parse_head(raw: bytes) -> tuple[str, str, dict[str, str]]:
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise HttpError(400, "non-ascii head") from exc
    lines = text[:-4].split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
        raise HttpError(400, "bad request line")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not name or name != name.strip():
            raise HttpError(400, "bad header")
        headers[name.lower()] = value.strip()
    return parts[0], parts[1], headers


def ws_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1(key.encode() + _WS_GUID).digest()).decode()


def ws_frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 1 << 16:
        head = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + payload


async def ws_read_frame(
    reader: asyncio.StreamReader, cap: int = FRAME_CAP
) -> tuple[bool, int, bytes]:
    b0, b1 = await reader.readexactly(2)
    fin, opcode, masked, n = bool(b0 & 0x80), b0 & 0x0F, bool(b1 & 0x80), b1 & 0x7F
    # Clients MUST mask (RFC 6455 §5.1); RSV bits mean an extension nobody negotiated.
    if b0 & 0x70 or not masked or opcode not in (0, 1, 2, 8, 9, 10):
        raise WsClose(1002)
    if opcode >= OP_CLOSE and (not fin or n > 125):
        raise WsClose(1002)
    if n == 126:
        (n,) = struct.unpack("!H", await reader.readexactly(2))
    elif n == 127:
        (n,) = struct.unpack("!Q", await reader.readexactly(8))
    # Checked before a byte of payload is read: the length is the peer's claim.
    if n > cap:
        raise WsClose(1009)
    mask = await reader.readexactly(4)
    data = bytearray(await reader.readexactly(n))
    for i in range(n):
        data[i] ^= mask[i & 3]
    return fin, opcode, bytes(data)


async def ws_read_message(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, cap: int = FRAME_CAP
) -> tuple[int, bytes]:
    """One whole data message (pings answered on the way), or (OP_CLOSE, b"")."""
    opcode, parts, size = 0, [], 0
    while True:
        fin, op, data = await ws_read_frame(reader, cap)
        if op == OP_CLOSE:
            return OP_CLOSE, b""
        if op == OP_PING:
            writer.write(ws_frame(OP_PONG, data))
            continue
        if op == OP_PONG:
            continue
        if (op == OP_CONT) == (opcode == 0):
            raise WsClose(1002)
        opcode = opcode or op
        size += len(data)
        if size > cap:
            raise WsClose(1009)
        parts.append(data)
        if fin:
            return opcode, b"".join(parts)


async def _fd_ready(fd: int, writable: bool) -> None:
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[None] = loop.create_future()

    def ready() -> None:
        if not fut.done():
            fut.set_result(None)

    (loop.add_writer if writable else loop.add_reader)(fd, ready)
    try:
        await fut
    finally:
        (loop.remove_writer if writable else loop.remove_reader)(fd)


async def fd_read(fd: int) -> bytes:
    while True:
        try:
            return os.read(fd, READ_CHUNK)
        except BlockingIOError:
            await _fd_ready(fd, writable=False)
        except OSError as exc:
            # EIO is how a pty master reports that the shell side has all closed.
            if exc.errno == errno.EIO:
                return b""
            raise


async def fd_write(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        try:
            view = view[os.write(fd, view) :]
        except BlockingIOError:
            await _fd_ready(fd, writable=True)


def set_winsize(fd: int, text: bytes) -> None:
    try:
        size = json.loads(text)
        cols, rows = size["cols"], size["rows"]
    except (ValueError, TypeError, KeyError):
        return
    if all(type(v) is int and 1 <= v <= MAX_WINSIZE for v in (cols, rows)):
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _controlling_tty() -> None:  # pragma: no cover - runs in the forked child
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def websocket_key(headers: dict[str, str]) -> str:
    """The client's key of a valid RFC 6455 upgrade, or HttpError(400)."""
    key = headers.get("sec-websocket-key", "")
    try:
        key_ok = len(base64.b64decode(key, validate=True)) == 16
    except ValueError:
        key_ok = False
    if (
        headers.get("upgrade", "").lower() != "websocket"
        or "upgrade" not in headers.get("connection", "").lower()
        or headers.get("sec-websocket-version") != "13"
        or not key_ok
    ):
        raise HttpError(400, "not a websocket upgrade")
    return key


def switching(key: str) -> bytes:
    return (
        b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
        b"Connection: Upgrade\r\nSec-WebSocket-Accept: "
        + ws_accept(key).encode()
        + b"\r\n\r\n"
    )


def parse_after(opcode: int, data: bytes) -> int:
    """A `/relay` client's first message, `{"after": <seq>}`: the last line it has, or
    -1 for "from now on" (a new turn wants nothing that came before it)."""
    try:
        body = json.loads(data) if opcode == OP_TEXT else None
    except ValueError:
        body = None
    after = body.get("after") if isinstance(body, dict) and len(body) == 1 else None
    if type(after) is not int or after < -1:
        raise WsClose(1008)
    return after


class ReplayBuffer:
    """The agent's lines, numbered from 1, keeping the newest `cap` bytes. A sequence
    number is never reused, so a client's `after` names one exact point in the stream.

    A list with a moving head rather than a deque, so `since` slices in O(answer)
    instead of walking from the front on every wake of every client."""

    def __init__(self, cap: int) -> None:
        self.cap = cap
        self._entries: list[tuple[int, int, bytes]] = []
        self._head = 0
        self.size = 0
        self.next_seq = 1
        self.changed = asyncio.Event()

    @property
    def first_seq(self) -> int:
        return self.next_seq - (len(self._entries) - self._head)

    def append(self, kind: int, data: bytes) -> int:
        seq = self.next_seq
        self.next_seq += 1
        self._entries.append((seq, kind, data))
        self.size += len(data)
        # The newest entry always stays, even alone over the cap: it is under the line
        # limit, and a client must be able to read what was just written.
        while self.size > self.cap and len(self._entries) - self._head > 1:
            self.size -= len(self._entries[self._head][2])
            self._head += 1
        if self._head > 1024 and self._head * 2 > len(self._entries):
            del self._entries[: self._head]
            self._head = 0
        self.changed.set()
        self.changed = asyncio.Event()
        return seq

    def since(self, after: int) -> list[tuple[int, int, bytes]]:
        start = self._head + max(after + 1 - self.first_seq, 0)
        return self._entries[start:]


def relay_event(**fields: object) -> bytes:
    return json.dumps({"relay": fields.pop("event"), **fields}).encode()


class Agent:
    """The long-lived `opencode acp` child: started on the first `/relay` client, kept
    whether or not anyone listens, its stdout read continuously into the replay buffer
    so it never blocks on a client that went away. When it exits the buffer says so and
    the next client starts a fresh one (its ACP sessions live on the session disk)."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.buffer = ReplayBuffer(config.replay_bytes)
        self.proc: asyncio.subprocess.Process | None = None
        self.pump: asyncio.Task[None] | None = None
        self.err_pump: asyncio.Task[None] | None = None
        self.write_lock = asyncio.Lock()
        # Bumped per start, so a client can tell this agent from one it initialized
        # before (whose ACP state is gone). It restarts at 1 with the relay, so the
        # hello also names this relay process (`boot`): a generation alone is ambiguous.
        self.generation = 0
        self.boot = secrets.token_hex(8)
        self._starting: asyncio.Task[None] | None = None
        self.tap: SubagentTap | None = None

    @property
    def running(self) -> bool:
        return self.pump is not None and not self.pump.done()

    async def ensure(self) -> None:
        """Start the agent unless it runs. Two clients arriving together share one
        start: the check and the claim have no await between them, and the start is
        shielded, so a client canceled meanwhile cannot leave a half-started child."""
        if self.running:
            return
        if self._starting is None or self._starting.done():
            self._starting = asyncio.create_task(self._start())
        await asyncio.shield(self._starting)

    async def _start(self) -> None:
        cwd = self.config.work_dir
        if not os.path.isdir(cwd):
            cwd = self.config.home
        env = dict(os.environ, HOME=self.config.home)
        overlay = agent_overlay(self.config)
        if overlay is not None:
            env["OPENCODE_CONFIG_CONTENT"] = overlay
        argv = list(self.config.acp)
        port = free_loopback_port() if self.config.subagent_tap else None
        if port is not None:
            # `opencode acp` always serves its HTTP API (its ACP side is a client of
            # it); a known port lets the tap read the child sessions' events there too.
            argv += ["--port", str(port), "--hostname", TAP_HOST]
        if self.tap is not None:
            await self.tap.stop()
            self.tap = None
        self.proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        if self.err_pump is not None:
            # A grandchild of the last agent may still hold its stderr open.
            self.err_pump.cancel()
        tail = bytearray()
        self.err_pump = asyncio.create_task(self._drain_err(self.proc, tail))
        self.generation += 1
        started = relay_event(event="started", generation=self.generation)
        self.buffer.append(KIND_RELAY, started)
        self.pump = asyncio.create_task(self._pump(self.proc, self.err_pump, tail))
        if port is not None:
            self.tap = SubagentTap(port, self.buffer)
            self.tap.start()

    async def _pump(
        self,
        proc: asyncio.subprocess.Process,
        err_pump: asyncio.Task[None],
        err_tail: bytearray,
    ) -> None:
        assert proc.stdout is not None
        limit = self.config.line_limit
        pending = bytearray()
        skipping = False
        while chunk := await proc.stdout.read(READ_CHUNK):
            pending += chunk
            while (end := pending.find(b"\n")) >= 0:
                line = bytes(pending[:end])
                del pending[: end + 1]
                if skipping:
                    skipping = False
                elif len(line) > limit:
                    self.buffer.append(KIND_RELAY, relay_event(event="oversize"))
                elif line.strip():
                    self.buffer.append(KIND_AGENT, line)
            if len(pending) > limit:
                if not skipping:
                    self.buffer.append(KIND_RELAY, relay_event(event="oversize"))
                skipping = True
                pending.clear()
        code = await proc.wait()
        # A grandchild still holding stderr open must not hold up the exit event, and
        # `wait` never raises the drain's own failure.
        await asyncio.wait({err_pump}, timeout=ERR_DRAIN_S)
        tail = bytes(err_tail).decode(errors="replace")
        self.buffer.append(KIND_RELAY, relay_event(event="exit", code=code, stderr=tail))

    async def _drain_err(self, proc: asyncio.subprocess.Process, tail: bytearray) -> None:
        """Keep the agent's stderr flowing to the container log, and its last
        `ERR_TAIL_BYTES` for the exit event: why an agent died is otherwise readable only
        on the host."""
        assert proc.stderr is not None
        while chunk := await proc.stderr.read(READ_CHUNK):
            tail += chunk
            del tail[:-ERR_TAIL_BYTES]
            # A broken log must not stop the reading: an unread stderr blocks the agent.
            with contextlib.suppress(OSError, ValueError):
                sys.stderr.buffer.write(chunk)
                sys.stderr.flush()

    async def write(self, line: bytes) -> None:
        proc = self.proc
        if proc is None or proc.stdin is None or not self.running:
            raise ConnectionError("the agent is not running")
        async with self.write_lock:
            proc.stdin.write(line + b"\n")
            await proc.stdin.drain()

    async def stop(self) -> None:
        if self.proc is not None and self.running:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGKILL)
        if self.pump is not None:
            await asyncio.gather(self.pump, return_exceptions=True)
        if self.err_pump is not None:
            self.err_pump.cancel()
        if self.tap is not None:
            await self.tap.stop()
            self.tap = None


# The subagent tap. OpenCode's ACP forwards only its own sessions' events, so a
# `task` call's child session works unseen: the chat got the call and, minutes later,
# its answer. The tap reads the agent's own event stream (`GET /global/event`, the one
# its ACP side reads) and forwards each child's steps as `_jbrain/subagent`
# notifications, numbered in the same replay buffer as the agent's lines, so a
# reconnecting api replays them too.
TAP_HOST = "127.0.0.1"
TAP_PATH = "/global/event"
TAP_RETRY_S = 1.0
TAP_CONNECT_TIMEOUT_S = 5.0
TAP_HEAD_LIMIT = 16 * 1024
# One event at most: a tool part carries its whole output, far past what is read of it.
TAP_EVENT_LIMIT = ACP_LINE_LIMIT
# What the tap remembers at once (children, parts, messages): far more than a turn has.
TAP_MEMORY = 4096
TAP_TITLE = 300
TAP_TEXT = 64 * 1024
SUBAGENT_METHOD = "_jbrain/subagent"
TASK_TOOL = "task"
_TOOL_KINDS = {
    "bash": "execute",
    "shell": "execute",
    "webfetch": "fetch",
    "edit": "edit",
    "apply_patch": "edit",
    "patch": "edit",
    "write": "edit",
    "grep": "search",
    "glob": "search",
    "read": "read",
    "task": "think",
}


def free_loopback_port() -> int:
    """A port free on loopback now, for the agent to bind. Another process could take it
    first; the agent then fails to start and the next client starts it again."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((TAP_HOST, 0))
        return s.getsockname()[1]


def _str(value: object, cap: int) -> str:
    return value[:cap] if isinstance(value, str) else ""


def _tool_title(tool: str, state: dict) -> str:
    """What the step was about: OpenCode's own title for it, else its main input."""
    title = _str(state.get("title"), TAP_TITLE)
    if title:
        return title
    raw = state.get("input")
    args = raw if isinstance(raw, dict) else {}
    for key in ("filePath", "command", "pattern", "url", "path", "description"):
        value = _str(args.get(key), TAP_TITLE)
        if value:
            return value
    return tool[:TAP_TITLE]


class _Bounded(dict):
    """A dict that forgets its oldest entries past `TAP_MEMORY`."""

    def remember(self, key: object, value: object) -> None:
        self[key] = value
        while len(self) > TAP_MEMORY:
            del self[next(iter(self))]


class SubagentEvents:
    """OpenCode events in, `_jbrain/subagent` lines out. Pure: the tap feeds it."""

    def __init__(self) -> None:
        # child session -> (root session, the root's task call id, depth)
        self.children = _Bounded()
        # (session, part id) -> part type, for the deltas that name only the part
        self.parts = _Bounded()
        # assistant message ids, so a delta is forwarded only from the model's own text
        self.assistant = _Bounded()
        self.done_tools = _Bounded()

    def handle(self, event: object) -> list[bytes]:
        if not isinstance(event, dict):
            return []
        kind = event.get("type")
        props = event.get("properties")
        if not isinstance(props, dict):
            return []
        if kind == "message.updated":
            info = props.get("info")
            if isinstance(info, dict) and info.get("role") == "assistant":
                msg = info.get("id")
                if isinstance(msg, str):
                    self.assistant.remember(msg, True)
            return []
        if kind == "message.part.updated":
            part = props.get("part")
            return self._part(part) if isinstance(part, dict) else []
        if kind == "message.part.delta":
            return self._delta(props)
        return []

    def _line(self, child: str, update: dict) -> bytes:
        root, call, _depth = self.children[child]
        params = {
            "sessionId": root,
            "toolCallId": call,
            "child": child,
            "update": update,
        }
        msg = {"jsonrpc": "2.0", "method": SUBAGENT_METHOD, "params": params}
        return json.dumps(msg, separators=(",", ":")).encode()

    def _part(self, part: dict) -> list[bytes]:
        session = part.get("sessionID")
        part_id = part.get("id")
        kind = part.get("type")
        if not isinstance(session, str) or not isinstance(part_id, str):
            return []
        if isinstance(kind, str):
            self.parts.remember((session, part_id), kind)
        if kind != "tool":
            return []
        state = part.get("state")
        tool = part.get("tool")
        if not isinstance(state, dict) or not isinstance(tool, str):
            return []
        lines: list[bytes] = []
        if tool == TASK_TOOL:
            lines += self._task(session, part, state)
        if session in self.children and state.get("status") in ("completed", "error"):
            call = part.get("callID")
            key = (session, call)
            if isinstance(call, str) and key not in self.done_tools:
                self.done_tools.remember(key, True)
                update = {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call[:200],
                    "kind": _TOOL_KINDS.get(tool, "other"),
                    "title": _tool_title(tool, state),
                    "status": (
                        "completed" if state["status"] == "completed" else "failed"
                    ),
                }
                lines.append(self._line(session, update))
        return lines

    def _task(self, session: str, part: dict, state: dict) -> list[bytes]:
        """A `task` call that names its child session: the child is mapped to the call
        it answers (a nested one's to its root's), and announced once."""
        meta = state.get("metadata")
        child = meta.get("sessionId") if isinstance(meta, dict) else None
        call = part.get("callID")
        if not isinstance(child, str) or not isinstance(call, str):
            return []
        known = self.children.get(child)
        if known is not None and known[1] == call:
            return []
        if known is not None:
            # A resumed task (`task_id`): OpenCode reuses the child session under a new
            # call, which it now answers.
            root, _, depth = known
            self.children.remember(child, (root, call, depth))
        elif session in self.children:
            root, root_call, depth = self.children[session]
            self.children.remember(child, (root, root_call, depth + 1))
        else:
            self.children.remember(child, (session, call, 1))
        raw = state.get("input")
        args = raw if isinstance(raw, dict) else {}
        update = {
            "sessionUpdate": "subagent_started",
            "agent": _str(args.get("subagent_type"), 80),
            "title": _str(args.get("description"), TAP_TITLE),
            "depth": self.children[child][2],
        }
        return [self._line(child, update)]

    def _delta(self, props: dict) -> list[bytes]:
        session = props.get("sessionID")
        if not isinstance(session, str) or session not in self.children:
            return []
        msg, part = props.get("messageID"), props.get("partID")
        if not isinstance(msg, str) or not isinstance(part, str):
            return []
        if props.get("field") != "text" or msg not in self.assistant:
            return []
        kind = self.parts.get((session, part))
        delta = _str(props.get("delta"), TAP_TEXT)
        if kind not in ("text", "reasoning") or not delta:
            return []
        update = {
            "sessionUpdate": (
                "agent_message_chunk" if kind == "text" else "agent_thought_chunk"
            ),
            "content": {"type": "text", "text": delta},
        }
        return [self._line(session, update)]


async def _read_head(reader: asyncio.StreamReader) -> dict[str, str]:
    raw = await reader.readuntil(b"\r\n\r\n")
    if len(raw) > TAP_HEAD_LIMIT:
        raise ValueError("head over its limit")
    lines = raw.decode("latin-1").split("\r\n")
    if not lines[0].startswith("HTTP/1.") or lines[0].split(" ")[1:2] != ["200"]:
        raise ValueError(f"event stream answered {lines[0][:80]!r}")
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name:
            headers[name.strip().lower()] = value.strip()
    return headers


async def _body(reader: asyncio.StreamReader, chunked: bool):
    """The response body as it arrives, de-chunked when it is chunked."""
    if not chunked:
        while chunk := await reader.read(READ_CHUNK):
            yield chunk
        return
    while True:
        size_line = await reader.readuntil(b"\r\n")
        size = int(size_line.split(b";")[0].strip() or b"0", 16)
        if size == 0:
            return
        if size > TAP_EVENT_LIMIT:
            raise ValueError("a chunk over the event limit")
        data = await reader.readexactly(size + 2)
        yield data[:-2]


def sse_data(block: bytes) -> bytes | None:
    """The `data:` of one SSE event (its lines joined), or None when it has none."""
    parts = []
    for line in block.split(b"\n"):
        line = line.rstrip(b"\r")
        if line.startswith(b"data:"):
            parts.append(line[5:].removeprefix(b" "))
    return b"\n".join(parts) if parts else None


class SubagentTap:
    """Reads the agent's event stream for as long as the agent runs, reconnecting while
    the agent starts (its server comes up after the process)."""

    def __init__(self, port: int, buffer: ReplayBuffer) -> None:
        self.port = port
        self.buffer = buffer
        self.events = SubagentEvents()
        self.task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            try:
                await self._read_once()
            except (OSError, ValueError, asyncio.IncompleteReadError) as exc:
                log.debug("subagent tap: %s", exc)
            except asyncio.LimitOverrunError:
                log.warning("subagent tap: an event line over its limit")
            except Exception:  # noqa: BLE001 - a hostile stream must not stop the tap
                log.warning("subagent tap failed", exc_info=True)
            await asyncio.sleep(TAP_RETRY_S)

    async def _read_once(self) -> None:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(TAP_HOST, self.port, limit=TAP_EVENT_LIMIT),
            TAP_CONNECT_TIMEOUT_S,
        )
        try:
            writer.write(
                (
                    f"GET {TAP_PATH} HTTP/1.1\r\nHost: {TAP_HOST}:{self.port}\r\n"
                    "Accept: text/event-stream\r\nAccept-Encoding: identity\r\n\r\n"
                ).encode()
            )
            await writer.drain()
            headers = await _read_head(reader)
            chunked = "chunked" in headers.get("transfer-encoding", "").lower()
            pending = bytearray()
            carry = b""
            async for data in _body(reader, chunked):
                # A CR that ends a read waits for the next one, so a CRLF split across
                # two reads is still read as one line end.
                data = carry + data
                carry = b"\r" if data.endswith(b"\r") else b""
                pending += data[: len(data) - len(carry)].replace(b"\r\n", b"\n")
                while (end := pending.find(b"\n\n")) >= 0:
                    block = bytes(pending[:end])
                    del pending[: end + 2]
                    self._feed(block)
                if len(pending) > TAP_EVENT_LIMIT:
                    raise ValueError("an event over its limit")
        finally:
            writer.close()

    def _feed(self, block: bytes) -> None:
        data = sse_data(block)
        if data is None:
            return
        try:
            envelope = json.loads(data)
        except ValueError:
            return
        payload = envelope.get("payload") if isinstance(envelope, dict) else None
        for line in self.events.handle(payload):
            self.buffer.append(KIND_AGENT, line)


def desktop_overlay(config: Config) -> str | None:
    """The desktop's OpenCode config overlay, or None without the desktop. An unreadable
    or malformed one is logged and left out: the agent then runs without the desktop's
    tools rather than not at all."""
    if not config.desktop:
        return None
    try:
        with open(config.desktop_config, "rb") as f:
            raw = f.read(DESKTOP_CONFIG_CAP + 1)
        if len(raw) > DESKTOP_CONFIG_CAP:
            raise ValueError("over its cap")
        text = raw.decode()
        if not isinstance(json.loads(text), dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as exc:
        log.warning("desktop config left out: %s", exc)
        return None
    return text


def parse_context(value: str | None) -> int | None:
    """CODER_CONTEXT as a window, or None (unset, or not one the supervisor sends)."""
    try:
        window = int(value or "")
    except ValueError:
        return None
    return window if window in CONTEXT_RANGE else None


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def agent_overlay(config: Config) -> str | None:
    """OPENCODE_CONFIG_CONTENT: the desktop's overlay, and the model's real window. The
    desktop's text goes as it was read when there is no window to add."""
    desktop = desktop_overlay(config)
    if config.context is None or not MODEL_NAME_RE.fullmatch(config.model):
        return desktop
    # The model named outright: nothing shows OpenCode expands `{env:…}` in this overlay
    # as it does in the config file, and an unexpanded key would set a model no one runs.
    output = min(CONTEXT_OUTPUT, config.context // 4)
    limit = {"context": config.context, "output": output}
    window = {"provider": {"jbrain": {"models": {config.model: {"limit": limit}}}}}
    return json.dumps(_merge(json.loads(desktop) if desktop else {}, window))


class Desktop:
    """The desktop launcher (`coder-desktop`), started with the relay and restarted with
    a backoff whenever it exits: it supervises Xvfb, Chromium and VNC itself and exits
    only when the desktop as a whole is gone, which a fresh start may fix. Its stdout is
    dropped and its stderr goes to the container log; its status file is its own."""

    def __init__(
        self, argv: Sequence[str], backoff: Sequence[float] = DESKTOP_BACKOFF_S
    ) -> None:
        self.argv = tuple(argv)
        self.backoff = tuple(backoff)
        self.proc: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task[None] | None = None
        self.starts = 0

    def start(self) -> None:
        self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        failures = 0
        while True:
            began = loop.time()
            code: int | str
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    *self.argv,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    start_new_session=True,
                )
                self.starts += 1
                code = await self.proc.wait()
            except OSError as exc:
                code = type(exc).__name__
            failures = 0 if loop.time() - began >= DESKTOP_STABLE_S else failures + 1
            delay = self.backoff[max(min(failures, len(self.backoff)) - 1, 0)]
            log.warning("coder-desktop exited (%s); restarting in %gs", code, delay)
            await asyncio.sleep(delay)

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        # SIGTERM lets the launcher stop its children (each in a session of its own, so a
        # group signal would not reach them); SIGKILL is the last resort.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), DESKTOP_STOP_S)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()


def preview_target(target: str) -> tuple[int, str]:
    """(port, upstream path) of a `/preview/<port>/...` target, or HttpError."""
    match = _PREVIEW.fullmatch(target)
    if match is None:
        raise HttpError(404, "not found")
    port = int(match.group(1))
    if port not in PREVIEW_PORTS:
        raise HttpError(403, "port outside the preview range")
    return port, match.group(2) or "/"


class Relay:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.server: asyncio.Server | None = None
        self.cmd_busy = False
        self.desktop_busy = False
        self.clients: set[asyncio.StreamWriter] = set()
        self.agent = Agent(config)
        self.desktop = Desktop(config.desktop) if config.desktop else None
        self.vnc_addr = VNC_ADDR
        # The one `/relay` client's task, replaced (cancelled) by the next client.
        self.acp_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.server = await asyncio.start_server(
            self.handle, self.config.host, self.config.port, limit=HEAD_LIMIT
        )
        if self.desktop is not None:
            self.desktop.start()

    @property
    def port(self) -> int:
        assert self.server is not None
        return self.server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        assert self.server is not None
        self.server.close()
        # wait_closed waits for every handler, and a pty handler lives as long as its
        # socket: drop the sockets so a stop does not wait on an idle terminal.
        for writer in self.clients:
            writer.close()
        await self.server.wait_closed()
        await self.agent.stop()
        if self.desktop is not None:
            await self.desktop.stop()

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.clients.add(writer)
        try:
            try:
                raw = await asyncio.wait_for(
                    reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT_S
                )
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                return
            except TimeoutError:
                return
            try:
                await self.dispatch(raw, reader, writer)
            except HttpError as exc:
                writer.write(response(exc.status, {"detail": exc.detail}))
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.clients.discard(writer)
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    async def dispatch(
        self, raw: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        method, target, headers = parse_head(raw)
        if target.startswith("/preview/"):
            await self.preview(method, target, headers, reader, writer)
            return
        routes = {
            "/health": "GET",
            "/cmd": "POST",
            "/upload": "POST",
            "/pty": "GET",
            "/relay": "GET",
        }
        if self.desktop is not None:
            routes["/vnc"] = "GET"
            routes["/desktop"] = "POST"
        if target not in routes:
            raise HttpError(404, "not found")
        if method != routes[target]:
            raise HttpError(405, "method not allowed")
        if target == "/health":
            writer.write(response(200, {"ok": True}))
        elif target == "/cmd":
            writer.write(await self.cmd(reader, headers))
        elif target == "/upload":
            writer.write(await self.upload(reader, headers))
        elif target == "/desktop":
            writer.write(await self.desktop_call(reader, headers))
        elif target == "/relay":
            await self.acp(reader, writer, headers)
        elif target == "/vnc":
            await self.vnc(reader, writer, headers)
        else:
            await self.pty(reader, writer, headers)

    async def cmd(self, reader: asyncio.StreamReader, headers: dict[str, str]) -> bytes:
        length = headers.get("content-length", "")
        if "transfer-encoding" in headers or not length.isdigit():
            raise HttpError(400, "content-length required")
        if int(length) > BODY_LIMIT:
            raise HttpError(413, "body too large")
        try:
            body = json.loads(await reader.readexactly(int(length)))
        except ValueError as exc:
            raise HttpError(400, "body is not json") from exc
        argv, cwd, timeout = validate_cmd(body, self.config)
        if self.cmd_busy:
            raise HttpError(409, "a command is already running")
        self.cmd_busy = True
        try:
            result = await run_cmd(argv, cwd, timeout, self.config)
        except OSError as exc:
            log.error("cmd failed to start: %s", exc)
            raise HttpError(500, "command failed to start") from exc
        finally:
            self.cmd_busy = False
        return response(200, result)

    async def desktop_call(
        self, reader: asyncio.StreamReader, headers: dict[str, str]
    ) -> bytes:
        """One desktop tool for the api: the MCP result as the answer. One at a time, as a
        second caller's clicks would land between the first one's."""
        length = headers.get("content-length", "")
        if "transfer-encoding" in headers or not length.isdigit():
            raise HttpError(400, "content-length required")
        if int(length) > BODY_LIMIT:
            raise HttpError(413, "body too large")
        try:
            body = json.loads(await reader.readexactly(int(length)))
        except ValueError as exc:
            raise HttpError(400, "body is not json") from exc
        tool, arguments = validate_desktop(body)
        if self.desktop_busy:
            raise HttpError(409, "a desktop call is already running")
        self.desktop_busy = True
        try:
            result = await run_desktop_tool(
                self.config.desktop_mcp, tool, arguments, DESKTOP_CALL_S
            )
        except OSError as exc:
            log.error("desktop tool failed to start: %s", exc)
            raise HttpError(500, "the desktop's tool server failed to start") from exc
        finally:
            self.desktop_busy = False
        return response(200, result)

    async def upload(self, reader: asyncio.StreamReader, headers: dict[str, str]) -> bytes:
        """Write the body to a new file under `~/uploads`, named from the header, never
        over an existing one; the path it got is the answer."""
        length = headers.get("content-length", "")
        if "transfer-encoding" in headers or not length.isdigit():
            raise HttpError(400, "content-length required")
        if int(length) > UPLOAD_LIMIT:
            raise HttpError(413, "body too large")
        name = upload_name(headers.get(UPLOAD_NAME_HEADER, ""))
        data = await reader.readexactly(int(length))
        folder = os.path.join(self.config.home, UPLOAD_DIR)
        try:
            os.makedirs(folder, exist_ok=True)
            path = write_new(folder, name, data)
        except OSError as exc:
            log.error("upload failed: %s", exc)
            raise HttpError(507, f"could not write the file: {exc.strerror}") from exc
        return response(200, {"path": path, "bytes": len(data)})

    async def pty(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: dict[str, str],
    ) -> None:
        key = websocket_key(headers)
        master, slave = os.openpty()
        try:
            cwd = self.config.work_dir
            if not os.path.isdir(cwd):
                cwd = self.config.home
            env = dict(os.environ, HOME=self.config.home, TERM="xterm-256color")
            proc = await asyncio.create_subprocess_exec(
                *self.config.shell,
                cwd=cwd,
                env=env,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                preexec_fn=_controlling_tty,
            )
        except OSError as exc:
            os.close(master)
            log.error("pty shell failed to start: %s", exc)
            raise HttpError(500, "shell failed to start") from exc
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        writer.write(switching(key))
        try:
            await self._bridge(proc, master, reader, writer)
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGHUP)
            try:
                await asyncio.wait_for(proc.wait(), HUP_GRACE_S)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
            os.close(master)

    async def _bridge(
        self,
        proc: asyncio.subprocess.Process,
        master: int,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        async def shell_to_ws() -> None:
            while data := await fd_read(master):
                writer.write(ws_frame(OP_BINARY, data))
                await writer.drain()
            writer.write(ws_frame(OP_CLOSE, struct.pack("!H", 1000)))

        async def ws_to_shell() -> None:
            try:
                while True:
                    opcode, data = await ws_read_message(reader, writer)
                    if opcode == OP_CLOSE:
                        writer.write(ws_frame(OP_CLOSE, struct.pack("!H", 1000)))
                        return
                    if opcode == OP_TEXT:
                        set_winsize(master, data)
                    else:
                        await fd_write(master, data)
            except WsClose as exc:
                writer.write(ws_frame(OP_CLOSE, struct.pack("!H", exc.code)))

        tasks = [asyncio.create_task(shell_to_ws()), asyncio.create_task(ws_to_shell())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            # Either side ending ends the session: a dropped socket, a dead shell (EIO)
            # and a protocol close all mean the same thing here.
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- the desktop's VNC ----------------------------------------------------------

    async def vnc(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: dict[str, str],
    ) -> None:
        key = websocket_key(headers)
        try:
            vnc_reader, vnc_writer = await asyncio.wait_for(
                asyncio.open_connection(*self.vnc_addr), VNC_CONNECT_TIMEOUT_S
            )
        except (OSError, TimeoutError) as exc:
            raise HttpError(502, "the desktop's VNC is not answering") from exc
        writer.write(switching(key))
        try:
            await self._vnc_bridge(vnc_reader, vnc_writer, reader, writer)
        finally:
            vnc_writer.close()
            with contextlib.suppress(ConnectionError):
                await vnc_writer.wait_closed()

    async def _vnc_bridge(
        self,
        vnc_reader: asyncio.StreamReader,
        vnc_writer: asyncio.StreamWriter,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        # Bytes, not RFB messages: the viewer speaks VNC itself, and the gateway and the
        # api cap frames and rates without having to understand it.
        async def vnc_to_ws() -> None:
            while data := await vnc_reader.read(READ_CHUNK):
                writer.write(ws_frame(OP_BINARY, data))
                await writer.drain()
            writer.write(ws_frame(OP_CLOSE, struct.pack("!H", 1000)))

        async def ws_to_vnc() -> None:
            try:
                while True:
                    opcode, data = await ws_read_message(reader, writer)
                    if opcode == OP_CLOSE:
                        writer.write(ws_frame(OP_CLOSE, struct.pack("!H", 1000)))
                        return
                    if opcode == OP_TEXT:
                        raise WsClose(1003)
                    vnc_writer.write(data)
                    await vnc_writer.drain()
            except WsClose as exc:
                writer.write(ws_frame(OP_CLOSE, struct.pack("!H", exc.code)))

        tasks = [asyncio.create_task(vnc_to_ws()), asyncio.create_task(ws_to_vnc())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- the ACP bridge -----------------------------------------------------------

    async def acp(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: dict[str, str],
    ) -> None:
        writer.write(switching(websocket_key(headers)))
        await writer.drain()
        try:
            opcode, data = await asyncio.wait_for(
                ws_read_message(reader, writer), FIRST_MESSAGE_TIMEOUT_S
            )
            after = parse_after(opcode, data)
        except WsClose as exc:
            writer.write(ws_frame(OP_CLOSE, struct.pack("!H", exc.code)))
            return
        except TimeoutError:
            writer.write(ws_frame(OP_CLOSE, struct.pack("!H", 1008)))
            return
        # The newest client wins in the order clients said where to resume, claimed
        # before the agent's start is awaited, so a slow start cannot reorder them.
        task = asyncio.current_task()
        previous, self.acp_task = self.acp_task, task
        if previous is not None:
            previous.cancel()
        try:
            try:
                await self.agent.ensure()
            except OSError as exc:
                log.error("opencode acp failed to start: %s", exc)
                writer.write(ws_frame(OP_CLOSE, struct.pack("!H", 1011)))
                return
            await self._acp_bridge(after, reader, writer)
        finally:
            if self.acp_task is task:
                self.acp_task = None

    async def _acp_bridge(
        self, after: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        buffer = self.agent.buffer
        hello = relay_event(
            event="hello",
            first=buffer.first_seq,
            next=buffer.next_seq,
            agent=self.agent.generation,
            boot=self.agent.boot,
        )
        writer.write(ws_frame(OP_TEXT, hello))
        if after == -1:
            after = buffer.next_seq - 1

        async def to_client() -> None:
            last = after
            while True:
                changed = buffer.changed
                if last + 1 < buffer.first_seq:
                    gap = relay_event(event="gap", first=buffer.first_seq)
                    writer.write(ws_frame(OP_TEXT, gap))
                for seq, kind, data in buffer.since(last):
                    head = struct.pack("!QB", seq, kind)
                    writer.write(ws_frame(OP_BINARY, head + data))
                    last = seq
                    await writer.drain()
                if buffer.changed is changed:
                    await changed.wait()

        async def from_client() -> None:
            try:
                while True:
                    opcode, data = await ws_read_message(
                        reader, writer, self.config.line_limit
                    )
                    if opcode == OP_CLOSE:
                        writer.write(ws_frame(OP_CLOSE, struct.pack("!H", 1000)))
                        return
                    # One JSON-RPC message per line: an embedded newline would be two.
                    if b"\n" in data or not data.strip():
                        raise WsClose(1007)
                    try:
                        await self.agent.write(data)
                    except ConnectionError:
                        raise WsClose(1011) from None
            except WsClose as exc:
                writer.write(ws_frame(OP_CLOSE, struct.pack("!H", exc.code)))

        tasks = [asyncio.create_task(to_client()), asyncio.create_task(from_client())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- the preview proxy --------------------------------------------------------

    async def preview(
        self,
        method: str,
        target: str,
        headers: dict[str, str],
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        port, path = preview_target(target)
        if method not in _PREVIEW_METHODS:
            raise HttpError(405, "method not allowed")
        length = headers.get("content-length", "0")
        if "transfer-encoding" in headers or not length.isdigit():
            raise HttpError(400, "a preview body needs a content-length")
        if int(length) > PREVIEW_BODY:
            raise HttpError(413, "body too large")
        body = await reader.readexactly(int(length))
        up_reader, up_writer = await self._dial_preview(port)
        try:
            lines = [
                f"{method} {path} HTTP/1.1",
                f"Host: localhost:{port}",
                "Connection: close",
            ]
            lines += [f"{k}: {v}" for k, v in headers.items() if k not in _HOP_BY_HOP]
            if body or method == "POST":
                lines.append(f"Content-Length: {len(body)}")
            head = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
            up_writer.write(head + body)
            await up_writer.drain()
            sent = 0
            while chunk := await up_reader.read(READ_CHUNK):
                sent += len(chunk)
                if sent > PREVIEW_RESPONSE_CAP:
                    log.warning("preview response over its cap on port %d", port)
                    break
                writer.write(chunk)
                await writer.drain()
        finally:
            up_writer.close()

    async def _dial_preview(
        self, port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        # A default `npm run dev` listens on loopback only, under either family.
        for host in self.config.preview_hosts:
            try:
                return await asyncio.wait_for(
                    asyncio.open_connection(host, port), PREVIEW_CONNECT_TIMEOUT_S
                )
            except (OSError, TimeoutError):
                continue
        raise HttpError(502, "nothing listens on that port")


def seed_opencode_deps(config: Config) -> bool:
    """Copy the image's installed `@opencode-ai/plugin` into OpenCode's global config
    directory on the session disk, unless it is there: OpenCode installs it from the
    registry at start otherwise, which a session in network mode Off cannot reach.
    True when it copied."""
    target = os.path.join(config.home, ".config", "opencode")
    installed = os.path.join(target, "node_modules", "@opencode-ai", "plugin")
    if os.path.isdir(installed) or not os.path.isdir(config.opencode_deps):
        return False
    try:
        shutil.copytree(config.opencode_deps, target, symlinks=True, dirs_exist_ok=True)
    except OSError as exc:
        log.warning("could not seed opencode's plugin package: %s", exc)
        return False
    return True


def start_apt_restore(config: Config) -> bool:
    """Reinstall, in the background, the system packages the agent had installed before
    this sandbox was made (the root layer goes with each container; the list is on the
    session disk). Detached and best effort: the relay never waits on apt, and the log
    is the agent's to read. True when it started."""
    if not os.access(config.apt_restore, os.X_OK):
        return False
    log_dir = os.path.join(config.home, ".coder")
    try:
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "apt-restore.log"), "ab") as out:
            proc = subprocess.Popen(  # noqa: S603 — a fixed path in the image, no shell
                [config.apt_restore],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        # The relay is the sandbox's pid 1: reaped here, or it stays a zombie.
        threading.Thread(target=proc.wait, daemon=True).start()
    except OSError as exc:
        log.warning("could not start the apt restore: %s", exc)
        return False
    return True


async def run(config: Config, stop: asyncio.Event | None = None) -> None:
    seed_opencode_deps(config)
    start_apt_restore(config)
    relay = Relay(config)
    await relay.start()
    log.info("coder-relay on %s:%d", config.host, relay.port)
    stop = stop or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    await relay.close()


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr
    )
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--check"]:
        return 0
    if args:
        log.error("usage: coder-relay [--check]")
        return 2
    desktop = os.environ.get("CODER_DESKTOP") == "1"
    config = Config(
        desktop=DESKTOP_ARGV if desktop else (),
        model=os.environ.get("CODER_MODEL", ""),
        context=parse_context(os.environ.get("CODER_CONTEXT")),
        subagent_tap=True,
    )
    asyncio.run(run(config))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
