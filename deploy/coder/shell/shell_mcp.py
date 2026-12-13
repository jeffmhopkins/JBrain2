#!/usr/bin/python3
"""coder-shell-mcp: long-running commands for the agent, as a stdio MCP server.

Installed as /usr/local/bin/coder-shell-mcp in the sandbox image; OpenCode starts it as
the local MCP server `shell` (deploy/coder/opencode.json), so its tools reach the model
as `shell_start`, `shell_read`, `shell_send`, `shell_stop` and `shell_list`. OpenCode's
own `bash` tool runs one command to completion under a timeout, so a dev server, a test
watcher or an interactive REPL either blocks the turn or dies with it. Here such a
command runs in the background in its own process group, its output kept in a bounded
buffer the agent reads a piece at a time, across turns, for as long as OpenCode keeps
this server (the session's agent process); when the server exits, it stops them all.

The commands run as the sandbox user, the same as `bash`, so the server grants nothing
`bash` does not. What it bounds is the model's input: every argument is validated and
capped, at most MAX_RUNNING commands run at once, and each keeps only the newest MAX_READ
bytes of its output, which is all one read returns. Python's standard library only, like the
relay and the desktop's server.

Transport: newline-delimited JSON-RPC 2.0 on stdin/stdout (MCP's stdio transport). A line
over MAX_LINE is refused and skipped, so a flood costs no more than the cap.
"""

from __future__ import annotations

import json
import math
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import IO, Any

SERVER_NAME = "coder-shell"
SERVER_VERSION = "1"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
PROTOCOL_VERSION = PROTOCOL_VERSIONS[0]

MAX_LINE = 64 * 1024
MAX_COMMAND = 4000
MAX_INPUT = 4000
MAX_CWD = 1024
MAX_RUNNING = 8
# Exited commands are kept so their last output can still be read, up to this many.
MAX_KEPT = 16
MAX_READ = 16 * 1024
MAX_WAIT_S = 30.0
START_WAIT_S = 2.0
SEND_WAIT_S = 1.0
# After this long with no new output, a waiting read returns what it has: a server that
# printed its banner and went quiet is ready, and waiting the full time would stall the
# turn for nothing.
QUIET_S = 0.5
STOP_GRACE_S = 3.0
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
# Colour and cursor sequences mean nothing to the model and cost it tokens.
ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


class ArgError(ValueError):
    """A call's arguments were not acceptable; the model reads the message."""


def _utf8_cut(data: bytes) -> int:
    """How many trailing bytes of `data` are an incomplete UTF-8 character, held back
    so a read never splits one into two replacement marks."""
    for back in range(1, min(4, len(data)) + 1):
        byte = data[-back]
        if byte & 0xC0 != 0x80:
            need = 2 if byte >= 0xC0 else 1
            need = 3 if byte >= 0xE0 else need
            need = 4 if byte >= 0xF0 else need
            return back if need > back else 0
    return 0


class Proc:
    """One background command: its process group and the tail of its output."""

    def __init__(self, name: str, command: str, cwd: str) -> None:
        self.name = name
        self.command = command
        self.cwd = cwd
        self.started = time.monotonic()
        self._cond = threading.Condition()
        self._buf = bytearray()
        # Bytes ever produced, and the offset the agent has read up to. Only the newest
        # MAX_READ are kept: past that much unread, the tail is what matters (a server's
        # latest line, a test run's summary), and the reader is told how much it skipped.
        self._total = 0
        self._cursor = 0
        # What the last read saw arrive: bytes it held back (a split character) are not
        # new output to wait for.
        self._seen = 0
        self._last_output = self.started
        self._eof = False
        # bash's exit status, read without reaping it: until `stop_all` reaps it, the
        # exited leader keeps its pid, and so its process group's id, from being reused,
        # so a stop can still signal what it left running in the group.
        self._code: int | None = None
        self.proc = subprocess.Popen(
            ["/bin/bash", "-lc", command],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            bufsize=0,
            env={**os.environ, "NO_COLOR": "1", "TERM": "dumb"},
        )
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self._stdin = self.proc.stdin.fileno()
        # A command that never reads its input would otherwise fill the pipe and block
        # the send, and with it every later call: this server answers one at a time.
        os.set_blocking(self._stdin, False)
        self._reader = threading.Thread(
            target=self._pump, args=(self.proc.stdout.fileno(),), daemon=True
        )
        self._reader.start()

    def _pump(self, fd: int) -> None:
        while chunk := os.read(fd, 65536):
            with self._cond:
                self._buf += chunk
                if len(self._buf) > MAX_READ:
                    del self._buf[: len(self._buf) - MAX_READ]
                self._total += len(chunk)
                self._last_output = time.monotonic()
                self._cond.notify_all()
        with self._cond:
            self._eof = True
            self._cond.notify_all()

    def exit_code(self) -> int | None:
        # Popen's own returncode is the record of the reap: a flag set after it could be
        # missed by a TERM landing between the two.
        if self.proc.returncode is not None:
            return self.proc.returncode
        if self._code is None:
            try:
                info = os.waitid(
                    os.P_PID, self.proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT
                )
            except ChildProcessError:
                # Reaped behind Popen's back (an inherited SIGCHLD ignore): Popen turns
                # that into a return code, and the pid is never signalled again.
                return self.proc.wait()
            if info is not None:
                exited = info.si_code == os.CLD_EXITED
                self._code = info.si_status if exited else -info.si_status
        return self._code

    @property
    def running(self) -> bool:
        # bash's own exit, not the pipe's end: a daemon that left the group may hold the
        # pipe open for good, and must not keep a slot and a name taken.
        return self.exit_code() is None

    def status(self) -> str:
        code = self.exit_code()
        if code is None:
            return f"running (pid {self.proc.pid})"
        done = f"killed by signal {-code}" if code < 0 else f"exited with code {code}"
        with self._cond:
            held = not self._eof
        return f"{done}; a process it started still holds its output" if held else done

    def read(self, wait: float) -> str:
        """New output since the last read. With `wait`, block until output arrives and
        then goes quiet, the command exits, or `wait` runs out."""
        deadline = time.monotonic() + wait
        with self._cond:
            while not self._eof:
                now = time.monotonic()
                if now >= deadline:
                    break
                fresh = self._total > self._seen
                if fresh and now - self._last_output >= QUIET_S:
                    break
                if not self.running:
                    # Exited: give the pipe a moment to drain its last lines, no more.
                    deadline = min(deadline, now + QUIET_S)
                self._cond.wait(min(deadline - now, QUIET_S))
            start = max(self._cursor, self._total - len(self._buf))
            skipped = start - self._cursor
            piece = bytes(self._buf[len(self._buf) - (self._total - start) :])
            held = 0 if self._eof else _utf8_cut(piece)
            self._cursor = self._total - held
            self._seen = self._total
            piece = piece[: len(piece) - held]
        if skipped:
            # The cut may land inside a character: start at the next one.
            while piece and piece[0] & 0xC0 == 0x80:
                piece = piece[1:]
        # The pipe closes a moment before bash can be waited for; a read that saw the
        # end should report the exit, not "running".
        settle = time.monotonic() + QUIET_S
        while self._eof and self.running and time.monotonic() < settle:
            time.sleep(0.01)
        text = ANSI_RE.sub("", piece.decode("utf-8", errors="replace"))
        text = text.replace("\r\n", "\n").rstrip("\n")
        notes = [f"[{skipped} earlier bytes skipped]"] if skipped else []
        return "\n".join([*notes, *([text] if text else [])])

    def send(self, data: bytes) -> None:
        if not self.running:
            raise ArgError(f"{self.name} is not running")
        sent = 0
        deadline = time.monotonic() + SEND_WAIT_S
        while sent < len(data):
            try:
                sent += os.write(self._stdin, data[sent:])
                continue
            except BlockingIOError:
                pass
            except OSError as exc:
                raise ArgError(f"{self.name} is not reading its input") from exc
            left = deadline - time.monotonic()
            if left <= 0:
                raise ArgError(
                    f"{self.name} is not reading its input: only the first {sent} of "
                    f"{len(data)} bytes were sent"
                )
            select.select([], [self._stdin], [], left)

    def kill(self, sig: int) -> None:
        try:
            os.killpg(self.proc.pid, sig)
        except ProcessLookupError:
            pass


def stop_all(procs: list[Proc]) -> None:
    """TERM each whole group, then KILL what is left after one shared grace period, then
    reap: a dev server's children (a bundler's workers, a `cmd &` bash left behind) go
    with it, not orphaned in the sandbox, and eight stubborn commands take one grace
    period, not eight. A reaped command is never signalled again, so its recycled pid is
    never hit."""
    live = [p for p in procs if p.proc.returncode is None]
    for p in live:
        p.kill(signal.SIGTERM)
    deadline = time.monotonic() + STOP_GRACE_S
    while any(p.running for p in live) and time.monotonic() < deadline:
        time.sleep(0.02)
    for p in live:
        p.kill(signal.SIGKILL)
    for p in live:
        p.proc.wait()


def _str(args: dict[str, Any], key: str, cap: int, required: bool = True) -> str | None:
    value = args.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ArgError(f"{key} must be a non-empty string")
    if len(value) > cap:
        raise ArgError(f"{key} is over {cap} characters")
    _plain(key, value)
    return value


def _plain(key: str, value: str) -> None:
    # Neither a NUL nor a lone surrogate can reach an argv or a pipe; refused here, they
    # are the model's error to read rather than an exception that ends the server.
    if "\x00" in value:
        raise ArgError(f"{key} has a NUL character")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ArgError(f"{key} is not valid text") from exc


def _wait(args: dict[str, Any], default: float) -> float:
    value = args.get("wait", default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ArgError("wait must be a number of seconds")
    if not math.isfinite(value):
        raise ArgError("wait must be a finite number")
    return min(max(float(value), 0.0), MAX_WAIT_S)


class Shell:
    def __init__(self, cwd: str | None = None) -> None:
        self.cwd = cwd or os.getcwd()
        self.procs: dict[str, Proc] = {}
        self._lock = threading.Lock()

    def _get(self, args: dict[str, Any]) -> Proc:
        name = _str(args, "name", 32)
        proc = self.procs.get(name or "")
        if proc is None:
            known = ", ".join(self.procs) or "none"
            raise ArgError(f"no command named {name!r} (running or kept: {known})")
        return proc

    def start(self, args: dict[str, Any]) -> str:
        command = _str(args, "command", MAX_COMMAND)
        assert command is not None
        name = _str(args, "name", 32, required=False)
        if name is not None and not NAME_RE.fullmatch(name):
            raise ArgError("name must be lowercase letters, digits, '-' or '_', up to 32")
        cwd = _str(args, "cwd", MAX_CWD, required=False) or self.cwd
        cwd = os.path.join(self.cwd, cwd)
        if not os.path.isdir(cwd):
            raise ArgError(f"cwd is not a directory: {cwd}")
        wait = _wait(args, START_WAIT_S)
        with self._lock:
            if name is None:
                n = 1
                while f"cmd{n}" in self.procs:
                    n += 1
                name = f"cmd{n}"
            old = self.procs.get(name)
            if old is not None and old.running:
                raise ArgError(f"{name} is already running: stop it or pick another name")
            running = sum(p.running for p in self.procs.values())
            if running >= MAX_RUNNING:
                raise ArgError(f"{MAX_RUNNING} commands are running: stop one first")
            evicted = [self.procs.pop(name)] if old is not None else []
            for gone in [n for n, p in self.procs.items() if not p.running]:
                if len(self.procs) < MAX_KEPT:
                    break
                evicted.append(self.procs.pop(gone))
            # Whatever an evicted command left in its group goes with it: nothing could
            # reach it once its name is gone.
            stop_all(evicted)
            try:
                proc = Proc(name, command, cwd)
            except (OSError, ValueError) as exc:
                raise ArgError(f"could not start: {exc}") from exc
            self.procs[name] = proc
        out = proc.read(wait)
        return f"Started {name}: {proc.status()}\n{out}".rstrip()

    def read(self, args: dict[str, Any]) -> str:
        proc = self._get(args)
        out = proc.read(_wait(args, 0.0))
        return f"{proc.name}: {proc.status()}\n{out or '[no new output]'}"

    def send(self, args: dict[str, Any]) -> str:
        proc = self._get(args)
        text = args.get("input")
        if not isinstance(text, str) or len(text) > MAX_INPUT:
            raise ArgError(f"input must be a string of at most {MAX_INPUT} characters")
        _plain("input", text)
        newline = args.get("newline", True)
        if not isinstance(newline, bool):
            raise ArgError("newline must be true or false")
        proc.send((text + ("\n" if newline else "")).encode())
        out = proc.read(_wait(args, SEND_WAIT_S))
        return f"{proc.name}: {proc.status()}\n{out or '[no new output]'}"

    def stop(self, args: dict[str, Any]) -> str:
        proc = self._get(args)
        stop_all([proc])
        out = proc.read(QUIET_S)
        return f"{proc.name}: {proc.status()}\n{out}".rstrip()

    def list_(self, args: dict[str, Any]) -> str:
        if not self.procs:
            return "No background commands."
        now = time.monotonic()
        return "\n".join(
            f"{p.name}: {p.status()}, {int(now - p.started)}s, in {p.cwd}: {p.command[:200]}"
            for p in self.procs.values()
        )

    def close(self) -> None:
        stop_all(list(self.procs.values()))


def tool_list() -> list[dict[str, Any]]:
    """The tool definitions, recorded into the coder route's allowlist with the rest of
    OpenCode's tools (scripts/coder-record-tools.sh), so a change here is a re-record."""

    def schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        }

    name = {
        "type": "string",
        "description": "The command's name: lowercase letters, digits, '-' or '_'.",
    }
    wait = {
        "type": "number",
        "description": f"Seconds to wait for output, at most {int(MAX_WAIT_S)}.",
    }
    return [
        {
            "name": "start",
            "description": (
                "Start a long-running command in the background: a dev server, a watcher, a "
                "REPL. It keeps running across turns; read its output with read. Use the "
                "bash tool for commands that finish."
            ),
            "inputSchema": schema(
                {
                    "command": {"type": "string", "description": "The bash command line."},
                    "name": name,
                    "cwd": {"type": "string", "description": "Directory to run it in."},
                    "wait": wait,
                },
                ["command"],
            ),
        },
        {
            "name": "read",
            "description": "Read a background command's new output and its status.",
            "inputSchema": schema({"name": name, "wait": wait}, ["name"]),
        },
        {
            "name": "send",
            "description": "Type input to a background command, then read its new output.",
            "inputSchema": schema(
                {
                    "name": name,
                    "input": {"type": "string", "description": "The text to send."},
                    "newline": {
                        "type": "boolean",
                        "description": "End the input with a newline (default true).",
                    },
                    "wait": wait,
                },
                ["name", "input"],
            ),
        },
        {
            "name": "stop",
            "description": "Stop a background command and everything it started.",
            "inputSchema": schema({"name": name}, ["name"]),
        },
        {
            "name": "list",
            "description": "List the background commands and their status.",
            "inputSchema": schema({}, []),
        },
    ]


def _text(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text}]


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


class Server:
    def __init__(self, shell: Shell | None = None) -> None:
        self.shell = shell or Shell()
        self._tools: dict[str, Callable[[dict[str, Any]], str]] = {
            "start": self.shell.start,
            "read": self.shell.read,
            "send": self.shell.send,
            "stop": self.shell.stop,
            "list": self.shell.list_,
        }

    def handle_line(self, line: bytes) -> dict[str, Any] | None:
        """One request line in, at most one response out (none for a notification)."""
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            return _error(None, -32700, "parse error")
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, -32600, "invalid request")
        method = msg.get("method")
        msg_id = msg.get("id")
        if not isinstance(method, str):
            if "method" not in msg and ("result" in msg or "error" in msg):
                return None
            return _error(None, -32600, "invalid request")
        if "id" not in msg:
            return None
        if msg_id is not None and (isinstance(msg_id, bool) or not isinstance(msg_id, int | str)):
            return _error(None, -32600, "invalid request id")
        params = msg.get("params", {})
        if method == "initialize":
            asked = params.get("protocolVersion") if isinstance(params, dict) else None
            return _result(
                msg_id,
                {
                    "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            )
        if method == "ping":
            return _result(msg_id, {})
        if method == "tools/list":
            return _result(msg_id, {"tools": tool_list()})
        if method == "tools/call":
            return self._call(msg_id, params)
        return _error(msg_id, -32601, f"method not found: {method[:64]}")

    def _call(self, msg_id: Any, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _error(msg_id, -32602, "tools/call needs a tool name")
        tool = self._tools.get(params["name"])
        if tool is None:
            return _error(msg_id, -32602, f"unknown tool: {params['name'][:64]}")
        args = params.get("arguments", {})
        if not isinstance(args, dict):
            return _result(msg_id, {"content": _text("arguments must be an object"), "isError": True})
        try:
            text = tool(args)
        except ArgError as exc:
            return _result(msg_id, {"content": _text(str(exc)), "isError": True})
        except Exception as exc:
            # A fault of this server's own must not end it, and with it every command.
            message = f"internal error: {type(exc).__name__}"
            return _result(msg_id, {"content": _text(message), "isError": True})
        return _result(msg_id, {"content": _text(text), "isError": False})


def serve(stdin: IO[bytes], stdout: IO[bytes], server: Server | None = None) -> None:
    server = server or Server()
    try:
        while True:
            line = stdin.readline(MAX_LINE + 1)
            if not line:
                return
            if len(line) > MAX_LINE and not line.endswith(b"\n"):
                while True:
                    more = stdin.readline(MAX_LINE + 1)
                    if not more or more.endswith(b"\n"):
                        break
                reply: dict[str, Any] | None = _error(None, -32600, "request over the size cap")
            elif not line.strip():
                continue
            else:
                reply = server.handle_line(line)
            if reply is not None:
                stdout.write(json.dumps(reply, separators=(",", ":")).encode() + b"\n")
                stdout.flush()
    finally:
        # OpenCode closing the pipe (or the session ending) must not leave a dev server
        # running with nobody to read or stop it. MCP clients close stdin and then send
        # TERM; a TERM landing mid-cleanup must not cut it short.
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        server.shell.close()


def _terminate(_sig: int, _frame: Any) -> None:
    # A second TERM must not cut short the cleanup this one starts.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(0)


def main(argv: list[str]) -> int:
    if argv[1:] == ["--check"]:
        # The image build loads this file and lists the tools, so a module that does not
        # import fails the build, not the first session.
        sys.stdout.write(json.dumps([t["name"] for t in tool_list()]) + "\n")
        return 0
    # TERM unwinds through serve's finally, so the commands stop with the server.
    signal.signal(signal.SIGTERM, _terminate)
    serve(sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv))
