"""The desktop's in-sandbox pieces (deploy/coder/desktop; CODER_SESSIONS_PLAN C6a).

Loaded by path, as the image runs them. What is pinned:

- the MCP server (`coder-desktop-mcp`) turns model output into argv only through strict
  validation: integer coordinates inside the screen, buttons and directions from fixed
  sets, key combinations from allowlisted names, capped text sent on stdin, never argv;
  a screenshot is returned only when it is a well-formed PNG under the caps; it speaks
  JSON-RPC over stdio and refuses an oversized line without reading it whole;
- the launcher (`coder-desktop`) binds VNC to loopback with the clipboard off, keeps
  Chromium off /dev/shm and its URL out of the switch list, restarts a dead child with a
  backoff up to a cap, falls back from Chromium's sandbox only in `auto` and only on an
  early exit, and goes down with Xvfb;
- the probe's own PNG check and its reading of Chromium's refusal.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import itertools
import json
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path
from typing import Any

import pytest

DESKTOP = Path(__file__).resolve().parents[2] / "deploy" / "coder" / "desktop"


def _load(name: str, file: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, DESKTOP / file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mcp = _load("desktop_mcp", "desktop_mcp.py")
launcher = _load("coder_desktop", "coder_desktop.py")
probe = _load("desktop_probe", "desktop_probe.py")


def png(width: int = 1280, height: int = 800, extra: bytes = b"") -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body))
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\0" * 4))
        + chunk(b"IEND", b"")
        + extra
    )


class Recorder:
    """Stands in for the command runner: records argv and stdin, and for scrot writes
    the PNG it is given to the path it was asked for."""

    def __init__(
        self, shot: bytes | None = None, error: Exception | None = None
    ) -> None:
        self.calls: list[tuple[list[str], bytes | None]] = []
        self.shot = shot
        self.error = error

    def __call__(self, argv: list[str], stdin: bytes | None) -> bytes:
        self.calls.append((argv, stdin))
        if self.error is not None:
            raise self.error
        if argv[0] == "scrot" and self.shot is not None:
            Path(argv[-1]).write_bytes(self.shot)
        return b""


@pytest.fixture(autouse=True)
def _screen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODER_DESKTOP_DISPLAY", raising=False)
    monkeypatch.delenv("CODER_DESKTOP_SIZE", raising=False)


def _desktop(tmp_path: Path, **kw: Any) -> tuple[Any, Recorder]:
    rec = Recorder(**kw)
    return mcp.Desktop(run=rec, tmpdir=str(tmp_path)), rec


# --- the screen -----------------------------------------------------------------------


def test_screen_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    assert mcp.screen() == (":99", 1280, 800)
    monkeypatch.setenv("CODER_DESKTOP_DISPLAY", ":7")
    monkeypatch.setenv("CODER_DESKTOP_SIZE", "1024x768")
    assert mcp.screen() == (":7", 1024, 768)


@pytest.mark.parametrize("size", ["4000x800", "1280x0800x", "big", "1280x2000"])
def test_a_bad_size_never_widens_the_bounds(
    monkeypatch: pytest.MonkeyPatch, size: str
) -> None:
    monkeypatch.setenv("CODER_DESKTOP_SIZE", size)
    monkeypatch.setenv("CODER_DESKTOP_DISPLAY", "localhost:0; rm")
    assert mcp.screen() == (":99", 1280, 800)


# --- argument validation --------------------------------------------------------------


def test_click_builds_a_fixed_argv(tmp_path: Path) -> None:
    desk, rec = _desktop(tmp_path)
    desk.click({"x": 0, "y": 799})
    desk.click({"x": 1279, "y": 0, "button": "right", "double": True})
    assert rec.calls == [
        (["xdotool", "mousemove", "0", "799", "click", "1"], None),
        (["xdotool", "mousemove", "1279", "0", "click", "--repeat", "2", "3"], None),
    ]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"x": 1280, "y": 0}, "x must be in [0, 1279]"),
        ({"x": -1, "y": 0}, "x must be in"),
        ({"x": 0, "y": 800}, "y must be in [0, 799]"),
        ({"x": 1.5, "y": 0}, "x must be an integer"),
        ({"x": True, "y": 0}, "x must be an integer"),
        ({"x": "10", "y": 0}, "x must be an integer"),
        ({"x": 1}, "missing argument(s): y"),
        ({"x": 1, "y": 1, "cmd": "sh"}, "unexpected argument(s): cmd"),
        ({"x": 1, "y": 1, "button": "back"}, "button must be one of"),
        ({"x": 1, "y": 1, "double": "yes"}, "double must be true or false"),
        ([1, 2], "arguments must be an object"),
    ],
)
def test_click_refuses_bad_arguments(tmp_path: Path, args: Any, message: str) -> None:
    desk, rec = _desktop(tmp_path)
    with pytest.raises(mcp.ArgError) as err:
        desk.click(args)
    assert message in str(err.value)
    assert rec.calls == []


def test_drag_and_scroll(tmp_path: Path) -> None:
    desk, rec = _desktop(tmp_path)
    desk.drag({"from_x": 1, "from_y": 2, "to_x": 3, "to_y": 4, "button": "middle"})
    desk.scroll({"x": 5, "y": 6, "direction": "up"})
    desk.scroll({"x": 5, "y": 6, "direction": "right", "amount": 20})
    assert [argv for argv, _ in rec.calls] == [
        [
            *("xdotool", "mousemove", "1", "2", "mousedown", "2", "sleep", "0.1"),
            *("mousemove", "3", "4", "sleep", "0.1", "mouseup", "2"),
        ],
        ["xdotool", "mousemove", "5", "6", "click", "--repeat", "3", "4"],
        ["xdotool", "mousemove", "5", "6", "click", "--repeat", "20", "7"],
    ]


@pytest.mark.parametrize(
    "args",
    [
        {"x": 5, "y": 6, "direction": "sideways"},
        {"x": 5, "y": 6, "direction": "up", "amount": 0},
        {"x": 5, "y": 6, "direction": "up", "amount": 21},
        {"x": 5, "y": 6},
    ],
)
def test_scroll_refuses_bad_arguments(tmp_path: Path, args: dict[str, Any]) -> None:
    desk, _ = _desktop(tmp_path)
    with pytest.raises(mcp.ArgError):
        desk.scroll(args)


def test_drag_checks_both_points(tmp_path: Path) -> None:
    desk, _ = _desktop(tmp_path)
    with pytest.raises(mcp.ArgError, match="to_y"):
        desk.drag({"from_x": 1, "from_y": 2, "to_x": 3, "to_y": 9000})


def test_text_goes_on_stdin_never_argv(tmp_path: Path) -> None:
    desk, rec = _desktop(tmp_path)
    text = "--help $(id); `reboot`\nnext line\ttab é"
    assert desk.type({"text": text})[0]["text"] == f"Typed {len(text)} characters."
    ((argv, stdin),) = rec.calls
    assert argv == [
        "xdotool",
        "type",
        "--clearmodifiers",
        "--delay",
        "12",
        "--file",
        "-",
    ]
    assert stdin == text.encode()


@pytest.mark.parametrize(
    "text",
    ["", "x" * 1001, "bell\x07", "esc\x1b[2J", "nul\x00", "\r", 5, None],
)
def test_text_is_capped_and_has_no_control_characters(
    tmp_path: Path, text: Any
) -> None:
    desk, rec = _desktop(tmp_path)
    with pytest.raises(mcp.ArgError):
        desk.type({"text": text})
    assert rec.calls == []


@pytest.mark.parametrize(
    ("keys", "want"),
    [
        ("Return", "Return"),
        ("enter", "Return"),
        ("ctrl+l", "ctrl+l"),
        ("Control+Shift+T", "ctrl+shift+T"),
        ("cmd+a", "super+a"),
        ("alt+F4", "alt+F4"),
        ("f12", "F12"),
        ("ctrl+alt+shift+super+Page_Down", "ctrl+alt+shift+super+Page_Down"),
        ("ArrowLeft", "Left"),
        ("ctrl+bracketleft", "ctrl+bracketleft"),
    ],
)
def test_key_combinations_from_allowlisted_names(
    tmp_path: Path, keys: str, want: str
) -> None:
    desk, rec = _desktop(tmp_path)
    desk.key({"keys": keys})
    assert rec.calls == [(["xdotool", "key", "--clearmodifiers", want], None)]


@pytest.mark.parametrize(
    "keys",
    [
        "",
        "XF86PowerOff",
        "F13",
        "ctrl+",
        "+a",
        "ctrl+ctrl+a",
        "hyper+a",
        "ctrl+l type hello",
        "a+b+c+d+e+f",
        "x" * 65,
        "--help",
        "é",
        5,
    ],
)
def test_key_refuses_anything_else(tmp_path: Path, keys: Any) -> None:
    desk, rec = _desktop(tmp_path)
    with pytest.raises(mcp.ArgError):
        desk.key({"keys": keys})
    assert rec.calls == []


# --- screenshots ----------------------------------------------------------------------


def test_a_screenshot_is_a_checked_png(tmp_path: Path) -> None:
    data = png()
    desk, rec = _desktop(tmp_path, shot=data)
    image, note = desk.screenshot({})
    assert image == {
        "type": "image",
        "data": base64.b64encode(data).decode(),
        "mimeType": "image/png",
    }
    assert note["text"] == "Screenshot 1280x800; the screen is 1280x800."
    ((argv, _),) = rec.calls
    assert argv[:3] == ["scrot", "--overwrite", "--silent"]
    # Taken into a private directory that is gone afterwards.
    assert not Path(argv[-1]).exists()


@pytest.mark.parametrize(
    ("shot", "message"),
    [
        (None, "wrote no screenshot"),
        (b"GIF89a", "not a valid PNG"),
        (png(extra=b"trailing"), "data after PNG IEND"),
        (png(2000, 800), "over 1920x1200"),
        (b"\x89PNG\r\n\x1a\n" + b"\0" * (2 * 1024 * 1024), "over 2097152 bytes"),
    ],
)
def test_a_bad_screenshot_is_a_tool_error(
    tmp_path: Path, shot: bytes | None, message: str
) -> None:
    desk, _ = _desktop(tmp_path, shot=shot)
    with pytest.raises(mcp.ToolError, match=message.replace("(", r"\(")):
        desk.screenshot({})


def test_screenshot_takes_no_arguments(tmp_path: Path) -> None:
    desk, _ = _desktop(tmp_path, shot=png())
    with pytest.raises(mcp.ArgError):
        desk.screenshot({"path": "/etc/passwd"})


def _corrupt_crc(data: bytes) -> bytes:
    return data[:29] + bytes([data[29] ^ 1]) + data[30:]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x89PNG\r\n\x1a\n",
        _corrupt_crc(png()),
        png()[:-6],
        png(0, 10),
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 0)
        + b"IDAT"
        + struct.pack(">I", zlib.crc32(b"IDAT")),
        b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 2**31) + b"IHDR" + b"\0" * 8,
    ],
)
def test_png_check_refuses_malformed_files(data: bytes) -> None:
    with pytest.raises(ValueError):
        mcp.png_size(data)
    assert probe.png_size(data) is None


def test_both_png_checks_agree_on_a_good_file() -> None:
    assert mcp.png_size(png(640, 480)) == (640, 480)
    assert probe.png_size(png(640, 480)) == (640, 480)
    assert probe.png_size(png(extra=b"x")) is None
    assert probe.png_size(png()[:-12]) is None


# --- the command runner ---------------------------------------------------------------


def test_the_runner_uses_a_fixed_environment(tmp_path: Path) -> None:
    script = tmp_path / "show-env"
    script.write_text("#!/bin/sh\nenv | sort\n")
    script.chmod(0o755)
    out = mcp.run_command([str(script)]).decode()
    assert "DISPLAY=:99\n" in out and "PATH=/usr/bin:/bin\n" in out


def test_the_runner_reports_failures(tmp_path: Path) -> None:
    script = tmp_path / "fail"
    script.write_text("#!/bin/sh\necho 'cannot open display' >&2\nexit 3\n")
    script.chmod(0o755)
    with pytest.raises(mcp.ToolError, match="exited 3: cannot open display"):
        mcp.run_command([str(script)], b"input")
    with pytest.raises(mcp.ToolError, match="could not run"):
        mcp.run_command([str(tmp_path / "missing")])


def test_the_runner_times_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "slow"
    script.write_text("#!/bin/sh\nsleep 5\n")
    script.chmod(0o755)
    monkeypatch.setattr(mcp, "TOOL_TIMEOUT_S", 0.2)
    with pytest.raises(mcp.ToolError, match="timed out"):
        mcp.run_command([str(script)])


# --- JSON-RPC -------------------------------------------------------------------------


def _serve(
    tmp_path: Path, *lines: bytes, shot: bytes | None = None
) -> list[dict[str, Any]]:
    server = mcp.Server(mcp.Desktop(run=Recorder(shot=shot), tmpdir=str(tmp_path)))
    out = io.BytesIO()
    mcp.serve(io.BytesIO(b"".join(lines)), out, server)
    return [json.loads(ln) for ln in out.getvalue().splitlines()]


def _req(msg_id: Any, method: str, params: Any = None) -> bytes:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return json.dumps(msg).encode() + b"\n"


def test_initialize_list_and_call(tmp_path: Path) -> None:
    replies = _serve(
        tmp_path,
        _req(1, "initialize", {"protocolVersion": "2025-06-18"}),
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n',
        b"\n",
        _req(2, "tools/list"),
        _req("c", "tools/call", {"name": "click", "arguments": {"x": 1, "y": 2}}),
        _req(4, "tools/call", {"name": "click", "arguments": {"x": 9999, "y": 2}}),
        _req(5, "tools/call", {"name": "screenshot"}),
        _req(6, "ping"),
        shot=png(),
    )
    assert [r["id"] for r in replies] == [1, 2, "c", 4, 5, 6]
    assert replies[0]["result"]["serverInfo"]["name"] == "coder-desktop"
    tools = replies[1]["result"]["tools"]
    assert [t["name"] for t in tools] == [
        "screenshot",
        "click",
        "drag",
        "scroll",
        "type",
        "key",
    ]
    assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)
    assert replies[2]["result"] == {
        "content": [{"type": "text", "text": "Clicked at 1,2."}],
        "isError": False,
    }
    assert replies[3]["result"]["isError"] is True
    assert "x must be in" in replies[3]["result"]["content"][0]["text"]
    assert replies[4]["result"]["content"][0]["type"] == "image"
    assert replies[5]["result"] == {}


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (b"{nope\n", -32700),
        (b"[1,2]\n", -32600),
        (b'{"jsonrpc":"1.0","id":1,"method":"ping"}\n', -32600),
        (b'{"jsonrpc":"2.0","id":1}\n', -32600),
        (b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n', -32600),
        (b'{"jsonrpc":"2.0","id":[1],"method":"ping"}\n', -32600),
        (_req(1, "resources/list"), -32601),
        (_req(1, "tools/call", {"name": "shell", "arguments": {}}), -32602),
        (_req(1, "tools/call", {"arguments": {}}), -32602),
        (_req(1, "tools/call", ["click"]), -32602),
    ],
)
def test_protocol_errors(tmp_path: Path, line: bytes, code: int) -> None:
    (reply,) = _serve(tmp_path, line)
    assert reply["error"]["code"] == code


def test_responses_and_notifications_get_no_reply(tmp_path: Path) -> None:
    assert (
        _serve(
            tmp_path,
            b'{"jsonrpc":"2.0","id":9,"result":{}}\n',
            b'{"jsonrpc":"2.0","id":9,"error":{"code":1}}\n',
            b'{"jsonrpc":"2.0","method":"tools/call","params":{"name":"click"}}\n',
        )
        == []
    )


def test_a_tool_failure_is_a_tool_error_result(tmp_path: Path) -> None:
    server = mcp.Server(
        mcp.Desktop(run=Recorder(error=mcp.ToolError("xdotool timed out")))
    )
    reply = server.handle_line(
        _req(1, "tools/call", {"name": "key", "arguments": {"keys": "a"}})
    )
    assert reply["result"] == {
        "content": [{"type": "text", "text": "xdotool timed out"}],
        "isError": True,
    }


def test_an_oversized_line_is_refused_and_skipped(tmp_path: Path) -> None:
    huge = b'{"jsonrpc":"2.0","id":1,"method":"' + b"a" * (3 * mcp.MAX_LINE) + b'"}\n'
    replies = _serve(tmp_path, huge, _req(2, "ping"))
    assert replies[0]["error"]["message"] == "request over the size cap"
    assert replies[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    # A truncated final line with no newline is refused too.
    assert _serve(tmp_path, b"x" * (mcp.MAX_LINE + 5))[0]["error"]["code"] == -32600


def test_main_check_and_serve(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert mcp.main(["coder-desktop-mcp", "--check"]) == 0
    assert "screenshot" in json.loads(capsys.readouterr().out)
    fake_in = io.TextIOWrapper(io.BytesIO(_req(1, "ping")))
    fake_out = io.TextIOWrapper(io.BytesIO())
    monkeypatch.setattr(sys, "stdin", fake_in)
    monkeypatch.setattr(sys, "stdout", fake_out)
    assert mcp.main(["coder-desktop-mcp"]) == 0
    assert json.loads(fake_out.buffer.getvalue()) == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {},
    }  # type: ignore[attr-defined]


# --- the launcher ---------------------------------------------------------------------


def test_vnc_is_loopback_only_with_no_clipboard() -> None:
    argv = launcher.vnc_argv(":99")
    pairs = list(itertools.pairwise(argv))
    assert ("-listen", "127.0.0.1") in pairs and ("-rfbport", "5900") in pairs
    for flag in (
        "-localhost",
        "-noipv6",
        "-nocmds",
        "-noclipboard",
        "-nosetclipboard",
        "-nosel",
    ):
        assert flag in argv


def test_xvfb_has_no_tcp_listener() -> None:
    argv = launcher.xvfb_argv(":99")
    assert argv[:2] == ["Xvfb", ":99"] and "1280x800x24" in argv
    assert ("-nolisten", "tcp") in list(itertools.pairwise(argv))


def test_chromium_flags(tmp_path: Path) -> None:
    sandboxed = launcher.chromium_argv("--evil-switch", True, tmp_path)
    assert "--disable-dev-shm-usage" in sandboxed and "--no-sandbox" not in sandboxed
    assert f"--user-data-dir={tmp_path}" in sandboxed
    # The URL after `--`: never read as a switch.
    assert sandboxed[-2:] == ["--", "--evil-switch"]
    assert "--no-sandbox" in launcher.chromium_argv("about:blank", False, tmp_path)


def test_the_profile_lives_under_the_state_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", "/home/coder/.local/state")
    assert (
        str(launcher.chromium_profile())
        == "/home/coder/.local/state/coder-desktop/chromium"
    )
    monkeypatch.delenv("XDG_STATE_HOME")
    assert launcher.chromium_profile().parts[-2:] == ("coder-desktop", "chromium")


def test_dead_profile_locks_are_cleared(tmp_path: Path) -> None:
    (tmp_path / "SingletonLock").symlink_to("otherhost-123")
    (tmp_path / "SingletonCookie").write_text("x")
    (tmp_path / "Preferences").write_text("{}")
    launcher.clear_profile_locks(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Preferences"]


@pytest.mark.parametrize(
    "argv",
    [
        ["--url", "javascript:alert(1)"],
        ["--url", "-x"],
        ["--url", "http://a b"],
        ["--sandbox", "maybe"],
    ],
)
def test_args_are_validated(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        launcher.parse_args(argv)


def test_a_bad_display_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launcher, "DISPLAY", "host:0")
    with pytest.raises(SystemExit):
        launcher.parse_args([])


def test_check_prints_the_chromium_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert launcher.main(["--check", "--url", "file:///tmp/x.html"]) == 0
    assert capsys.readouterr().out.strip().endswith("-- file:///tmp/x.html")


class FakeProc:
    pids = iter(range(100, 10_000))

    def __init__(self, argv: list[str]) -> None:
        self.argv = argv
        self.pid = next(FakeProc.pids)
        self.returncode: int | None = None
        self.stderr = io.BytesIO(b"started\n")

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            self.returncode = -15
        return self.returncode


class Box:
    def __init__(
        self, tmp_path: Path, mode: str = "auto", x_ready: bool = True
    ) -> None:
        self.now = 0.0
        self.procs: list[FakeProc] = []
        self.ready = x_ready
        self.killed: list[tuple[int, int]] = []
        self.desktop = launcher.Desktop(
            "about:blank",
            mode,
            spawn=self.spawn,
            clock=lambda: self.now,
            sleep=self.sleep,
            x_ready=lambda: self.ready,
            status_file=tmp_path / "run" / "status.json",
            profile=tmp_path / "profile",
        )
        self.status_file = tmp_path / "run" / "status.json"

    def spawn(self, argv: list[str]) -> FakeProc:
        proc = FakeProc(argv)
        self.procs.append(proc)
        return proc

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def latest(self, name: str) -> FakeProc:
        return [p for p in self.procs if p.argv[0] == name][-1]

    def status(self) -> dict[str, Any]:
        return json.loads(self.status_file.read_text())


def test_start_order_and_status(tmp_path: Path) -> None:
    box = Box(tmp_path)
    assert box.desktop.start()
    assert [p.argv[0] for p in box.procs] == [
        "Xvfb",
        "matchbox-window-manager",
        "x11vnc",
        "chromium",
    ]
    status = box.status()
    assert status["vnc_port"] == 5900 and status["chromium_sandbox"] is True
    assert all(c["running"] for c in status["children"].values())
    assert (tmp_path / "profile").is_dir()


def test_start_fails_when_xvfb_never_comes(tmp_path: Path) -> None:
    box = Box(tmp_path, x_ready=False)
    assert box.desktop.start() is False
    assert [p.argv[0] for p in box.procs] == ["Xvfb"]
    assert box.now >= launcher.X_START_TIMEOUT_S


def test_start_fails_when_xvfb_dies_first(tmp_path: Path) -> None:
    box = Box(tmp_path, x_ready=False)

    def dead(argv: list[str]) -> FakeProc:
        proc = box.spawn(argv)
        proc.returncode = 1
        return proc

    box.desktop._spawn = dead
    assert box.desktop.start() is False
    assert box.now == 0


def test_a_dead_child_is_restarted_with_a_backoff_then_given_up(tmp_path: Path) -> None:
    box = Box(tmp_path, mode="on")
    box.desktop.start()
    starts = 0
    for _ in range(launcher.MAX_RESTARTS + 1):
        box.latest("x11vnc").returncode = 1
        assert box.desktop.tick()
        box.now += 60
        assert box.desktop.tick()
        starts = len([p for p in box.procs if p.argv[0] == "x11vnc"])
    vnc = box.status()["children"]["vnc"]
    assert vnc["gave_up"] is True and vnc["restarts"] == launcher.MAX_RESTARTS
    assert starts == launcher.MAX_RESTARTS + 1
    # A given-up child is left alone.
    box.now += 600
    assert box.desktop.tick()
    assert len([p for p in box.procs if p.argv[0] == "x11vnc"]) == starts


def test_the_backoff_holds_a_restart(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.desktop.start()
    box.latest("matchbox-window-manager").returncode = 0
    box.desktop.tick()
    assert len([p for p in box.procs if p.argv[0] == "matchbox-window-manager"]) == 1
    box.now += launcher.RESTART_BACKOFF_S[0]
    box.desktop.tick()
    assert len([p for p in box.procs if p.argv[0] == "matchbox-window-manager"]) == 2


def test_auto_falls_back_from_the_sandbox_on_an_early_exit_only(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.desktop.start()
    box.now += 1
    first = box.latest("chromium")
    first.returncode = 1
    box.desktop.tick()
    second = box.latest("chromium")
    assert "--no-sandbox" not in first.argv and "--no-sandbox" in second.argv
    status = box.status()
    assert status["chromium_sandbox"] is False
    assert "within 10s of a sandboxed start" in status["fallback_reason"]
    assert status["children"]["chromium"]["restarts"] == 0
    # Unsandboxed now: a later crash is a plain restart, never a second fall-back.
    box.now += 100
    second.returncode = 1
    box.desktop.tick()
    assert box.status()["children"]["chromium"]["restarts"] == 1


@pytest.mark.parametrize("mode", ["on", "off"])
def test_on_and_off_never_switch(tmp_path: Path, mode: str) -> None:
    box = Box(tmp_path, mode=mode)
    box.desktop.start()
    box.latest("chromium").returncode = 1
    box.desktop.tick()
    box.now += 5
    box.desktop.tick()
    sandboxed = [
        ("--no-sandbox" not in p.argv) for p in box.procs if p.argv[0] == "chromium"
    ]
    assert sandboxed == [mode == "on"] * 2
    assert box.status()["fallback_reason"] is None


def test_a_late_sandboxed_crash_does_not_fall_back(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.desktop.start()
    box.now += launcher.EARLY_EXIT_S + 1
    box.latest("chromium").returncode = 1
    box.desktop.tick()
    assert box.status()["chromium_sandbox"] is True


def test_the_desktop_goes_down_with_xvfb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = Box(tmp_path)
    box.desktop.start()
    box.latest("Xvfb").returncode = 1
    assert box.desktop.tick() is False
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(launcher.os, "killpg", lambda pid, sig: sent.append((pid, sig)))
    box.desktop.stop()
    # Every child still running is signalled, the newest first.
    assert [pid for pid, _ in sent] == [
        box.latest(n).pid for n in ("chromium", "x11vnc", "matchbox-window-manager")
    ]


def test_stop_kills_a_child_that_ignores_sigterm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = Box(tmp_path)
    box.desktop.start()
    stubborn = box.latest("chromium")
    calls: list[float | None] = []

    def wait(timeout: float | None = None) -> int:
        calls.append(timeout)
        if timeout is not None:
            raise subprocess.TimeoutExpired("chromium", timeout)
        stubborn.returncode = -9
        return -9

    stubborn.wait = wait  # type: ignore[method-assign]
    sent: list[int] = []
    monkeypatch.setattr(launcher.os, "killpg", lambda pid, sig: sent.append(sig))
    box.desktop.stop()
    assert stubborn.returncode == -9 and launcher.signal.SIGKILL in sent


def test_tail_keeps_only_the_end() -> None:
    tail = launcher.Tail(io.BytesIO(b"x" * 5000 + b"END"))
    for _ in range(100):
        if tail.text().endswith("END"):
            break
        time.sleep(0.01)
    assert tail.text().endswith("END") and len(tail.text()) == launcher.STDERR_TAIL


# --- the probe's helpers --------------------------------------------------------------


def test_reason_line_finds_chromium_s_refusal() -> None:
    tail = (
        "[1:1:ERROR:zygote_host_impl_linux.cc] No usable sandbox! If this is a Debian\n"
        "[2:2:ERROR:crashpad] incorrect payload size 0\n"
    )
    assert probe.reason_line(tail).endswith("No usable sandbox! If this is a Debian")
    assert probe.reason_line("a\nlast line\n") == "last line"
    assert probe.reason_line("") == ""


def test_the_probe_page_writes_what_it_saw_into_its_title() -> None:
    assert (
        f"{probe.MARK}:clicked" in probe.PAGE and f"{probe.MARK}:typed:" in probe.PAGE
    )
