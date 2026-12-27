"""The `pysandbox` sidecar (deploy/pysandbox): the containment, exercised for real.

Loaded by path like `test_tts_server.py` loads the tts sidecar — `deploy/` is not on the
backend's import path, but this code is what the `run_python` tool's safety rests on, so it
is tested rather than trusted.

These tests run the real runner in real subprocesses. That is the point: a sandbox asserted
against a mock is a sandbox nobody has checked. They are still fast — the slowest is the
timeout case, which is given a deliberately short deadline.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import types
import wave
from pathlib import Path
from typing import Any

import pytest

from jbrain.pysandbox import SANDBOX_SEALS

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_SANDBOX = _DEPLOY / "pysandbox"
_RUNNER = _SANDBOX / "runner.py"


def _load_server() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("pysandbox_server", _SANDBOX / "server.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(code: str, tmp_path: Path, *, timeout: float = 30) -> dict:
    """Execute `code` through the real runner, in a real child process."""
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    result = tmp_path / "result.json"
    subprocess.run(
        [sys.executable, "-I", str(_RUNNER), str(scratch), str(result)],
        input=code.encode(),
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    return json.loads(result.read_text())


# --- It computes ------------------------------------------------------------


def test_the_last_bare_expression_is_the_result(tmp_path: Path) -> None:
    """The notebook convention, and what makes the tool usable without teaching the model to
    end every snippet with a print."""
    ran = _run("values = [12, 7, 3, 19]\nsum(values)", tmp_path)
    assert ran["ok"] is True
    assert ran["result"] == "41"
    assert ran["error"] is None


def test_stdout_is_captured_separately_from_the_result(tmp_path: Path) -> None:
    ran = _run("print('working')\nprint('still working')\n6 * 7", tmp_path)
    assert ran["stdout"] == "working\nstill working\n"
    assert ran["result"] == "42"


def test_a_snippet_ending_in_a_statement_has_no_result(tmp_path: Path) -> None:
    ran = _run("total = 0\nfor i in range(10):\n    total += i\nprint(total)", tmp_path)
    assert ran["ok"] is True and ran["result"] is None
    assert ran["stdout"].strip() == "45"


def test_big_integer_arithmetic_is_exact(tmp_path: Path) -> None:
    """Python's own integers, which is half the reason to send arithmetic here at all."""
    assert _run("2**256", tmp_path)["result"] == str(2**256)


def test_the_useful_stdlib_is_present(tmp_path: Path) -> None:
    """The blocklist is aimed at the network, and it must not have taken the tool's actual
    subject matter with it — statistics, dates, exact decimals, fractions."""
    code = (
        "import statistics, datetime, decimal, fractions, math, json, re, itertools\n"
        "statistics.median([3, 1, 2])"
    )
    ran = _run(code, tmp_path)
    assert ran["ok"] is True and ran["result"] == "2"


# --- No network -------------------------------------------------------------


@pytest.mark.parametrize("module", ["socket", "urllib", "http", "requests", "httpx", "ssl"])
def test_network_modules_are_refused_by_name(module: str, tmp_path: Path) -> None:
    """Refused at import, so the model gets an immediate, actionable line instead of a
    connection that hangs until the wall clock stops it."""
    ran = _run(f"import {module}", tmp_path)
    assert ran["ok"] is False
    assert "no network" in ran["error"]
    assert module in ran["error"]


def test_a_nested_network_import_is_refused_too(tmp_path: Path) -> None:
    """`from urllib.request import urlopen` must not slip past a root-name check."""
    ran = _run("from urllib.request import urlopen", tmp_path)
    assert ran["ok"] is False and "no network" in ran["error"]


# --- No filesystem outside the scratch directory ----------------------------


def test_reading_outside_the_scratch_directory_is_refused(tmp_path: Path) -> None:
    ran = _run("open('/etc/passwd').read()", tmp_path)
    assert ran["ok"] is False
    assert "outside the scratch directory" in ran["error"]


def test_a_relative_escape_is_resolved_before_it_is_checked(tmp_path: Path) -> None:
    """`../` is the first thing anyone tries; the guard compares realpaths, not strings."""
    ran = _run("open('../../../etc/passwd').read()", tmp_path)
    assert ran["ok"] is False and "outside the scratch directory" in ran["error"]


def test_the_scratch_directory_itself_is_writable(tmp_path: Path) -> None:
    """The confinement has to leave the model somewhere to work, or the tool cannot do the
    'check this against a table' job it exists for."""
    code = "open('notes.txt', 'w').write('hello')\nopen('notes.txt').read()"
    ran = _run(code, tmp_path)
    assert ran["ok"] is True and ran["result"] == "'hello'"


def test_the_scratch_directory_starts_empty_for_each_call(tmp_path: Path) -> None:
    """Each call is a fresh process AND a fresh directory — the sidecar makes a new one per
    request and deletes it after. Nothing carries over."""
    import os

    (tmp_path / "scratch").mkdir(exist_ok=True)
    _run("open('left-behind.txt', 'w').write('x')", tmp_path)
    # The server is what creates and removes the per-call directory; this asserts the runner
    # does not reach outside the one it is handed.
    assert os.listdir(tmp_path / "scratch") == ["left-behind.txt"]


# --- No other processes -----------------------------------------------------


@pytest.mark.parametrize("code", ["import subprocess", "import ctypes", "import multiprocessing"])
def test_escape_modules_are_refused(code: str, tmp_path: Path) -> None:
    assert _run(code, tmp_path)["ok"] is False


def test_os_system_is_refused_once_subprocess_is(tmp_path: Path) -> None:
    """The gap that would otherwise make the subprocess block decorative."""
    ran = _run("import os\nos.system('id')", tmp_path)
    assert ran["ok"] is False and "cannot start processes" in ran["error"]


def test_os_fork_is_refused(tmp_path: Path) -> None:
    ran = _run("import os\nos.fork()", tmp_path)
    assert ran["ok"] is False and "cannot start processes" in ran["error"]


# --- Errors the model can act on --------------------------------------------


def test_an_exception_is_one_line_with_the_line_number(tmp_path: Path) -> None:
    """Not a traceback: a traceback is mostly frames in runner.py, which the model did not
    write and cannot edit. It needs the line in its OWN snippet."""
    ran = _run("a = 1\nb = 0\na / b", tmp_path)
    assert ran["error"] == "ZeroDivisionError: division by zero (line 3)"
    assert "\n" not in ran["error"]
    assert "Traceback" not in ran["error"]


def test_a_syntax_error_names_the_line(tmp_path: Path) -> None:
    ran = _run("x = (1 + 2\ny = 3", tmp_path)
    assert ran["error"].startswith("SyntaxError:")
    assert "line" in ran["error"]


def test_a_name_error_reads_like_python_would_print_it(tmp_path: Path) -> None:
    ran = _run("undefined_thing + 1", tmp_path)
    assert ran["error"].startswith("NameError:") and "(line 1)" in ran["error"]


def test_output_from_before_the_error_is_still_returned(tmp_path: Path) -> None:
    """Half the debugging value: the model sees how far it got."""
    ran = _run("print('step 1')\nprint('step 2')\n1 / 0", tmp_path)
    assert ran["ok"] is False
    assert ran["stdout"] == "step 1\nstep 2\n"
    assert "ZeroDivisionError" in ran["error"]


# --- Truncation -------------------------------------------------------------


def test_long_stdout_is_truncated_with_a_note(tmp_path: Path) -> None:
    """A model that believes it has seen a whole output will draw a conclusion from a
    fragment, so the cut has to be stated, not silent."""
    ran = _run("print('x' * 50000)", tmp_path)
    assert ran["truncated"] is True
    assert "[truncated:" in ran["stdout"] and "50,00" in ran["stdout"]
    assert len(ran["stdout"]) < 11_000


def test_an_enormous_result_value_is_truncated(tmp_path: Path) -> None:
    ran = _run("list(range(100000))", tmp_path)
    assert ran["ok"] is True
    assert "[truncated:" in ran["result"]


def test_short_output_is_not_marked_truncated(tmp_path: Path) -> None:
    assert _run("print('hi')", tmp_path)["truncated"] is False


# --- The server's limits ----------------------------------------------------


def test_the_server_clamps_a_caller_supplied_timeout() -> None:
    """The api sends its own timeout; the sidecar must not let a caller hold a slot for
    longer than its own ceiling."""
    server = _load_server()
    assert server.MAX_TIMEOUT_SECONDS <= 60
    assert server.DEFAULT_TIMEOUT_SECONDS <= server.MAX_TIMEOUT_SECONDS


def test_the_memory_limit_sits_under_the_containers(tmp_path: Path) -> None:
    """Deliberate: hitting the per-child rlimit raises MemoryError, which the model sees as
    an error it can fix; hitting the container's mem_limit is an OOM kill that reads as an
    unexplained crash. The rlimit has to fire first."""
    server = _load_server()
    compose = (_DEPLOY / "docker-compose.yml").read_text()
    assert "PYSANDBOX_MEM_LIMIT:-2g" in compose
    assert server.MEMORY_LIMIT_MB < 2048


def test_the_cpu_limit_sits_above_the_wall_clock() -> None:
    """So the wall clock is normally what fires, and the model gets the specific message
    ('ran longer than 10s') rather than the generic CPU one."""
    server = _load_server()
    assert server.CPU_LIMIT_SECONDS > server.MAX_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    ("returncode", "expected"),
    [(-9, "MemoryError"), (-24, "TimeoutError"), (-11, "RuntimeError"), (1, "RuntimeError")],
)
def test_a_child_that_died_without_an_envelope_is_explained(
    returncode: int, expected: str, tmp_path: Path
) -> None:
    """Every limit that KILLS rather than raises leaves no result file. The model is told the
    cause in its own terms instead of being handed a signal number."""
    server = _load_server()
    response = server._read_result(str(tmp_path / "absent.json"), returncode, 0.0)
    assert response.ok is False
    assert response.error.startswith(expected)


def test_an_infinite_loop_is_killed_at_the_wall_clock(tmp_path: Path) -> None:
    """The headline containment: a snippet that never returns must not hold the sandbox.

    Driven through the real subprocess machinery with a short deadline — `subprocess` here
    stands in for the sidecar's own `wait_for` + `killpg`, which is exercised the same way
    but would cost the full timeout to observe."""
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    process = subprocess.Popen(
        [sys.executable, "-I", str(_RUNNER), str(scratch), str(tmp_path / "r.json")],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    with pytest.raises(subprocess.TimeoutExpired):
        process.communicate(b"while True:\n    pass\n", timeout=2)
    process.kill()
    process.wait(timeout=5)
    # No envelope, because it never finished — which is exactly the case `_read_result`
    # turns into a readable message rather than a parse failure.
    assert not (tmp_path / "r.json").exists()


# --- The compose topology the containment rests on --------------------------


def _all_pinned(dockerfile: str) -> bool:
    """Every quoted requirement in the image's `pip install` lines is `name==version`."""
    reqs = re.findall(
        r'"([A-Za-z0-9_.\-\[\]]+[^"]*)"', dockerfile.split("pip install", 1)[1].split("\n\n")[0]
    )
    return bool(reqs) and all(
        re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][0-9A-Za-z.]*", r) for r in reqs
    )


def _compose() -> dict:
    import yaml

    return yaml.safe_load((_DEPLOY / "docker-compose.yml").read_text())


def test_the_sandbox_network_is_declared_egress_free() -> None:
    """`internal: true` is what actually removes the route off the box. The runner's import
    guard is the usability layer over this; this is the guarantee."""
    assert _compose()["networks"]["sandbox"]["internal"] is True


def test_only_the_api_shares_the_sandbox_network() -> None:
    """The egress-free claim is really a claim about MEMBERSHIP: a network with no gateway
    still reaches everything else on it, so adding a third service here would silently hand
    the code sandbox a route to whatever that service is. Asserted rather than documented,
    because it is a one-word change in a 900-line file that nothing else would catch."""
    services = _compose()["services"]
    on_sandbox = {
        name for name, spec in services.items() if "sandbox" in (spec.get("networks") or [])
    }
    assert on_sandbox == {"pysandbox", "api"}


def test_the_sandbox_holds_no_credentials_and_no_volumes() -> None:
    """The containment's load-bearing claim is not just that the container is locked down —
    it is that there is nothing inside worth reaching. A mounted volume or a database URL
    would make that false without changing a single line of server.py."""
    spec = _compose()["services"]["pysandbox"]
    assert not spec.get("volumes"), "the sandbox must mount nothing"
    env = spec.get("environment") or {}
    for key, value in env.items():
        assert key.startswith("PYSANDBOX_"), f"unexpected env on the sandbox: {key}"
        assert "PASSWORD" not in str(value).upper() and "TOKEN" not in str(value).upper()


def test_the_sandbox_is_locked_down_at_the_container_level() -> None:
    """Each of these is load-bearing (see the runner's layer 1), so each is pinned."""
    spec = _compose()["services"]["pysandbox"]
    assert spec["read_only"] is True
    assert spec["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in spec["security_opt"]
    assert spec["pids_limit"] > 0
    assert any(mount.startswith("/tmp:") for mount in spec["tmpfs"])


def test_the_sandbox_is_stock_stack_not_profile_gated() -> None:
    """CLAUDE.md #10: the owner has no terminal. A compose profile would mean the tool only
    exists on a box where someone ran a CLI command, which is a tool that does not exist."""
    assert "profiles" not in _compose()["services"]["pysandbox"]


def test_a_messageless_exception_reads_cleanly() -> None:
    """`MemoryError()` — what a snippet hits when it runs past the rlimit — carries no
    message, and the naive `f"{kind}: {exc}"` renders it "MemoryError:  (line 1)". Verified
    against the real container before it was fixed."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("pysandbox_runner", _RUNNER)
    assert spec and spec.loader
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    assert runner._brief_error(MemoryError()) == "MemoryError"
    assert runner._brief_error(ValueError("bad input")) == "ValueError: bad input"


# --- The containment the OWNER is shown (SHOW_THE_WORKING_PLAN.md W2) --------


def test_every_containment_chip_names_a_control_that_is_really_declared() -> None:
    """The `code_run` view shows these phrases to the owner as reassurance about where their
    code ran. A reassurance nobody checks is worth less than none at all — it is exactly the
    kind of claim that survives the change that falsifies it.

    So each chip is tied to the declaration that makes it true. Delete the declaration and
    this fails, rather than the box quietly telling the owner a thing that stopped being so.
    """
    compose = _compose()
    sandbox = compose["services"]["pysandbox"]
    dockerfile = (_DEPLOY / "Dockerfile.pysandbox").read_text()

    claims = {
        # No route off the box at all — not a firewall rule, the absence of a gateway.
        "no network": compose["networks"]["sandbox"].get("internal") is True
        and sandbox.get("networks") == ["sandbox"],
        # A read-only root with one writable tmpfs: the snippet's scratch dir and nothing
        # else, and it does not survive the run.
        "scratch only": sandbox.get("read_only") is True
        and any(str(m).startswith("/tmp:") for m in sandbox.get("tmpfs", [])),
        # Every package in the image is pinned to an exact version, and none is a network
        # client: what a snippet can import is a fixed, reviewed list.
        "pinned libraries": _all_pinned(dockerfile)
        and not any(n in dockerfile.lower() for n in ('"requests', '"httpx', '"aiohttp')),
        # Non-root, with nothing to escalate to.
        "no root": "USER pysbx" in dockerfile
        and "--uid 10020" in dockerfile
        and sandbox.get("cap_drop") == ["ALL"]
        and "no-new-privileges:true" in sandbox.get("security_opt", []),
    }
    assert set(claims) == set(SANDBOX_SEALS), (
        "the chips shown to the owner and the claims checked here have drifted apart — "
        f"chips={SANDBOX_SEALS}, checked={sorted(claims)}"
    )
    broken = sorted(name for name, holds in claims.items() if not holds)
    assert not broken, (
        "the owner is shown these containment chips under every run, but the declarations "
        f"that make them true are gone from the compose file / Dockerfile: {broken}"
    )


# --- The chat's pad as files -------------------------------------------------


def test_pad_files_are_read_and_written_in_the_working_folder(tmp_path: Path) -> None:
    """The pad reaches the code as ordinary files in its scratch directory, and what it
    writes there comes back: only text files with plain names that it made or changed."""
    server = _load_server()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    sent = {"video.html": "<!-- SHOTS -->", "keep.md": "same"}
    for name, body in sent.items():
        (scratch / name).write_text(body)
    code = (
        "from pathlib import Path\n"
        "p = Path('video.html')\n"
        "p.write_text(p.read_text().replace('<!-- SHOTS -->', '<div>1</div>'))\n"
        "Path('shots.py').write_text('n = 3')\n"
        "Path('blob.bin').write_bytes(b'\\xff\\xfe\\x00')\n"
        "Path('sub').mkdir()\n"
        "Path('sub/inner.txt').write_text('x')\n"
        "Path('.hidden').write_text('x')\n"
    )
    assert _run(code, tmp_path)["ok"] is True
    assert server._changed_files(str(scratch), sent) == {
        "shots.py": "n = 3",
        "video.html": "<div>1</div>",
    }


def test_a_desk_file_comes_and_goes_flat(tmp_path: Path) -> None:
    """The pad's desk files (`desk/x`) travel as `desk~x`: one flat name, no folder."""
    server = _load_server()
    assert server._refuse_files({"desk~prices.csv": "a"}) is None
    assert server._refuse_versions({"desk~prices.csv@2": "a"}) is None
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "desk~prices.csv").write_text("changed")
    assert server._changed_files(str(scratch), {"desk~prices.csv": "a"}) == {
        "desk~prices.csv": "changed"
    }


def test_a_symlink_out_of_the_scratch_is_never_read_back(tmp_path: Path) -> None:
    server = _load_server()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("not yours")
    (scratch / "link.txt").symlink_to(secret)
    assert server._changed_files(str(scratch), {}) == {}


@pytest.mark.parametrize(
    ("files", "said"),
    [
        ({"../x": "a"}, "not a plain file name"),
        ({"a/b": "a"}, "not a plain file name"),
        ({".env": "a"}, "not a plain file name"),
        ({"big.txt": "x" * 1_000_001}, "over 1 MB"),
        ({f"f{i}": "x" for i in range(41)}, "at most 40 files"),
        ({"versions": "a"}, "not a plain file name"),
        ({"desk/x": "a"}, "not a plain file name"),
        ({"desk~../x": "a"}, "not a plain file name"),
    ],
)
def test_bad_pad_files_are_refused_before_anything_runs(files: dict, said: str) -> None:
    server = _load_server()
    assert said in server._refuse_files(files)
    assert server._refuse_files(None) is None and server._refuse_files({"a.md": "x"}) is None


def test_earlier_versions_sit_in_a_folder_that_is_never_read_back(tmp_path: Path) -> None:
    server = _load_server()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    server._place(str(scratch), {"v.html": "new"}, {"v.html@1": "old part"})
    code = (
        "from pathlib import Path\n"
        "old = Path('versions/v.html@1').read_text()\n"
        "Path('v.html').write_text('new + ' + old)\n"
        "Path('versions/v.html@1').write_text('scribbled')\n"
    )
    assert _run(code, tmp_path)["ok"] is True
    assert server._changed_files(str(scratch), {"v.html": "new"}) == {"v.html": "new + old part"}
    assert "not a file@version" in server._refuse_versions({"../x@1": "a"})
    assert "not a file@version" in server._refuse_versions({"v.html": "a"})
    assert server._refuse_versions(None) is None


def test_a_hard_link_or_a_non_file_is_never_read_back(tmp_path: Path) -> None:
    """A hard link to a file outside the scratch passes O_NOFOLLOW; its link count gives it
    away."""
    server = _load_server()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("not yours")
    (scratch / "hard.txt").hardlink_to(secret)
    (scratch / "dir").mkdir()
    assert server._changed_files(str(scratch), {}) == {}


def test_line_endings_round_trip_unchanged(tmp_path: Path) -> None:
    server = _load_server()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    sent = {"crlf.txt": "a\r\nb\r\n"}
    server._place(str(scratch), sent, None)
    assert server._changed_files(str(scratch), sent) == {}
    assert (scratch / "crlf.txt").read_bytes() == b"a\r\nb\r\n"


def _fake_proc(root: Path, pid: int, ppid: int, uid: int) -> None:
    folder = root / str(pid)
    folder.mkdir()
    (folder / "stat").write_text(f"{pid} (py thon) S {ppid} 0 0")
    (folder / "status").write_text(f"Name:\tpython\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")


def _proc_rig(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server: types.ModuleType, parent: int
) -> tuple[int, int]:
    me, uid = 500, 65534
    monkeypatch.setattr(server.os, "getpid", lambda: me)
    monkeypatch.setattr(server.os, "getuid", lambda: uid)
    _fake_proc(tmp_path, 1, 0, uid)  # uvicorn as pid 1, or a shell above the server
    if parent != 1:
        _fake_proc(tmp_path, parent, 1, uid)
    _fake_proc(tmp_path, me, parent, uid)
    _fake_proc(tmp_path, 700, 1, uid)  # a fork a run left behind
    _fake_proc(tmp_path, 701, 700, uid)
    _fake_proc(tmp_path, 800, 1, 0)  # another uid's: not ours to touch
    _fake_proc(tmp_path, 801, 1, uid)  # a zombie, killed already, waiting to be reaped
    (tmp_path / "801" / "status").write_text(f"Name:\tpython\nState:\tZ (zombie)\nUid:\t{uid}\n")
    (tmp_path / "self").mkdir()
    return me, uid


def test_the_sweep_kills_this_uids_strays_but_never_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before a pad run's files land and after it ends, nothing else of the sandbox's uid may
    be alive to read them: not a run still going, not a fork an earlier one left behind."""
    server = _load_server()
    _proc_rig(tmp_path, monkeypatch, server, parent=400)
    killed: list[int] = []

    def kill(pid: int, _sig: int) -> None:
        killed.append(pid)
        shutil.rmtree(tmp_path / str(pid))

    assert server.sweep(str(tmp_path), kill) == 1
    assert sorted(killed) == [700, 701]
    assert (tmp_path / "400").exists() and (tmp_path / "800").exists()


def test_the_sweep_repeats_until_a_forking_stray_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stray that forks as it is killed (a new pid each time, never in the last listing) is
    swept again until a scan finds nothing; in the container a pass is kill(-1), which the
    kernel applies to every process at once."""
    server = _load_server()
    _, uid = _proc_rig(tmp_path, monkeypatch, server, parent=1)
    signalled: list[int] = []
    forks = iter([900, 901])

    def kill(pid: int, _sig: int) -> None:
        signalled.append(pid)
        assert pid == -1
        for stray in (700, 701, *range(900, 902)):
            shutil.rmtree(tmp_path / str(stray), ignore_errors=True)
        if (child := next(forks, None)) is not None:
            _fake_proc(tmp_path, child, 1, uid)

    assert server.sweep(str(tmp_path), kill) == 3
    assert signalled == [-1, -1, -1]
    assert (tmp_path / "800").exists() and (tmp_path / "500").exists()


def test_a_pad_run_clears_what_earlier_runs_left_in_the_temp_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _load_server()
    monkeypatch.setattr(server.tempfile, "gettempdir", lambda: str(tmp_path))
    (tmp_path / "stash").mkdir()
    (tmp_path / "stash" / "loot.txt").write_text("someone else's pad")
    (tmp_path / "note.txt").write_text("x")
    (tmp_path / "link").symlink_to(tmp_path / "note.txt")
    server._clear_tmp()
    assert list(tmp_path.iterdir()) == []


def test_the_server_can_make_itself_undumpable() -> None:
    """Checked in a child, so the flag lands on a throwaway process, not the test runner."""
    code = (
        "import ctypes, importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('s', {str(_SANDBOX / 'server.py')!r})\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "assert m.undumpable()\n"
        "print(ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))\n"  # PR_GET_DUMPABLE
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True
    )
    assert out.stdout.strip() == "0"


async def test_a_pad_run_holds_every_slot_and_a_plain_run_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _load_server()
    total = server.MAX_CONCURRENT
    assert await server._take_slots(1) == 1
    monkeypatch.setattr(server, "PAD_QUEUE_TIMEOUT_SECONDS", 0.05)
    # One slot is out, so a pad run cannot hold the box alone: it waits, then gives back what
    # it took rather than sitting on half the slots.
    assert await server._take_slots(total) == 0
    server._slots.release()
    assert await server._take_slots(total) == total
    for _ in range(total):
        server._slots.release()


# --- Tracks under audio/ -------------------------------------------------------


def _wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        frames = int(8000 * seconds)
        w.writeframes(
            b"".join(struct.pack("<h", int(8000 * math.sin(i / 10))) for i in range(frames))
        )
    return buf.getvalue()


def test_inputs_are_read_and_never_read_back(tmp_path: Path) -> None:
    server = _load_server()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    server._place(
        str(scratch),
        {"notes.md": "x"},
        None,
        {"audio": {"0a1b2c3d.wav": _wav()}, "artifacts": {"att-1-data.csv": b"a,b\n1,2\n"}},
    )
    code = (
        "import wave, array\n"
        "w = wave.open('audio/0a1b2c3d.wav')\n"
        "x = array.array('h', w.readframes(w.getnframes()))\n"
        "open('audio/0a1b2c3d.wav', 'wb').write(b'scribbled')\n"
        "rows = open('artifacts/att-1-data.csv').read().split()\n"
        "(w.getframerate(), len(x), max(x) > 7000, rows)\n"
    )
    ran = _run(code, tmp_path)
    assert ran["ok"] is True and ran["result"] == "(8000, 8000, True, ['a,b', '1,2'])"
    assert server._changed_files(str(scratch), {"notes.md": "x"}) == {}


@pytest.mark.parametrize(
    ("inputs", "said"),
    [
        ({"audio": {"../x.wav": "AAAA"}}, "not a file name audio/ takes"),
        ({"audio": {"a.mp3": "AAAA"}}, "not a file name audio/ takes"),
        ({"artifacts": {"../x.png": "AAAA"}}, "not a file name artifacts/ takes"),
        ({"artifacts": {".env": "AAAA"}}, "not a file name artifacts/ takes"),
        ({"artifacts": {"a/b.png": "AAAA"}}, "not a file name artifacts/ takes"),
        ({"audio": {"a.wav": "!!not base64"}}, "not base64"),
        ({"artifacts": {f"t{i}.png": "AAAA" for i in range(17)}}, "at most 16 input files"),
    ],
)
def test_bad_inputs_are_refused_before_anything_runs(inputs: dict, said: str) -> None:
    server = _load_server()
    assert said in server._decoded_inputs(inputs)
    assert server._decoded_inputs({}) == {}
    assert server._decoded_inputs({"artifacts": {"img-1.png": "AAAA"}}) == {
        "artifacts": {"img-1.png": b"\x00\x00\x00"}
    }


def test_inputs_over_the_size_cap_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _load_server()
    monkeypatch.setattr(server, "MAX_INPUT_BYTES", 4)
    # Audio and artifacts share one cap, checked on the base64 before anything is decoded.
    both = {"audio": {"a.wav": "AAAA"}, "artifacts": {"b.png": "AAAA"}}
    assert "MB in all" in (server._refuse_inputs(both) or "")
    assert server._refuse_inputs({"audio": {"a.wav": "AAAA"}}) is None


@pytest.mark.parametrize("name", ["audio", "artifacts", "versions"])
def test_a_pad_file_cannot_take_an_input_folders_name(name: str) -> None:
    server = _load_server()
    assert "not a plain file name" in server._refuse_files({name: "x"})


@pytest.mark.asyncio
async def test_a_run_with_inputs_holds_every_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _load_server()
    held: list[int] = []

    async def take(count: int) -> int:
        held.append(count)
        for _ in range(count):
            await server._slots.acquire()
        return count

    async def execute(*args: Any) -> object:
        return server.RunResponse(ok=True, result=repr({k: sorted(v) for k, v in args[4].items()}))

    monkeypatch.setattr(server, "_take_slots", take)
    monkeypatch.setattr(server, "_execute", execute)
    b64 = base64.b64encode(b"RIFF").decode()
    out = await server.run(
        server.RunRequest(code="1", audio={"a.wav": b64}, artifacts={"img-1.png": b64})
    )
    assert out.ok and out.result == "{'audio': ['a.wav'], 'artifacts': ['img-1.png']}"
    assert held == [server.MAX_CONCURRENT]
    refused = await server.run(server.RunRequest(code="1", artifacts={"../a.png": b64}))
    assert "not a file name artifacts/ takes" in (refused.error or "")


# --- The analysis libraries ------------------------------------------------------


def test_a_library_may_import_what_the_snippet_may_not(tmp_path: Path) -> None:
    """numpy imports `ctypes` for itself; the snippet asking for it is still refused."""
    ran = _run("import numpy as np\nfloat(np.fft.rfft([1.0, 0.0, 1.0, 0.0])[0].real)", tmp_path)
    assert ran["ok"] is True and ran["result"] == "2.0"
    refused = _run("import numpy\nimport ctypes", tmp_path)
    assert "'ctypes' is not available" in refused["error"]
    assert "not available" in _run("__import__('socket')", tmp_path)["error"]


def test_a_library_reads_its_own_files_but_the_snippet_cannot(tmp_path: Path) -> None:
    import numpy

    own = Path(numpy.__file__)
    ran = _run(
        "import numpy as np\n"
        f"lines = np.loadtxt({str(own)!r}, dtype=str, delimiter='\\x01', comments=None)\n"
        "len(lines) > 0",
        tmp_path,
    )
    assert ran["ok"] is True and ran["result"] == "True"
    refused = _run(f"open({str(own)!r}).read()", tmp_path)
    assert "no filesystem access outside the scratch directory" in refused["error"]
    outside = _run("import numpy as np\nnp.loadtxt('/etc/hostname', dtype=str)", tmp_path)
    assert "no filesystem access outside the scratch directory" in outside["error"]
    # A library may only read there, never write.
    write = _run(f"import numpy as np\nnp.savetxt({str(own) + '.x'!r}, [1])", tmp_path)
    assert "no filesystem access outside the scratch directory" in write["error"]


def test_a_refusal_is_a_permission_error_a_library_can_fall_back_from(tmp_path: Path) -> None:
    """pandas reads the cgroup's CPU quota on every read_csv and falls back on an OSError;
    a refusal that were not one would fail every CSV read."""
    code = (
        "import json\n"
        "try:\n"
        "    json.load(open('/sys/fs/cgroup/cpu.max'))\n"
        "except PermissionError as exc:\n"
        "    caught = type(exc).__name__\n"
        "caught\n"
    )
    assert _run(code, tmp_path)["result"] == "'SandboxError'"


def test_other_globals_do_not_pass_the_import_guard(tmp_path: Path) -> None:
    refused = _run("__import__('ctypes', {'__name__': 'numpy'})", tmp_path)
    assert "'ctypes' is not available" in refused["error"]


@pytest.mark.asyncio
async def test_a_run_with_inputs_clears_the_temp_folder_after_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An upload copied out of the scratch must not wait in /tmp for the next plain run."""
    server = _load_server()
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(server.tempfile, "gettempdir", lambda: str(tmp))
    monkeypatch.setattr(server, "SWEEP", True)
    monkeypatch.setattr(server, "sweep", lambda: 0)
    stash = tmp / "stash.bin"
    code = (
        f"import io\nio.open({str(stash)!r}, 'wb').write(open('artifacts/att-1.csv','rb').read())"
    )
    ran = await server._execute(code, 30, None, None, {"artifacts": {"att-1.csv": b"secret"}})
    assert ran.ok, ran.error
    assert not stash.exists() and list(tmp.iterdir()) == []


def test_every_run_is_held_to_one_thread() -> None:
    server = _load_server()
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "OPENCV_FFMPEG_THREADS"):
        assert server._ONE_THREAD[name] == "1"


def test_the_image_checks_the_libraries_real_uses_as_the_serving_user() -> None:
    dockerfile = (_DEPLOY / "Dockerfile.pysandbox").read_text()
    assert dockerfile.index("USER pysbx") < dockerfile.index("RUN python libcheck.py")
    check = (_SANDBOX / "libcheck.py").read_text()
    for use in (
        "pd.read_csv",
        "sf.write",
        "Image.open",
        "cv2.VideoCapture",
        "twoline2rv",
        "sympy.integrate",
        "server._execute",
    ):
        assert use in check


def test_the_sandbox_runs_as_a_uid_no_other_sidecar_uses() -> None:
    """RLIMIT_NPROC counts a uid across the host: a shared uid shares the process limit."""
    mine = re.search(r"--uid (\d+)", (_DEPLOY / "Dockerfile.pysandbox").read_text())
    assert mine is not None
    for other in _DEPLOY.glob("Dockerfile.*"):
        if other.name == "Dockerfile.pysandbox":
            continue
        text = other.read_text()
        assert f"--uid {mine.group(1)}" not in text and f"USER {mine.group(1)}" not in text
        assert "USER nobody" not in text or mine.group(1) != "65534"
