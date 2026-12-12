#!/usr/bin/python3
"""coder-desktop-mcp: the desktop's agent tools as a stdio MCP server (CODER_SESSIONS_PLAN
C6).

Installed as /usr/local/bin/coder-desktop-mcp in the desktop image. OpenCode starts it as
a local MCP server (C6b adds the config entry), so no tool call ever leaves the sandbox:
`screenshot` reads the virtual display, and `click`, `drag`, `scroll`, `type` and `key`
drive it through xdotool. Python's standard library only, like the relay.

Everything a call carries is model output, so it is validated before it reaches a
command line: coordinates are ints inside the screen, buttons and directions come from
fixed sets, a key combination is built only from allowlisted names, text is capped and
fed to xdotool on stdin, never in argv, and nothing runs through a shell. A call that
fails validation is a tool error the model can read, not a crash.

Transport: newline-delimited JSON-RPC 2.0 on stdin/stdout (MCP's stdio transport). A line
over MAX_LINE is refused and skipped, so a flood costs no more than the cap.
"""

from __future__ import annotations

import base64
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

SERVER_NAME = "coder-desktop"
SERVER_VERSION = "1"
# The newest first: what `initialize` answers when the client asks for one it does not
# list. The tools capability this server offers is the same in all three.
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
PROTOCOL_VERSION = PROTOCOL_VERSIONS[0]

# The launcher (coder_desktop.py) starts Xvfb with this display and with the size its own
# copy of screen_size reads from CODER_DESKTOP_SIZE; the copies are identical (each script
# is installed on its own, so they cannot share an import) and a test holds them to the
# same answers, so the bounds here are always the screen Xvfb drew.
DISPLAY_RE = re.compile(r":[0-9]{1,3}")
SIZE_RE = re.compile(r"([0-9]{3,4})x([0-9]{3,4})")
DEFAULT_DISPLAY = ":99"
DEFAULT_SIZE = (1280, 800)
# What any screen, and so any screenshot, may be. The coder route's own cap (C6b) is the
# one that protects llama-server; this one keeps a misconfigured display from producing
# an image that would be refused there anyway.
MAX_WIDTH = 1920
MAX_HEIGHT = 1200
MAX_PNG_BYTES = 2 * 1024 * 1024

MAX_LINE = 64 * 1024
MAX_TEXT = 1000
MAX_KEY_CHARS = 64
MAX_SCROLL = 20
TOOL_TIMEOUT_S = 15.0
# Fast enough to feel instant, slow enough that a page's key handlers keep up.
TYPE_DELAY_MS = 12

BUTTONS = {"left": 1, "middle": 2, "right": 3}
SCROLL_BUTTONS = {"up": 4, "down": 5, "left": 6, "right": 7}
MODIFIERS = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "super": "super",
    "meta": "super",
    "cmd": "super",
}
# X keysym names a model may press, by the lower-cased spelling it is likely to send.
# A single letter or digit is always allowed; F1-F12 by pattern. Nothing else, so no
# keysym xdotool would map to a command (XF86 media or power keys) can be named.
KEY_NAMES = {
    name.lower(): name
    for name in (
        "Return",
        "Escape",
        "Tab",
        "BackSpace",
        "Delete",
        "Insert",
        "Home",
        "End",
        "Page_Up",
        "Page_Down",
        "Left",
        "Right",
        "Up",
        "Down",
        "space",
        "minus",
        "equal",
        "plus",
        "period",
        "comma",
        "slash",
        "backslash",
        "semicolon",
        "apostrophe",
        "grave",
        "bracketleft",
        "bracketright",
    )
} | {
    "enter": "Return",
    "esc": "Escape",
    "backspace": "BackSpace",
    "del": "Delete",
    "pageup": "Page_Up",
    "pagedown": "Page_Down",
    "arrowleft": "Left",
    "arrowright": "Right",
    "arrowup": "Up",
    "arrowdown": "Down",
}
FKEY_RE = re.compile(r"f([1-9]|1[0-2])")
PLAIN_KEY_RE = re.compile(r"[A-Za-z0-9]")

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class ArgError(ValueError):
    """A tool call's arguments are not acceptable; the message goes back to the model."""


class ToolError(RuntimeError):
    """A tool ran and failed (xdotool or scrot exited non-zero, timed out, or the
    screenshot was not an acceptable PNG)."""


def screen_size(raw: str | None) -> tuple[int, int]:
    """CODER_DESKTOP_SIZE (`1280x800`) as (width, height); a malformed or oversized
    value is the default rather than a wider screen."""
    match = SIZE_RE.fullmatch(raw or "")
    if match is not None:
        width, height = int(match.group(1)), int(match.group(2))
        if 0 < width <= MAX_WIDTH and 0 < height <= MAX_HEIGHT:
            return width, height
    return DEFAULT_SIZE


def screen() -> tuple[str, int, int]:
    """The display and its size, from the launcher's variables; a malformed display
    falls back to the default."""
    display = os.environ.get("CODER_DESKTOP_DISPLAY", DEFAULT_DISPLAY)
    if not DISPLAY_RE.fullmatch(display):
        display = DEFAULT_DISPLAY
    width, height = screen_size(os.environ.get("CODER_DESKTOP_SIZE"))
    return display, width, height


# --- argument validation ------------------------------------------------------------


def _fields(
    args: Any, required: set[str], optional: frozenset[str] | set[str] = frozenset()
) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ArgError("arguments must be an object")
    extra = set(args) - required - optional
    if extra:
        raise ArgError(f"unexpected argument(s): {', '.join(sorted(map(str, extra)))}")
    missing = required - set(args)
    if missing:
        raise ArgError(f"missing argument(s): {', '.join(sorted(missing))}")
    return args


def _int_in(args: dict[str, Any], name: str, upper: int, lower: int = 0) -> int:
    value = args[name]
    # bool is an int subclass: `true` is not a coordinate.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArgError(f"{name} must be an integer")
    if not lower <= value < upper:
        raise ArgError(f"{name} must be in [{lower}, {upper - 1}]")
    return value


def _choice(args: dict[str, Any], name: str, options: dict[str, int], default: str) -> int:
    value = args.get(name, default)
    if not isinstance(value, str) or value not in options:
        raise ArgError(f"{name} must be one of: {', '.join(options)}")
    return options[value]


def _point(args: dict[str, Any], width: int, height: int, x: str = "x", y: str = "y") -> tuple[int, int]:
    return _int_in(args, x, width), _int_in(args, y, height)


def parse_keys(value: Any) -> str:
    """A key combination (`ctrl+l`, `Return`, `ctrl+shift+t`) as the xdotool argument,
    built from allowlisted names only."""
    if not isinstance(value, str) or not value or len(value) > MAX_KEY_CHARS:
        raise ArgError(f"keys must be a string of 1-{MAX_KEY_CHARS} characters")
    parts = value.split("+")
    if len(parts) > 5 or any(not p for p in parts):
        raise ArgError("keys must be up to four modifiers and one key, joined by '+'")
    *mods, key = parts
    out: list[str] = []
    for mod in mods:
        canonical = MODIFIERS.get(mod.lower())
        if canonical is None:
            raise ArgError(f"unknown modifier {mod!r}; use ctrl, alt, shift or super")
        if canonical in out:
            raise ArgError(f"modifier {mod!r} given twice")
        out.append(canonical)
    if PLAIN_KEY_RE.fullmatch(key):
        name = key
    elif FKEY_RE.fullmatch(key.lower()):
        name = key.upper()
    elif key.lower() in KEY_NAMES:
        name = KEY_NAMES[key.lower()]
    else:
        raise ArgError(f"unknown key {key!r}")
    return "+".join([*out, name])


def parse_text(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ArgError("text must be a non-empty string")
    if len(value) > MAX_TEXT:
        raise ArgError(f"text is over {MAX_TEXT} characters; type it in parts")
    for ch in value:
        if not (ch.isprintable() or ch in "\n\t"):
            raise ArgError(f"text carries a control character (U+{ord(ch):04X})")
    return value


# --- PNG check ----------------------------------------------------------------------


def png_size(data: bytes) -> tuple[int, int]:
    """The width and height of a well-formed PNG: the signature, IHDR first, every
    chunk inside the buffer with a matching CRC, IEND last and nothing after it.
    Raises ValueError otherwise. Pixels are not decoded."""
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG")
    pos = len(PNG_SIGNATURE)
    first = True
    size: tuple[int, int] | None = None
    while True:
        if pos + 12 > len(data):
            raise ValueError("PNG chunk runs past the end")
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        end = pos + 12 + length
        if end > len(data):
            raise ValueError("PNG chunk runs past the end")
        body = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : end])
        if zlib.crc32(ctype + body) != crc:
            raise ValueError("PNG chunk CRC mismatch")
        if first:
            if ctype != b"IHDR" or length != 13:
                raise ValueError("PNG does not start with IHDR")
            w, h = struct.unpack(">II", body[:8])
            if w == 0 or h == 0:
                raise ValueError("PNG has an empty dimension")
            size = (w, h)
            first = False
        pos = end
        if ctype == b"IEND":
            if pos != len(data):
                raise ValueError("data after PNG IEND")
            assert size is not None
            return size


# --- tools --------------------------------------------------------------------------

Runner = Callable[[list[str], bytes | None], bytes]


def run_command(argv: list[str], stdin: bytes | None = None) -> bytes:
    """Run one fixed tool binary against the display; its stdout, or ToolError."""
    display, _, _ = screen()
    env = {
        "DISPLAY": display,
        "PATH": "/usr/bin:/bin",
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
    }
    try:
        done = subprocess.run(
            argv,
            input=stdin,
            stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True,
            env=env,
            timeout=TOOL_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"{argv[0]} timed out") from None
    except OSError as exc:
        raise ToolError(f"{argv[0]} could not run ({exc.strerror})") from None
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", "replace").strip()[-200:]
        raise ToolError(f"{argv[0]} exited {done.returncode}: {tail}")
    return done.stdout


class Desktop:
    """The six tools. `run` is injectable so the validation is tested without X."""

    def __init__(self, run: Runner = run_command, tmpdir: str | None = None) -> None:
        self._run = run
        self._tmpdir = tmpdir

    def screenshot(self, args: Any) -> list[dict[str, Any]]:
        _fields(args, set())
        _, width, height = screen()
        with tempfile.TemporaryDirectory(prefix="desktop-shot-", dir=self._tmpdir) as tmp:
            path = Path(tmp) / "shot.png"
            self._run(["scrot", "--overwrite", "--silent", str(path)], None)
            try:
                if path.stat().st_size > MAX_PNG_BYTES:
                    raise ToolError(f"screenshot is over {MAX_PNG_BYTES} bytes")
                data = path.read_bytes()
            except OSError:
                raise ToolError("scrot wrote no screenshot") from None
        try:
            w, h = png_size(data)
        except ValueError as exc:
            raise ToolError(f"screenshot is not a valid PNG ({exc})") from None
        if w > MAX_WIDTH or h > MAX_HEIGHT:
            raise ToolError(f"screenshot is {w}x{h}, over {MAX_WIDTH}x{MAX_HEIGHT}")
        return [
            {"type": "image", "data": base64.b64encode(data).decode(), "mimeType": "image/png"},
            {"type": "text", "text": f"Screenshot {w}x{h}; the screen is {width}x{height}."},
        ]

    def click(self, args: Any) -> list[dict[str, Any]]:
        args = _fields(args, {"x", "y"}, {"button", "double"})
        _, width, height = screen()
        x, y = _point(args, width, height)
        button = _choice(args, "button", BUTTONS, "left")
        double = args.get("double", False)
        if not isinstance(double, bool):
            raise ArgError("double must be true or false")
        argv = ["xdotool", "mousemove", str(x), str(y), "click"]
        if double:
            argv += ["--repeat", "2"]
        self._run([*argv, str(button)], None)
        return _text(f"Clicked at {x},{y}.")

    def drag(self, args: Any) -> list[dict[str, Any]]:
        args = _fields(args, {"from_x", "from_y", "to_x", "to_y"}, {"button"})
        _, width, height = screen()
        x1, y1 = _point(args, width, height, "from_x", "from_y")
        x2, y2 = _point(args, width, height, "to_x", "to_y")
        button = str(_choice(args, "button", BUTTONS, "left"))
        # The pauses let a page see a press, a move and a release as a drag; no
        # `--sync`, which in this xdotool waits forever when the pointer is already there.
        self._run(
            ["xdotool", "mousemove", str(x1), str(y1), "mousedown", button, "sleep", "0.1"]
            + ["mousemove", str(x2), str(y2), "sleep", "0.1", "mouseup", button],
            None,
        )
        return _text(f"Dragged from {x1},{y1} to {x2},{y2}.")

    def scroll(self, args: Any) -> list[dict[str, Any]]:
        args = _fields(args, {"x", "y", "direction"}, {"amount"})
        _, width, height = screen()
        x, y = _point(args, width, height)
        button = _choice(args, "direction", SCROLL_BUTTONS, "down")
        amount = _int_in(args, "amount", MAX_SCROLL + 1, 1) if "amount" in args else 3
        self._run(
            ["xdotool", "mousemove", str(x), str(y)]
            + ["click", "--repeat", str(amount), str(button)],
            None,
        )
        return _text(f"Scrolled {args['direction']} {amount} at {x},{y}.")

    def type(self, args: Any) -> list[dict[str, Any]]:
        args = _fields(args, {"text"})
        text = parse_text(args["text"])
        # On stdin, not argv: a text that starts with `-` or names an xdotool command
        # stays text.
        self._run(
            ["xdotool", "type", "--clearmodifiers", "--delay", str(TYPE_DELAY_MS)]
            + ["--file", "-"],
            text.encode(),
        )
        return _text(f"Typed {len(text)} characters.")

    def key(self, args: Any) -> list[dict[str, Any]]:
        args = _fields(args, {"keys"})
        combo = parse_keys(args["keys"])
        self._run(["xdotool", "key", "--clearmodifiers", combo], None)
        return _text(f"Pressed {combo}.")


def _text(message: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": message}]


def _coord(description: str) -> dict[str, Any]:
    return {"type": "integer", "minimum": 0, "description": description}


def tool_list() -> list[dict[str, Any]]:
    """The tool definitions. C6b records these into the coder route's tool allowlist,
    so a change here is a re-record."""
    _, width, height = screen()
    where = f"Screen pixels; the screen is {width}x{height}, origin top-left."
    button = {"type": "string", "enum": list(BUTTONS), "default": "left"}

    def schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        }

    return [
        {
            "name": "screenshot",
            "description": "Take a PNG screenshot of the desktop (the browser window).",
            "inputSchema": schema({}, []),
        },
        {
            "name": "click",
            "description": f"Move the mouse to a point and click. {where}",
            "inputSchema": schema(
                {
                    "x": _coord("from the left"),
                    "y": _coord("from the top"),
                    "button": button,
                    "double": {"type": "boolean", "default": False},
                },
                ["x", "y"],
            ),
        },
        {
            "name": "drag",
            "description": f"Press a mouse button at one point and release it at another. {where}",
            "inputSchema": schema(
                {
                    "from_x": _coord("start, from the left"),
                    "from_y": _coord("start, from the top"),
                    "to_x": _coord("end, from the left"),
                    "to_y": _coord("end, from the top"),
                    "button": button,
                },
                ["from_x", "from_y", "to_x", "to_y"],
            ),
        },
        {
            "name": "scroll",
            "description": f"Scroll the mouse wheel at a point. {where}",
            "inputSchema": schema(
                {
                    "x": _coord("from the left"),
                    "y": _coord("from the top"),
                    "direction": {"type": "string", "enum": list(SCROLL_BUTTONS)},
                    "amount": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_SCROLL,
                        "default": 3,
                    },
                },
                ["x", "y", "direction"],
            ),
        },
        {
            "name": "type",
            "description": f"Type text into the focused field (at most {MAX_TEXT} characters).",
            "inputSchema": schema(
                {"text": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT}},
                ["text"],
            ),
        },
        {
            "name": "key",
            "description": (
                "Press a key or combination, e.g. Return, Escape, Tab, ctrl+l, ctrl+shift+t, "
                "F5. Modifiers: ctrl, alt, shift, super."
            ),
            "inputSchema": schema(
                {"keys": {"type": "string", "minLength": 1, "maxLength": MAX_KEY_CHARS}},
                ["keys"],
            ),
        },
    ]


# --- JSON-RPC -----------------------------------------------------------------------


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


class Server:
    def __init__(self, desktop: Desktop | None = None) -> None:
        self._desktop = desktop or Desktop()
        self._tools: dict[str, Callable[[Any], list[dict[str, Any]]]] = {
            "screenshot": self._desktop.screenshot,
            "click": self._desktop.click,
            "drag": self._desktop.drag,
            "scroll": self._desktop.scroll,
            "type": self._desktop.type,
            "key": self._desktop.key,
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
            # A response (we send no requests, so it answers nothing) gets no reply.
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
                    # The client's own version when this server speaks it, so a client
                    # that refuses an unknown answer still connects; else the newest.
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
        try:
            content = tool(params.get("arguments", {}))
        except (ArgError, ToolError) as exc:
            return _result(msg_id, {"content": _text(str(exc)), "isError": True})
        return _result(msg_id, {"content": content, "isError": False})


def serve(stdin: IO[bytes], stdout: IO[bytes], server: Server | None = None) -> None:
    server = server or Server()
    while True:
        line = stdin.readline(MAX_LINE + 1)
        if not line:
            return
        if len(line) > MAX_LINE and not line.endswith(b"\n"):
            # Skip the rest of the oversized line, a bounded read at a time.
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


def main(argv: list[str]) -> int:
    if argv[1:] == ["--check"]:
        # The image build loads this file and lists the tools, so a module that does not
        # import fails the build, not the first session.
        sys.stdout.write(json.dumps([t["name"] for t in tool_list()]) + "\n")
        return 0
    serve(sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv))
