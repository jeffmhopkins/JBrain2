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

C2 endpoints: `POST /cmd` (the clone), `GET /pty` (a WebSocket onto `bash -l` on a
pty), `GET /health`. C3 adds the ACP bridge and the preview proxy.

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
import shutil
import signal
import struct
import sys
import termios
from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit

log = logging.getLogger("coder-relay")

PORT = 7000
HOME = "/home/coder"
WORK_DIR = "/home/coder/work"
PROXY = "http://gw:3128"

HEAD_LIMIT = 16 * 1024
BODY_LIMIT = 16 * 1024
HEAD_TIMEOUT_S = 30.0
TAIL_BYTES = 16 * 1024
MAX_TIMEOUT_S = 900
FRAME_CAP = 1024 * 1024
READ_CHUNK = 64 * 1024
MAX_WINSIZE = 1000
HUP_GRACE_S = 2.0

_BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,200}")
_URL_CHARS = re.compile(r"[\x21-\x7e]{1,2048}")
_WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

REASONS = {
    101: "Switching Protocols",
    200: "OK",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    413: "Content Too Large",
    500: "Internal Server Error",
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
    """The C2 command surface: exactly the create-time clone -> (argv, cwd, timeout)."""
    if not isinstance(body, dict):
        raise HttpError(400, "body must be an object")
    extra = set(body) - {"argv", "cwd", "timeout_s"}
    if extra:
        raise HttpError(400, f"unknown field {sorted(extra)[0]}")
    argv = body.get("argv")
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise HttpError(400, "argv must be a list of strings")
    if len(argv) != 8 or argv[:5] != ["git", "clone", "--depth", "50", "--branch"]:
        raise HttpError(400, "argv is not the clone command")
    branch, url, dest = argv[5], argv[6], argv[7]
    if not _BRANCH.fullmatch(branch) or branch.startswith("-"):
        raise HttpError(400, "bad branch")
    if not valid_https_url(url):
        raise HttpError(400, "bad repo url")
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


async def ws_read_frame(reader: asyncio.StreamReader) -> tuple[bool, int, bytes]:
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
    if n > FRAME_CAP:
        raise WsClose(1009)
    mask = await reader.readexactly(4)
    data = bytearray(await reader.readexactly(n))
    for i in range(n):
        data[i] ^= mask[i & 3]
    return fin, opcode, bytes(data)


async def ws_read_message(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> tuple[int, bytes]:
    """One whole data message (pings answered on the way), or (OP_CLOSE, b"")."""
    opcode, parts, size = 0, [], 0
    while True:
        fin, op, data = await ws_read_frame(reader)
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
        if size > FRAME_CAP:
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


class Relay:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.server: asyncio.Server | None = None
        self.cmd_busy = False
        self.clients: set[asyncio.StreamWriter] = set()

    async def start(self) -> None:
        self.server = await asyncio.start_server(
            self.handle, self.config.host, self.config.port, limit=HEAD_LIMIT
        )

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
        routes = {"/health": "GET", "/cmd": "POST", "/pty": "GET"}
        if target not in routes:
            raise HttpError(404, "not found")
        if method != routes[target]:
            raise HttpError(405, "method not allowed")
        if target == "/health":
            writer.write(response(200, {"ok": True}))
        elif target == "/cmd":
            writer.write(await self.cmd(reader, headers))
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

    async def pty(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: dict[str, str],
    ) -> None:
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
        writer.write(
            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            b"Connection: Upgrade\r\nSec-WebSocket-Accept: "
            + ws_accept(key).encode()
            + b"\r\n\r\n"
        )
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


async def run(config: Config, stop: asyncio.Event | None = None) -> None:
    seed_opencode_deps(config)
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
    asyncio.run(run(Config()))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
