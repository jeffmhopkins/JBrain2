"""The agent's background-command server (deploy/coder/shell/shell_mcp.py), loaded by
path like the desktop's: real bash children, so the process-group handling is the real
one, with the waits shortened."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

SHELL = Path(__file__).resolve().parents[2] / "deploy" / "coder" / "shell"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("shell_mcp", SHELL / "shell_mcp.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["shell_mcp"] = module
    spec.loader.exec_module(module)
    return module


sm = _load()


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sm, "QUIET_S", 0.2)
    monkeypatch.setattr(sm, "STOP_GRACE_S", 1.0)


@pytest.fixture(autouse=True)
def _keep_term() -> Iterator[None]:
    # serve() ignores TERM while it cleans up; the test process must get its own back.
    before = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, before)


@pytest.fixture
def shell(tmp_path: Path) -> Iterator[Any]:
    sh = sm.Shell(str(tmp_path))
    yield sh
    sh.close()


def _req(msg_id: Any, method: str, params: Any = None) -> bytes:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return json.dumps(msg).encode() + b"\n"


def _until(pred: Any, timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


# --- running commands -----------------------------------------------------------------


def test_start_returns_the_first_output_and_runs_in_the_cwd(
    shell: Any, tmp_path: Path
) -> None:
    (tmp_path / "sub").mkdir()
    out = shell.start({"command": "pwd; echo $NO_COLOR $TERM", "cwd": "sub", "wait": 5})
    assert out.startswith("Started cmd1: exited with code 0\n")
    assert f"{tmp_path / 'sub'}\n1 dumb" in out


def test_a_server_keeps_running_across_reads_and_takes_input(shell: Any) -> None:
    out = shell.start(
        {
            "command": "echo ready; while read l; do echo got $l; done",
            "name": "repl",
            "wait": 10,
        }
    )
    assert "Started repl: running (pid " in out and "ready" in out
    assert shell.read({"name": "repl"}).endswith("[no new output]")
    assert shell.send({"name": "repl", "input": "one", "wait": 10}).endswith("got one")
    shell.send({"name": "repl", "input": "two", "newline": False, "wait": 0})
    assert "running" in shell.list_({})
    out = shell.stop({"name": "repl"})
    assert out.startswith("repl: killed by signal 15")


def test_read_waits_for_output_then_returns_once_it_goes_quiet(shell: Any) -> None:
    shell.start({"command": "sleep 0.3; echo late; sleep 30", "name": "s", "wait": 0})
    began = time.monotonic()
    out = shell.read({"name": "s", "wait": 10})
    assert out.endswith("late") and time.monotonic() - began < 5


def test_read_gives_up_at_the_wait(shell: Any) -> None:
    shell.start({"command": "sleep 30", "name": "s", "wait": 0})
    began = time.monotonic()
    assert shell.read({"name": "s", "wait": 0.3}).endswith("[no new output]")
    assert 0.25 < time.monotonic() - began < 3


def test_a_flood_keeps_only_the_tail(shell: Any) -> None:
    out = shell.start({"command": "seq 1 100000", "wait": 10})
    assert "earlier bytes skipped]" in out and out.endswith("100000")
    assert len(out) < sm.MAX_READ + 200
    assert shell.read({"name": "cmd1"}).endswith("[no new output]")


def test_colour_codes_and_crlf_are_stripped(shell: Any) -> None:
    out = shell.start({"command": r"printf '\033[31mred\033[0m\r\nok\n'", "wait": 5})
    assert out.endswith("red\nok")


def test_exit_codes_and_signals_are_reported(shell: Any) -> None:
    assert "exited with code 3" in shell.start({"command": "exit 3", "wait": 5})
    shell.start({"command": "kill -9 $$", "name": "k", "wait": 5})
    assert "killed by signal 9" in shell.read({"name": "k"})


def test_stop_kills_the_whole_group_even_a_term_ignoring_child(shell: Any) -> None:
    out = shell.start(
        {
            "command": "trap '' TERM; (trap '' TERM; sleep 60) & echo $!; wait",
            "name": "g",
            "wait": 10,
        }
    )
    child = int(out.splitlines()[-1])
    shell.stop({"name": "g"})
    _until(lambda: not _alive(child))
    assert "killed by signal 9" in shell.read({"name": "g"})


def _alive(pid: int) -> bool:
    # The process can vanish between the probe and the read, which then fails ESRCH.
    try:
        os.kill(pid, 0)
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except (ProcessLookupError, FileNotFoundError):
        return False


def test_stop_signals_a_command_until_it_is_reaped_and_never_after(
    shell: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    kills: list[int] = []
    real = os.killpg

    def spy(pid: int, sig: int) -> None:
        kills.append(sig)
        real(pid, sig)

    monkeypatch.setattr(sm.os, "killpg", spy)
    shell.start({"command": "true", "name": "done", "wait": 5})
    # Exited but not yet reaped, its group id is still its own, so it is signalled.
    assert shell.stop({"name": "done"}).startswith("done: exited with code 0")
    assert kills == [signal.SIGTERM, signal.SIGKILL]
    # Reaped, its pid may be a newer command's group by now: never signalled again.
    shell.stop({"name": "done"})
    assert kills == [signal.SIGTERM, signal.SIGKILL]
    shell.start({"command": "sleep 30", "name": "s", "wait": 0})
    shell.stop({"name": "s"})
    assert kills[2:] == [signal.SIGTERM, signal.SIGKILL]


def test_stop_ends_what_an_exited_command_left_in_its_group(shell: Any) -> None:
    out = shell.start({"command": "sleep 77 & echo $!", "name": "bg", "wait": 10})
    child = int(out.splitlines()[-1])
    assert "bg: exited with code 0" in shell.list_({})
    assert _alive(child)
    shell.stop({"name": "bg"})
    _until(lambda: not _alive(child))


def test_an_evicted_command_takes_its_group_with_it(
    shell: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sm, "MAX_KEPT", 1)
    out = shell.start({"command": "sleep 77 & echo $!", "name": "a", "wait": 10})
    child = int(out.splitlines()[-1])
    shell.start({"command": "true", "name": "b", "wait": 5})
    assert list(shell.procs) == ["b"]
    _until(lambda: not _alive(child))
    out = shell.start({"command": "sleep 77 & echo $!", "name": "b", "wait": 10})
    child = int(out.splitlines()[-1])
    shell.start({"command": "true", "name": "b", "wait": 5})
    _until(lambda: not _alive(child))


def test_a_detached_daemon_does_not_keep_the_command_running(shell: Any) -> None:
    out = shell.start(
        {"command": "setsid sleep 30 & echo $!; echo up", "name": "d", "wait": 10}
    )
    daemon = int(out.splitlines()[1])
    try:
        assert "exited with code 0; a process it started still holds its output" in out
        assert "d: exited with code 0" in shell.list_({})
        began = time.monotonic()
        shell.stop({"name": "d"})
        assert time.monotonic() - began < 2
        assert "already running" not in shell.start(
            {"command": "true", "name": "d", "wait": 5}
        )
    finally:
        os.kill(daemon, signal.SIGKILL)


def test_a_send_to_a_command_that_never_reads_is_refused_not_stuck(
    shell: Any,
) -> None:
    shell.start({"command": "sleep 30", "name": "s", "wait": 0})
    began = time.monotonic()
    with pytest.raises(sm.ArgError, match="not reading its input: only the first"):
        for _ in range(100):
            shell.send({"name": "s", "input": "x" * 4000, "wait": 0})
    with pytest.raises(sm.ArgError, match="only the first 0 of 4001 bytes were sent"):
        shell.send({"name": "s", "input": "x" * 4000, "wait": 0})
    assert time.monotonic() - began < 5
    assert "s: running" in shell.list_({})


def test_reads_never_split_a_character(shell: Any) -> None:
    # Two bytes of a three-byte character, then the third after a pause.
    assert shell.start(
        {
            "command": r"printf 'a\xe2\x82'; sleep 2; printf '\xacb'; sleep 30",
            "name": "u",
            "wait": 10,
        }
    ).endswith("a")
    assert shell.read({"name": "u", "wait": 5}).endswith("\u20acb")


def test_a_skipped_tail_starts_on_a_whole_character(shell: Any) -> None:
    out = shell.start(
        {"command": "python3 -c \"print('\u20ac' * 20000, end='')\"", "wait": 10}
    )
    assert "\ufffd" not in out and out.endswith("\u20ac")


def test_utf8_cut() -> None:
    assert sm._utf8_cut(b"") == 0
    assert sm._utf8_cut(b"ab") == 0
    assert sm._utf8_cut("\u20ac".encode()) == 0
    assert sm._utf8_cut("\u20ac".encode()[:2]) == 2
    assert sm._utf8_cut(b"a\xc3") == 1
    assert sm._utf8_cut(b"a\xf0\x9f\x98") == 3
    assert sm._utf8_cut(b"\x80\x80\x80\x80") == 0


def test_close_stops_what_is_running(tmp_path: Path) -> None:
    sh = sm.Shell(str(tmp_path))
    sh.start({"command": "sleep 60", "name": "a", "wait": 0})
    sh.start({"command": "true", "name": "b", "wait": 2})
    proc = sh.procs["a"].proc
    sh.close()
    assert proc.poll() is not None


# --- refusals -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({}, "command must be a non-empty string"),
        ({"command": "  "}, "command must be a non-empty string"),
        ({"command": "x" * 4001}, "command is over 4000 characters"),
        ({"command": "true", "name": "Bad"}, "name must be lowercase"),
        ({"command": "true", "name": 5}, "name must be a non-empty string"),
        ({"command": "true", "cwd": "nope"}, "cwd is not a directory"),
        ({"command": "true", "wait": "1"}, "wait must be a number"),
        ({"command": "true", "wait": True}, "wait must be a number"),
        ({"command": "true", "wait": float("nan")}, "wait must be a finite number"),
        ({"command": "echo \x00"}, "command has a NUL character"),
        ({"command": "echo \ud800"}, "command is not valid text"),
    ],
)
def test_bad_start_arguments_are_refused(shell: Any, args: Any, message: str) -> None:
    with pytest.raises(sm.ArgError, match=message):
        shell.start(args)
    assert shell.procs == {}


def test_wait_is_clamped(shell: Any) -> None:
    assert sm._wait({"wait": 999}, 0) == sm.MAX_WAIT_S
    assert sm._wait({"wait": -1}, 0) == 0.0


def test_names_are_unique_while_running_and_reused_after(shell: Any) -> None:
    shell.start({"command": "sleep 30", "name": "a", "wait": 0})
    with pytest.raises(sm.ArgError, match="a is already running"):
        shell.start({"command": "true", "name": "a"})
    shell.stop({"name": "a"})
    assert "Started a: exited" in shell.start(
        {"command": "true", "name": "a", "wait": 5}
    )
    shell.start({"command": "true", "wait": 0})
    shell.start({"command": "true", "wait": 0})
    assert {"cmd1", "cmd2"} <= set(shell.procs)


def test_running_commands_are_capped_and_exited_ones_evicted(
    shell: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sm, "MAX_RUNNING", 2)
    monkeypatch.setattr(sm, "MAX_KEPT", 3)
    shell.start({"command": "sleep 30", "name": "r1", "wait": 0})
    shell.start({"command": "sleep 30", "name": "r2", "wait": 0})
    with pytest.raises(sm.ArgError, match="2 commands are running"):
        shell.start({"command": "true"})
    shell.stop({"name": "r2"})
    for name in ("e1", "e2", "e3"):
        shell.start({"command": "true", "name": name, "wait": 5})
    assert list(shell.procs) == ["r1", "e2", "e3"]


def test_a_command_that_cannot_start_is_a_tool_error(
    shell: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise OSError("no bash")

    monkeypatch.setattr(sm.subprocess, "Popen", boom)
    with pytest.raises(sm.ArgError, match="could not start: no bash"):
        shell.start({"command": "true"})


def test_unknown_names_and_bad_input_are_refused(shell: Any) -> None:
    with pytest.raises(
        sm.ArgError, match=r"no command named 'x' \(running or kept: none\)"
    ):
        shell.read({"name": "x"})
    shell.start({"command": "sleep 30", "name": "s", "wait": 0})
    with pytest.raises(sm.ArgError, match="kept: s"):
        shell.stop({"name": "y"})
    for args, message in (
        ({"name": "s", "input": 1}, "input must be a string"),
        ({"name": "s", "input": "x" * 4001}, "input must be a string"),
        (
            {"name": "s", "input": "x", "newline": "yes"},
            "newline must be true or false",
        ),
        ({"name": "s", "input": "\ud800"}, "input is not valid text"),
    ):
        with pytest.raises(sm.ArgError, match=message):
            shell.send(args)


def test_input_to_a_stopped_or_deaf_command_is_refused(shell: Any) -> None:
    shell.start({"command": "true", "name": "t", "wait": 5})
    with pytest.raises(sm.ArgError, match="t is not running"):
        shell.send({"name": "t", "input": "x"})
    shell.start({"command": "exec 0<&-; sleep 30", "name": "deaf", "wait": 0.5})
    with pytest.raises(sm.ArgError, match="deaf is not reading its input"):
        for _ in range(100):
            shell.send({"name": "deaf", "input": "x" * 4000, "wait": 0})


def test_list_when_empty(shell: Any) -> None:
    assert shell.list_({}) == "No background commands."


# --- the MCP wire ---------------------------------------------------------------------


def test_initialize_ping_and_tool_list() -> None:
    server = sm.Server(sm.Shell("/"))
    init = server.handle_line(_req(1, "initialize", {"protocolVersion": "2025-03-26"}))
    assert init["result"]["protocolVersion"] == "2025-03-26"
    init = server.handle_line(_req(2, "initialize", {"protocolVersion": "1999"}))
    assert init["result"]["protocolVersion"] == sm.PROTOCOL_VERSION
    assert server.handle_line(_req(3, "ping")) == {
        "jsonrpc": "2.0",
        "id": 3,
        "result": {},
    }
    tools = server.handle_line(_req(4, "tools/list"))["result"]["tools"]
    assert [t["name"] for t in tools] == ["start", "read", "send", "stop", "list"]
    assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (b"{nope", -32700),
        (b"[]", -32600),
        (b'{"jsonrpc":"2.0","id":1}', -32600),
        (b'{"jsonrpc":"2.0","id":true,"method":"ping"}', -32600),
        (b'{"jsonrpc":"2.0","id":1,"method":"nope"}', -32601),
        (b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[]}', -32602),
        (
            b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"rm"}}',
            -32602,
        ),
    ],
)
def test_malformed_requests_are_errors(line: bytes, code: int) -> None:
    assert sm.Server(sm.Shell("/")).handle_line(line)["error"]["code"] == code


def test_notifications_and_responses_get_no_reply() -> None:
    server = sm.Server(sm.Shell("/"))
    assert (
        server.handle_line(b'{"jsonrpc":"2.0","method":"notifications/initialized"}')
        is None
    )
    assert server.handle_line(b'{"jsonrpc":"2.0","id":1,"result":{}}') is None


def test_tool_calls_answer_with_text_or_a_tool_error(tmp_path: Path) -> None:
    server = sm.Server(sm.Shell(str(tmp_path)))
    ok = server.handle_line(
        _req(
            1,
            "tools/call",
            {"name": "start", "arguments": {"command": "echo hi", "wait": 5}},
        )
    )["result"]
    assert ok["isError"] is False and ok["content"][0]["text"].endswith("hi")
    bad = server.handle_line(_req(2, "tools/call", {"name": "read", "arguments": []}))
    assert bad["result"]["isError"] is True
    listed = server.handle_line(_req(3, "tools/call", {"name": "list"}))["result"]
    assert "cmd1: exited with code 0" in listed["content"][0]["text"]
    refused = server.handle_line(
        _req(4, "tools/call", {"name": "read", "arguments": {}})
    )
    assert refused["result"] == {
        "content": [{"type": "text", "text": "name must be a non-empty string"}],
        "isError": True,
    }


def test_a_fault_of_the_server_is_a_tool_error_not_an_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = sm.Server(sm.Shell(str(tmp_path)))

    def broken(_args: Any) -> str:
        raise RuntimeError("bug")

    monkeypatch.setitem(server._tools, "list", broken)
    reply = server.handle_line(_req(1, "tools/call", {"name": "list"}))
    assert reply["result"] == {
        "content": [{"type": "text", "text": "internal error: RuntimeError"}],
        "isError": True,
    }


def test_serve_skips_blank_and_oversized_lines_and_stops_its_commands(
    tmp_path: Path,
) -> None:
    server = sm.Server(sm.Shell(str(tmp_path)))
    start = _req(
        1, "tools/call", {"name": "start", "arguments": {"command": "sleep 60"}}
    )
    flood = b"x" * (sm.MAX_LINE * 2 + 10) + b"\n"
    out = io.BytesIO()
    sm.serve(io.BytesIO(b"\n" + start + flood + _req(2, "ping")), out, server)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [1, None, 2]
    assert replies[1]["error"]["message"] == "request over the size cap"
    assert server.shell.procs["cmd1"].proc.poll() is not None


def test_an_oversized_last_line_without_a_newline(tmp_path: Path) -> None:
    out = io.BytesIO()
    sm.serve(
        io.BytesIO(b"x" * (sm.MAX_LINE + 5)), out, sm.Server(sm.Shell(str(tmp_path)))
    )
    assert json.loads(out.getvalue())["error"]["code"] == -32600


def test_main_check_and_serve(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert sm.main(["coder-shell-mcp", "--check"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        "start",
        "read",
        "send",
        "stop",
        "list",
    ]
    handlers: dict[int, Any] = {}
    monkeypatch.setattr(
        sm.signal, "signal", lambda sig, fn: handlers.setdefault(sig, fn)
    )
    fake_in = io.TextIOWrapper(io.BytesIO(_req(1, "ping")))
    fake_out = io.TextIOWrapper(io.BytesIO())
    monkeypatch.setattr(sys, "stdin", fake_in)
    monkeypatch.setattr(sys, "stdout", fake_out)
    assert sm.main(["coder-shell-mcp"]) == 0
    assert json.loads(fake_out.buffer.getvalue())["id"] == 1  # type: ignore[attr-defined]
    with pytest.raises(SystemExit):
        handlers[signal.SIGTERM](signal.SIGTERM, None)


def test_term_stops_the_commands_of_the_real_process(tmp_path: Path) -> None:
    proc = subprocess.Popen(
        [sys.executable, str(SHELL / "shell_mcp.py")],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    args = {"command": "echo $$; sleep 60", "wait": 10}
    proc.stdin.write(_req(1, "tools/call", {"name": "start", "arguments": args}))
    proc.stdin.flush()
    reply = json.loads(proc.stdout.readline())
    child = int(reply["result"]["content"][0]["text"].splitlines()[-1])
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(10) == 0
    _until(lambda: not _alive(child))


def test_a_closed_output_while_bash_runs_still_reads_as_running(shell: Any) -> None:
    out = shell.start({"command": "exec >&- 2>&-; sleep 30", "name": "q", "wait": 10})
    assert out == f"Started q: running (pid {shell.procs['q'].proc.pid})"


def test_a_group_already_gone_is_not_an_error(
    shell: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.start({"command": "true", "name": "t", "wait": 5})

    def gone(_pid: int, _sig: int) -> None:
        raise ProcessLookupError

    monkeypatch.setattr(sm.os, "killpg", gone)
    assert shell.stop({"name": "t"}).startswith("t: exited with code 0")


def test_a_command_reaped_behind_popen_is_finished_and_never_signalled(
    shell: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.start({"command": "true", "name": "t", "wait": 5})
    proc = shell.procs["t"]
    os.waitpid(proc.proc.pid, 0)
    proc._code = None
    assert proc.exit_code() == 0
    monkeypatch.setattr(sm.os, "killpg", lambda *_a: pytest.fail("signalled"))
    shell.stop({"name": "t"})
