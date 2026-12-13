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
import os
import re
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
        self._last_output = self.started
        self.code: int | None = None
        self.proc = subprocess.Popen(
            ["/bin/bash", "-lc", command],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            # Unbuffered, so input to a command that stopped reading fails on the send
            # that wrote it rather than lingering to fail again when the pipe is closed.
            bufsize=0,
            env={**os.environ, "NO_COLOR": "1", "TERM": "dumb"},
        )
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()

    def _pump(self) -> None:
        stdout = self.proc.stdout
        assert stdout is not None
        while chunk := os.read(stdout.fileno(), 65536):
            with self._cond:
                self._buf += chunk
                if len(self._buf) > MAX_READ:
                    del self._buf[: len(self._buf) - MAX_READ]
                self._total += len(chunk)
                self._last_output = time.monotonic()
                self._cond.notify_all()
        code = self.proc.wait()
        with self._cond:
            self.code = code
            self._cond.notify_all()

    @property
    def running(self) -> bool:
        with self._cond:
            return self.code is None

    def status(self) -> str:
        with self._cond:
            if self.code is None:
                return f"running (pid {self.proc.pid})"
            if self.code < 0:
                return f"killed by signal {-self.code}"
            return f"exited with code {self.code}"

    def read(self, wait: float) -> str:
        """New output since the last read. With `wait`, block until output arrives and
        then goes quiet, the command exits, or `wait` runs out."""
        deadline = time.monotonic() + wait
        with self._cond:
            while self.code is None:
                now = time.monotonic()
                if now >= deadline:
                    break
                fresh = self._total > self._cursor
                if fresh and now - self._last_output >= QUIET_S:
                    break
                self._cond.wait(min(deadline - now, QUIET_S))
            start = max(self._cursor, self._total - len(self._buf))
            skipped = start - self._cursor
            piece = bytes(self._buf[len(self._buf) - (self._total - start) :])
            self._cursor = self._total
        text = ANSI_RE.sub("", piece.decode("utf-8", errors="replace"))
        text = text.replace("\r\n", "\n").rstrip("\n")
        notes = [f"[{skipped} earlier bytes skipped]"] if skipped else []
        return "\n".join([*notes, *([text] if text else [])])

    def send(self, data: bytes) -> None:
        stdin = self.proc.stdin
        if not self.running or stdin is None:
            raise ArgError(f"{self.name} is not running")
        try:
            stdin.write(data)
            stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise ArgError(f"{self.name} is not reading its input") from exc

    def stop(self) -> None:
        """TERM the whole group, then KILL what is left after the grace period: a dev
        server's children (a bundler's workers) go with it, not orphaned in the sandbox."""
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.proc.pid, sig)
            except ProcessLookupError:
                break
            try:
                self.proc.wait(STOP_GRACE_S)
                break
            except subprocess.TimeoutExpired:
                continue
        # bash may be gone while a child that ignored TERM still holds the group (and the
        # output pipe, so the reader would never finish).
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self._reader.join(STOP_GRACE_S)


def _str(args: dict[str, Any], key: str, cap: int, required: bool = True) -> str | None:
    value = args.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ArgError(f"{key} must be a non-empty string")
    if len(value) > cap:
        raise ArgError(f"{key} is over {cap} characters")
    return value


def _wait(args: dict[str, Any], default: float) -> float:
    value = args.get("wait", default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ArgError("wait must be a number of seconds")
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
            self.procs.pop(name, None)
            for gone in [n for n, p in self.procs.items() if not p.running]:
                if len(self.procs) < MAX_KEPT:
                    break
                del self.procs[gone]
            try:
                proc = Proc(name, command, cwd)
            except OSError as exc:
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
        newline = args.get("newline", True)
        if not isinstance(newline, bool):
            raise ArgError("newline must be true or false")
        proc.send((text + ("\n" if newline else "")).encode())
        out = proc.read(_wait(args, SEND_WAIT_S))
        return f"{proc.name}: {proc.status()}\n{out or '[no new output]'}"

    def stop(self, args: dict[str, Any]) -> str:
        proc = self._get(args)
        proc.stop()
        out = proc.read(0.0)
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
        for proc in list(self.procs.values()):
            if proc.running:
                proc.stop()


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
        # running with nobody to read or stop it.
        server.shell.close()


def _terminate(_sig: int, _frame: Any) -> None:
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
