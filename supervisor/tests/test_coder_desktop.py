"""The Coder desktop probe (coder_desktop.py, CODER_SESSIONS_PLAN C6a).

Three layers, each against a fake: the job logic against a fake docker boundary, the
docker boundary against a fake docker client, and the HTTP routes. What is pinned: the
container shape is fixed (gVisor, its own internal network, read-only root, the slice,
the caps), nothing from a request reaches docker, the container and its network are
always removed, the host samples memory while it runs, and the probe's line is hostile
(capped, rebuilt by schema, unknown tool names dropped).
"""

from __future__ import annotations

import json
import threading
import time
from typing import TYPE_CHECKING, Any, cast

import pytest
from docker.errors import ImageNotFound
from fastapi.testclient import TestClient

from supervisor.app import create_app
from supervisor.coder_desktop import (
    CODER_DESKTOP_IMAGE,
    DESKTOP_PROBE_ENTRYPOINT,
    DESKTOP_PROBE_MEM_GB,
    LOG_CAP,
    MAX_ERROR,
    MAX_KEPT,
    DesktopHandle,
    DesktopProbeBusyError,
    DesktopProbeDocker,
    DesktopProbes,
    DesktopProbeUnavailableError,
    DesktopRun,
    _memory,
    net_name,
    parse_output,
)
from supervisor.coder_docker import CoderContainer, HelperUnavailableError
from supervisor.config import Settings
from supervisor.gateway import HelperRun
from tests.conftest import AUTH, TOKEN

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from tests.conftest import FakeGateway

PID = "0123456789abcdef0123456789abcdef"
GOOD_INFO: dict[str, Any] = {
    "Runtimes": {"runc": {}, "runsc": {}},
    "CgroupDriver": "systemd",
    "CgroupVersion": "2",
}
RESULT: dict[str, Any] = {
    "ok": True,
    "chromium_version": "Chromium 156.0.8078.149",
    "userns": False,
    "chromium_sandbox": False,
    "sandbox_error": "chromium exited 1: No usable sandbox!",
    "desktop_start_s": 1.7,
    "tools": ["click", "drag", "key", "screenshot", "scroll", "type"],
    "screenshot": {
        "ok": True,
        "bytes": 22005,
        "width": 1280,
        "height": 800,
        "png_valid": True,
    },
    "click_ok": True,
    "type_ok": True,
    "vnc_loopback": True,
    "vnc_external_refused": True,
    "memory_peak_bytes": None,
    "error": None,
}


def _line(obj: Any) -> bytes:
    return (json.dumps(obj) + "\n").encode()


# --- the report -----------------------------------------------------------------------


def test_a_good_line_is_rebuilt_field_by_field() -> None:
    parsed, why = parse_output(b"chromium noise\n" + _line(RESULT), False)
    assert why is None and parsed == RESULT


def test_strings_are_capped_and_unknown_tools_dropped() -> None:
    raw = {
        **RESULT,
        "sandbox_error": "x" * 5000,
        "chromium_version": "v" * 500,
        "tools": ["screenshot", "rm -rf", 3, "screenshot"],
        "extra": "ignored",
    }
    parsed, why = parse_output(_line(raw), False)
    assert why is None and parsed is not None
    assert len(parsed["sandbox_error"]) == MAX_ERROR
    assert len(parsed["chromium_version"]) == 200
    assert parsed["tools"] == ["screenshot"]
    assert "extra" not in parsed


def test_a_server_with_more_tools_than_known_is_not_malformed() -> None:
    tools = [*RESULT["tools"], "zoom", "hover", "screenshot"]
    parsed, why = parse_output(_line({**RESULT, "tools": tools}), False)
    assert why is None and parsed is not None
    assert parsed["tools"] == RESULT["tools"]


def test_absent_optional_fields_are_null() -> None:
    parsed, why = parse_output(_line({"ok": False, "error": "x"}), False)
    assert why is None and parsed is not None
    assert parsed["screenshot"] is None and parsed["tools"] == []
    assert parsed["memory_peak_bytes"] is None and parsed["desktop_start_s"] is None


@pytest.mark.parametrize(
    ("stdout", "truncated", "reason"),
    [
        (b"", False, "no result line"),
        (b"{not json\n", False, "not JSON"),
        (_line([1]), False, "schema"),
        (_line({"ok": "yes"}), False, "schema"),
        (_line(RESULT), True, "cap"),
    ],
)
def test_malformed_output_is_a_reason(
    stdout: bytes, truncated: bool, reason: str
) -> None:
    parsed, why = parse_output(stdout, truncated)
    assert parsed is None and why is not None and reason in why


@pytest.mark.parametrize(
    "patch",
    [
        {"chromium_sandbox": "yes"},
        {"desktop_start_s": True},
        {"desktop_start_s": -1},
        {"desktop_start_s": float("inf")},
        {"desktop_start_s": "1"},
        {"memory_peak_bytes": True},
        {"memory_peak_bytes": -5},
        {"memory_peak_bytes": 2**60},
        {"tools": "screenshot"},
        {"screenshot": "big"},
        {"screenshot": {**RESULT["screenshot"], "ok": 1}},
        {"screenshot": {**RESULT["screenshot"], "width": 10**9}},
        {"screenshot": {**RESULT["screenshot"], "bytes": "22005"}},
        {"error": 5},
    ],
)
def test_a_wrong_type_anywhere_rejects_the_line(patch: dict[str, Any]) -> None:
    parsed, why = parse_output(_line({**RESULT, **patch}), False)
    assert parsed is None and why is not None and "schema" in why


def test_memory_is_usage_less_inactive_file() -> None:
    assert (
        _memory({"memory_stats": {"usage": 100, "stats": {"inactive_file": 30}}}) == 70
    )
    assert (
        _memory({"memory_stats": {"usage": 100, "stats": {"inactive_file": 300}}})
        == 100
    )
    assert _memory({"memory_stats": {"usage": 100}}) == 100
    assert _memory({"memory_stats": {}}) is None
    assert _memory({}) is None


def test_the_network_name_is_a_jbc_bridge_but_never_a_session_name() -> None:
    name = net_name(PID)
    assert name == "jbcdp01234567" and len(name) <= 15
    # The reset and the session sweep read `jbc` + 11 characters as a session's.
    assert len(name) != len("jbc") + 11
    for bad in ("", "../x", "A" * 32, PID + "0"):
        with pytest.raises(ValueError):
            net_name(bad)


# --- the job logic --------------------------------------------------------------------


class Deferred:
    def __init__(self) -> None:
        self.pending: list[Callable[[], None]] = []

    def __call__(self, work: Callable[[], None]) -> None:
        self.pending.append(work)

    def run_all(self) -> None:
        while self.pending:
            self.pending.pop(0)()


GIB = 2**30
PREFLIGHT = f"iptables=1\nip6tables=1\nslice=1\nMemoryMax={12 * GIB}\n"


def _session(sid: str, state: str = "running", kind: str = "session") -> CoderContainer:
    return CoderContainer(
        name=f"jbrain-coder-{sid}",
        sid=sid,
        kind=kind,
        role="sandbox",
        state=state,
        started_at=None,
        build="",
        model="",
        exit_code=None,
    )


class FakeDesktopDocker:
    """Both boundaries the job uses: the probe's own docker one and the host's."""

    def __init__(self) -> None:
        self.info: dict[str, Any] | Exception = dict(GOOD_INFO)
        self.size: int | None | Exception = 1_500_000_000
        self.run: DesktopRun | BaseException = DesktopRun(
            0, _line(RESULT), False, "", 3 * 10**8, 8.1
        )
        self.start_error: Exception | None = None
        self.started: list[str] = []
        self.runs: list[tuple[str, float]] = []
        self.removed_probes: list[str] = []
        self.removed = 0
        self.remove_error: Exception | None = None
        self.preflight: HelperRun | Exception = HelperRun(0, PREFLIGHT, "")
        self.containers: list[CoderContainer] = []
        self.lock_held_at_start: bool | None = None
        self.lock: Any = None

    def docker_info(self) -> dict[str, Any]:
        if isinstance(self.info, Exception):
            raise self.info
        return self.info

    def image_size(self, ref: str) -> int | None:
        assert ref == CODER_DESKTOP_IMAGE
        if isinstance(self.size, Exception):
            raise self.size
        return self.size

    def start_probe(self, probe_id: str) -> DesktopHandle:
        if self.lock is not None:
            self.lock_held_at_start = self.lock.locked()
        if self.start_error is not None:
            raise self.start_error
        self.started.append(probe_id)
        return DesktopHandle(probe_id, None)

    def watch_probe(self, handle: DesktopHandle, timeout_s: float) -> DesktopRun:
        self.runs.append((handle.container, timeout_s))
        if isinstance(self.run, BaseException):
            raise self.run
        return self.run

    def remove_probe(self, handle: DesktopHandle) -> None:
        self.removed_probes.append(handle.container)
        if self.remove_error is not None:
            raise self.remove_error

    def remove_leftovers(self) -> int:
        if self.remove_error is not None:
            raise self.remove_error
        self.removed += 1
        return 1

    def host_helper(
        self, script: str, args: Sequence[str], timeout_s: float
    ) -> HelperRun:
        assert script == "preflight" and tuple(args) == ()
        if isinstance(self.preflight, Exception):
            raise self.preflight
        return self.preflight

    def list_containers(self) -> list[CoderContainer]:
        return self.containers


def _probes(
    lock: threading.Lock | None = None,
) -> tuple[DesktopProbes, FakeDesktopDocker, Deferred]:
    fake, spawn = FakeDesktopDocker(), Deferred()
    probes = DesktopProbes(
        fake, host=fake, create_lock=lock, timeout_s=360, spawn=spawn
    )
    return probes, fake, spawn


def test_a_probe_runs_once_and_reports_both_views() -> None:
    probes, fake, spawn = _probes()
    probe_id = probes.start()
    assert probes.status(probe_id) == {
        "state": "running",
        "result": None,
        "host": {"image_bytes": 1_500_000_000},
        "error": None,
    }
    with pytest.raises(DesktopProbeBusyError):
        probes.start()
    spawn.run_all()
    status = probes.status(probe_id)
    assert status is not None and status["state"] == "done"
    assert status["result"] == RESULT
    assert status["host"] == {
        "image_bytes": 1_500_000_000,
        "peak_memory_bytes": 3 * 10**8,
        "wall_s": 8.1,
    }
    assert fake.runs == [(probe_id, 360)]
    # Done, so another may start.
    probes.start()


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (lambda f: setattr(f, "info", {**GOOD_INFO, "Runtimes": {}}), "runsc"),
        (lambda f: setattr(f, "info", RuntimeError("down")), "docker info failed"),
        (lambda f: setattr(f, "size", None), "not built"),
        (lambda f: setattr(f, "size", RuntimeError("x")), "could not look up"),
    ],
)
def test_start_refuses_without_runtime_or_image(
    setup: Callable[[FakeDesktopDocker], None], reason: str
) -> None:
    probes, fake, spawn = _probes()
    setup(fake)
    with pytest.raises(DesktopProbeUnavailableError, match=reason):
        probes.start()
    assert spawn.pending == []


@pytest.mark.parametrize(
    ("preflight", "reason"),
    [
        (HelperUnavailableError("helper image missing"), "host check failed"),
        (HelperRun(1, "", "boom"), "did not run"),
        (HelperRun(0, "iptables=1\nip6tables=0\nslice=1\n", ""), "jbc INPUT rule"),
        (HelperRun(0, "iptables=1\nip6tables=1\nslice=0\n", ""), "slice"),
    ],
)
def test_start_refuses_without_the_host_check_a_smoke_needs(
    preflight: HelperRun | Exception, reason: str
) -> None:
    lock = threading.Lock()
    probes, fake, spawn = _probes(lock)
    fake.preflight = preflight
    with pytest.raises(DesktopProbeUnavailableError, match=reason):
        probes.start()
    assert fake.started == [] and spawn.pending == []
    assert not lock.locked()


@pytest.mark.parametrize(
    ("containers", "admitted"),
    [
        ([], True),
        # 6.25 GB a session: one beside the 3 GB probe fits 12 GB, two do not.
        ([_session("a"), _session("a")], True),
        ([_session("a"), _session("b")], False),
        # Neither a stopped session nor another kind holds a reservation.
        ([_session("a"), _session("b", "exited"), _session("c", kind="smoke")], True),
    ],
)
def test_start_refuses_when_the_memory_budget_has_no_room(
    containers: list[CoderContainer], admitted: bool
) -> None:
    probes, fake, spawn = _probes()
    fake.containers = containers
    if admitted:
        probes.start()
        assert len(spawn.pending) == 1
    else:
        with pytest.raises(DesktopProbeBusyError, match="memory budget"):
            probes.start()
        assert fake.started == []


def test_an_unset_budget_admits_like_a_session() -> None:
    probes, fake, _ = _probes()
    fake.preflight = HelperRun(0, "iptables=1\nip6tables=1\nslice=1\n", "")
    fake.containers = [_session(c) for c in "abcd"]
    probes.start()
    assert len(fake.started) == 1


def test_the_create_lock_is_shared_held_for_the_start_and_the_removal() -> None:
    lock = threading.Lock()
    probes, fake, spawn = _probes(lock)
    lock.acquire()
    with pytest.raises(DesktopProbeBusyError, match="another coder create"):
        probes.start()
    lock.release()
    fake.lock = lock
    probe_id = probes.start()
    assert fake.lock_held_at_start is True and not lock.locked()
    seen: list[bool] = []
    fake.remove_probe = lambda handle: seen.append(lock.locked())  # type: ignore[method-assign]
    spawn.run_all()
    assert seen == [True] and not lock.locked()
    status = probes.status(probe_id)
    assert status is not None and status["state"] == "done"


def test_a_container_that_will_not_start_is_a_failed_probe() -> None:
    lock = threading.Lock()
    probes, fake, spawn = _probes(lock)
    fake.start_error = RuntimeError("runsc missing")
    probe_id = probes.start()
    assert spawn.pending == [] and not lock.locked()
    status = probes.status(probe_id)
    assert status is not None and status["state"] == "failed"
    assert status["error"] == "could not run (RuntimeError: runsc missing)"
    # Not left running, so another may start.
    fake.start_error = None
    probes.start()


class Interrupted(BaseException):
    pass


def test_a_probe_thread_that_dies_never_sticks_at_running() -> None:
    probes, fake, spawn = _probes()
    fake.run = Interrupted()
    fake.remove_error = RuntimeError("docker down")
    probe_id = probes.start()
    with pytest.raises(Interrupted):
        spawn.run_all()
    status = probes.status(probe_id)
    assert status is not None and status["state"] == "failed"
    assert status["error"] == "the probe stopped unexpectedly"
    assert fake.removed_probes == [probe_id]
    probes.start()


def _finish(run: DesktopRun | Exception) -> dict[str, Any]:
    probes, fake, spawn = _probes()
    fake.run = run
    probe_id = probes.start()
    spawn.run_all()
    status = probes.status(probe_id)
    assert status is not None
    return status


def test_a_run_that_could_not_start_fails_with_why() -> None:
    status = _finish(RuntimeError("no such network"))
    assert status["state"] == "failed" and status["result"] is None
    assert "could not run (RuntimeError: no such network)" in status["error"]


def test_a_killed_run_fails_with_the_stderr_tail() -> None:
    status = _finish(DesktopRun(None, b"", False, "Xvfb hung\n", 10**9, 360.0))
    assert status["state"] == "failed"
    assert "did not finish within 6 min" in status["error"]
    assert "stderr tail: Xvfb hung" in status["error"]
    assert status["host"]["peak_memory_bytes"] == 10**9


def test_a_bad_line_fails_and_says_the_exit() -> None:
    status = _finish(DesktopRun(1, b"garbage\n", False, "", None, 3.0))
    assert status["state"] == "failed"
    assert status["error"] == "the probe's last line is not JSON (exit 1)"
    status = _finish(DesktopRun(0, b"garbage\n", False, "", None, 3.0))
    assert status["error"] == "the probe's last line is not JSON"


def test_a_failing_probe_with_a_good_line_is_done_with_its_answer() -> None:
    line = _line({**RESULT, "ok": False, "type_ok": False})
    status = _finish(DesktopRun(1, line, False, "", None, 3.0))
    assert status["state"] == "done" and status["result"]["ok"] is False


def test_old_probes_are_forgotten_and_ids_checked() -> None:
    probes, _, spawn = _probes()
    first = probes.start()
    spawn.run_all()
    for _ in range(MAX_KEPT):
        probes.start()
        spawn.run_all()
    assert probes.status(first) is None
    assert probes.status("../" + PID) is None
    assert probes.status(PID) is None


def test_a_probe_forgotten_mid_run_is_not_resurrected() -> None:
    probes, _, spawn = _probes()
    probe_id = probes.start()
    probes._probes.clear()
    spawn.run_all()
    assert probes.status(probe_id) is None


def test_cleanup_is_best_effort() -> None:
    probes, fake, _ = _probes()
    assert probes.cleanup_leftovers() == 1
    fake.remove_error = RuntimeError("docker down")
    assert probes.cleanup_leftovers() == 0


def test_the_default_spawn_runs_on_a_thread() -> None:
    fake = FakeDesktopDocker()
    probes = DesktopProbes(fake, host=fake)
    probe_id = probes.start()
    status = probes.status(probe_id)
    for _ in range(200):
        status = probes.status(probe_id)
        if status is not None and status["state"] != "running":
            break
        time.sleep(0.01)
    assert status is not None and status["state"] == "done"


# --- the docker boundary --------------------------------------------------------------


class FakeContainer:
    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.started = self.killed = self.removed = False
        self.reloads = 0
        self.attrs: dict[str, Any] = {"State": {"Status": "running"}}

    def start(self) -> None:
        if self.client.start_error is not None:
            raise self.client.start_error
        self.started = True

    def stats(self, stream: bool, one_shot: bool) -> dict[str, Any]:
        assert stream is False and one_shot is True
        if not self.client.samples:
            raise RuntimeError("no stats")
        return {"memory_stats": {"usage": self.client.samples.pop(0)}}

    def reload(self) -> None:
        self.reloads += 1
        if self.reloads >= self.client.exit_after:
            self.attrs = {
                "State": {"Status": "exited", "ExitCode": self.client.exit_code}
            }

    def kill(self) -> None:
        self.killed = True
        raise RuntimeError("already dead")

    def logs(
        self, stdout: bool, stderr: bool, stream: bool, follow: bool, tail: int
    ) -> Any:
        assert stream and not follow
        return iter(self.client.out if stdout else self.client.err)

    def remove(self, force: bool) -> None:
        assert force
        self.removed = True


class FakeNetwork:
    def __init__(self, name: str = "", fails: bool = False) -> None:
        self.name = name
        self.fails = fails
        self.removed = False

    def remove(self) -> None:
        if self.fails:
            raise RuntimeError("in use")
        self.removed = True


class FakeImages:
    def __init__(self) -> None:
        self.attrs: dict[str, Any] | None = {"Size": 1234}

    def get(self, ref: str) -> Any:
        if self.attrs is None:
            raise ImageNotFound(ref)
        return type("Image", (), {"attrs": self.attrs})()


class FakeNetworks:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict[str, Any]]] = []
        self.net = FakeNetwork()
        self.listed: list[FakeNetwork] = []
        self.filters: dict[str, Any] | None = None

    def create(self, name: str, **kwargs: Any) -> FakeNetwork:
        self.created.append((name, kwargs))
        return self.net

    def list(self, filters: dict[str, Any]) -> list[FakeNetwork]:
        self.filters = filters
        return self.listed


class FakeContainers:
    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.created: list[tuple[str, dict[str, Any]]] = []
        self.container = FakeContainer(client)
        self.listed: list[FakeContainer] = []
        self.filters: dict[str, Any] | None = None
        self.create_error: Exception | None = None

    def create(self, image: str, **kwargs: Any) -> FakeContainer:
        if self.create_error is not None:
            raise self.create_error
        self.created.append((image, kwargs))
        return self.container

    def list(self, all: bool, filters: dict[str, Any]) -> list[FakeContainer]:
        assert all
        self.filters = filters
        return self.listed


class FakeClient:
    def __init__(self) -> None:
        self.samples: list[int] = [100, 500, 300]
        self.exit_after = 3
        self.exit_code: Any = 0
        self.start_error: Exception | None = None
        self.out = [_line(RESULT)]
        self.err = [b"chromium chatter\n"]
        self.images = FakeImages()
        self.networks = FakeNetworks()
        self.containers = FakeContainers(self)

    def info(self) -> dict[str, Any]:
        return GOOD_INFO


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _docker() -> tuple[DesktopProbeDocker, FakeClient, Clock]:
    client, clock = FakeClient(), Clock()
    ops = DesktopProbeDocker(cast("Any", client), clock=clock, sleep=clock.sleep)
    return ops, client, clock


def _run(ops: DesktopProbeDocker, probe_id: str, timeout_s: float) -> DesktopRun:
    """Start, watch and remove, as the job does."""
    handle = ops.start_probe(probe_id)
    try:
        return ops.watch_probe(handle, timeout_s)
    finally:
        ops.remove_probe(handle)


def test_the_container_and_network_shape_is_fixed() -> None:
    ops, client, _ = _docker()
    run = _run(ops, PID, 360)
    assert run.exit_code == 0 and run.peak_memory_bytes == 500
    assert parse_output(run.stdout, run.stdout_truncated)[0] == RESULT
    assert run.stderr_tail == "chromium chatter\n"

    ((net, net_kw),) = client.networks.created
    assert net == "jbcdp01234567"
    assert net_kw["internal"] is True and net_kw["enable_ipv6"] is False
    assert net_kw["options"] == {"com.docker.network.bridge.name": net}
    assert net_kw["labels"] == {
        "jbrain.coder.kind": "probe",
        "jbrain.coder.probe": "desktop",
    }
    # Never the session label: the api's sweep would read it as a session's network.
    assert "jbrain.coder" not in net_kw["labels"]

    ((image, kw),) = client.containers.created
    assert image == CODER_DESKTOP_IMAGE
    assert kw["entrypoint"] == [DESKTOP_PROBE_ENTRYPOINT] and kw["command"] == []
    assert kw["runtime"] == "runsc" and kw["network"] == net
    assert kw["read_only"] is True and kw["user"] == "coder"
    assert set(kw["tmpfs"]) == {"/tmp", "/home/coder"}
    assert kw["cgroup_parent"] == "jbrain-coder.slice"
    assert kw["mem_limit"] == kw["memswap_limit"] == "3g"
    assert kw["pids_limit"] == 512
    assert kw["cap_drop"] == ["ALL"] and kw["security_opt"] == ["no-new-privileges"]
    assert "cap_add" not in kw and "privileged" not in kw and "mounts" not in kw
    assert kw["labels"] == {
        "jbrain.coder": PID,
        "jbrain.coder.kind": "probe",
        "jbrain.coder.probe": "desktop",
    }
    assert client.containers.container.removed and client.networks.net.removed


def test_a_run_past_its_timeout_is_killed_and_still_cleaned_up() -> None:
    ops, client, clock = _docker()
    client.exit_after = 10**6
    run = _run(ops, PID, 5)
    assert run.exit_code is None and client.containers.container.killed
    assert run.wall_s >= 5 and all(s == 1.0 for s in clock.sleeps)
    assert client.containers.container.removed and client.networks.net.removed


def test_a_missing_exit_code_is_minus_one_and_stats_failures_are_ignored() -> None:
    ops, client, _ = _docker()
    client.samples = []
    client.exit_code = None
    run = _run(ops, PID, 60)
    assert run.exit_code == -1 and run.peak_memory_bytes is None


def test_a_start_failure_still_removes_both() -> None:
    ops, client, _ = _docker()
    client.start_error = RuntimeError("runsc missing")
    with pytest.raises(RuntimeError):
        ops.start_probe(PID)
    assert client.containers.container.removed and client.networks.net.removed


def test_a_create_failure_still_removes_the_network() -> None:
    ops, client, _ = _docker()
    client.containers.create_error = RuntimeError("no image")
    with pytest.raises(RuntimeError, match="no image"):
        ops.start_probe(PID)
    assert client.networks.net.removed


def test_a_network_that_will_not_go_does_not_mask_the_result() -> None:
    ops, client, _ = _docker()
    client.networks.net.fails = True
    assert _run(ops, PID, 60).exit_code == 0


def test_flooded_output_is_capped() -> None:
    ops, client, _ = _docker()
    client.out = [b"x" * (LOG_CAP + 10)]
    run = _run(ops, PID, 60)
    assert run.stdout_truncated and len(run.stdout) == LOG_CAP


def test_a_bad_probe_id_never_reaches_docker() -> None:
    ops, client, _ = _docker()
    with pytest.raises(ValueError):
        ops.start_probe("../../etc")
    assert client.networks.created == [] and client.containers.created == []


def test_image_size_and_info() -> None:
    ops, client, _ = _docker()
    assert ops.docker_info() == GOOD_INFO
    assert ops.image_size(CODER_DESKTOP_IMAGE) == 1234
    client.images.attrs = {"Size": "big"}
    assert ops.image_size(CODER_DESKTOP_IMAGE) is None
    client.images.attrs = None
    assert ops.image_size(CODER_DESKTOP_IMAGE) is None


def test_leftovers_are_removed_by_the_desktop_label_only() -> None:
    ops, client, _ = _docker()
    stale = FakeContainer(client)
    client.containers.listed = [stale]
    client.networks.listed = [FakeNetwork("jbcdp1"), FakeNetwork("jbcdp2", fails=True)]
    assert ops.remove_leftovers() == 2
    assert stale.removed
    want = {"label": "jbrain.coder.probe=desktop"}
    assert client.containers.filters == want and client.networks.filters == want


# --- HTTP routes ----------------------------------------------------------------------


@pytest.fixture
def desktop_client(
    gateway: FakeGateway,
) -> Iterator[tuple[TestClient, FakeDesktopDocker, Deferred]]:
    probes, fake, spawn = _probes()
    app = create_app(
        Settings(supervisor_token=TOKEN), gateway, watch_api=False, desktop=probes
    )
    with TestClient(app) as client:
        yield client, fake, spawn


def test_startup_sweeps_leftovers(
    desktop_client: tuple[TestClient, FakeDesktopDocker, Deferred],
) -> None:
    assert desktop_client[1].removed == 1


def test_routes_need_the_token(
    desktop_client: tuple[TestClient, FakeDesktopDocker, Deferred],
) -> None:
    client, _, spawn = desktop_client
    assert client.post("/coder/desktop-probe").status_code == 401
    assert client.get(f"/coder/desktop-probe/{PID}").status_code == 401
    assert spawn.pending == []


def test_route_lifecycle(
    desktop_client: tuple[TestClient, FakeDesktopDocker, Deferred],
) -> None:
    client, _, spawn = desktop_client
    resp = client.post(
        "/coder/desktop-probe", headers=AUTH, json={"image": "evil", "cmd": "sh"}
    )
    assert resp.status_code == 202
    probe_id = resp.json()["probe_id"]
    running = client.get(f"/coder/desktop-probe/{probe_id}", headers=AUTH).json()
    assert running["state"] == "running" and running["result"] is None
    busy = client.post("/coder/desktop-probe", headers=AUTH)
    assert busy.status_code == 409
    assert busy.json()["detail"] == "a desktop probe is already running"
    spawn.run_all()
    done = client.get(f"/coder/desktop-probe/{probe_id}", headers=AUTH).json()
    assert done["state"] == "done" and done["result"] == RESULT
    assert done["host"]["peak_memory_bytes"] == 3 * 10**8


def test_route_503_without_the_image(
    desktop_client: tuple[TestClient, FakeDesktopDocker, Deferred],
) -> None:
    client, fake, _ = desktop_client
    fake.size = None
    resp = client.post("/coder/desktop-probe", headers=AUTH)
    assert resp.status_code == 503 and "not built" in resp.json()["detail"]


@pytest.mark.parametrize("probe_id", ["0" * 32, "not-hex", "%2e%2e"])
def test_status_404s_unknown_and_malformed(
    desktop_client: tuple[TestClient, FakeDesktopDocker, Deferred], probe_id: str
) -> None:
    client, _, _ = desktop_client
    assert (
        client.get(f"/coder/desktop-probe/{probe_id}", headers=AUTH).status_code == 404
    )
    assert (
        client.get(f"/coder/desktop-probe/{'a' * 65}", headers=AUTH).status_code == 422
    )


def test_routes_503_when_not_configured(client: TestClient) -> None:
    assert client.post("/coder/desktop-probe", headers=AUTH).status_code == 503
    assert client.get(f"/coder/desktop-probe/{PID}", headers=AUTH).status_code == 503


def test_a_running_probe_reserves_its_memory_for_session_creates() -> None:
    probes, _, spawn = _probes()
    assert probes.reserved_gb() == 0.0
    probes.start()
    assert probes.reserved_gb() == float(DESKTOP_PROBE_MEM_GB)
    spawn.run_all()
    assert probes.reserved_gb() == 0.0
