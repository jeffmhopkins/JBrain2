"""The Coder runtime check and build-speed probe (CODER_SESSIONS_PLAN C0).

Three layers, each against a fake: the probe logic (coder.py) against a fake docker
boundary, the gateway's docker calls against a fake docker client, and the HTTP routes
against a fake probe holder. What is pinned is the fixed-command discipline (nothing
from a request reaches docker; every limit is a constant), and that the probe's output
is treated as hostile: capped, parsed by schema, never trusted.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any, cast

import pytest
from docker.errors import ImageNotFound
from fastapi.testclient import TestClient

from supervisor import coder as coder_mod
from supervisor.app import create_app
from supervisor.coder import (
    MAX_DMESG_CHARS,
    MAX_KEPT_PROBES,
    CoderProbes,
    ProbeBusyError,
    ProbeUnavailableError,
    check_runtime,
    parse_probe_output,
)
from supervisor.config import Settings
from supervisor.gateway import (
    CODER_IMAGE,
    CODER_KIND_LABEL,
    CODER_LABEL,
    CODER_PROBE_LOG_CAP,
    ComposeDockerGateway,
    ProbeRun,
    _read_capped,
)
from tests.conftest import AUTH, TOKEN

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tests.conftest import FakeGateway

GOOD_INFO: dict[str, Any] = {
    "Runtimes": {"runc": {}, "runsc": {"path": "/usr/local/bin/runsc"}},
    "CgroupDriver": "systemd",
    "CgroupVersion": "2",
}
RESULT: dict[str, Any] = {
    "ok": True,
    "npm_ci_s": 12.5,
    "build_s": 30,
    "dmesg_head": "[    0.000000] Starting gVisor...",
    "cgroup": "0::/jbrain.slice/jbrain-coder.slice/docker-abc.scope",
    "pids_limit_held": True,
    "error": None,
}


def _line(obj: Any) -> bytes:
    return (json.dumps(obj) + "\n").encode()


# --- runtime check ------------------------------------------------------------


def test_runtime_ready_when_runsc_systemd_and_cgroup_v2() -> None:
    check = check_runtime(GOOD_INFO)
    assert (check.runsc, check.systemd_cgroup, check.reason) == (True, True, None)


def test_runtime_names_every_missing_piece() -> None:
    check = check_runtime(
        {"Runtimes": {"runc": {}}, "CgroupDriver": "cgroupfs", "CgroupVersion": "1"}
    )
    assert check.runsc is False and check.systemd_cgroup is False
    assert check.reason is not None
    assert "runsc" in check.reason
    assert "cgroupfs" in check.reason
    assert "cgroup v2" in check.reason


def test_runtime_survives_a_malformed_info_payload() -> None:
    check = check_runtime({"Runtimes": ["runsc"]})
    assert check.runsc is False and check.reason


# --- parsing the untrusted result line ---------------------------------------


def test_parses_the_last_line_only() -> None:
    noise = _line({"ok": False}) + b"not json\n"
    result, why = parse_probe_output(noise + _line(RESULT) + b"\n  \n", False)
    assert why is None
    assert result == {**RESULT, "build_s": 30.0}


@pytest.mark.parametrize(
    ("stdout", "truncated", "reason"),
    [
        (b"", False, "no result line"),
        (b"\n \n", False, "no result line"),
        (b"{not json\n", False, "not JSON"),
        (b"[" * 100_000 + b"\n", False, "not JSON"),
        (_line([1, 2]), False, "schema"),
        (_line({"npm_ci_s": 1}), False, "schema"),
        (_line({"ok": "yes"}), False, "schema"),
        (_line({**RESULT, "npm_ci_s": "fast"}), False, "schema"),
        (_line({**RESULT, "build_s": True}), False, "schema"),
        (_line({**RESULT, "build_s": -1}), False, "schema"),
        (b'{"ok": true, "build_s": Infinity}\n', False, "schema"),
        (_line({**RESULT, "cgroup": 7}), False, "schema"),
        (_line({**RESULT, "pids_limit_held": "yes"}), False, "schema"),
        (_line(RESULT), True, "64 KiB"),
    ],
)
def test_hostile_or_malformed_output_is_a_reason_not_a_crash(
    stdout: bytes, truncated: bool, reason: str
) -> None:
    result, why = parse_probe_output(stdout, truncated)
    assert result is None
    assert why is not None and reason in why


def test_strings_are_capped_and_unknown_keys_dropped() -> None:
    line = _line({**RESULT, "dmesg_head": "x" * 100_000, "run_this": "rm -rf /"})
    result, why = parse_probe_output(line, False)
    assert why is None and result is not None
    assert len(result["dmesg_head"]) == MAX_DMESG_CHARS
    assert "run_this" not in result


def test_missing_optional_fields_read_as_null() -> None:
    result, why = parse_probe_output(
        _line({"ok": False, "error": "npm ci failed"}), False
    )
    assert why is None and result is not None
    assert result["npm_ci_s"] is None and result["error"] == "npm ci failed"


# --- the probe holder against a fake docker boundary ---------------------------


class FakeCoderDocker:
    def __init__(self) -> None:
        self.info: dict[str, Any] | Exception = dict(GOOD_INFO)
        self.image: bool | Exception = True
        self.runs: dict[str, ProbeRun | Exception] = {
            "runsc": ProbeRun(0, _line(RESULT), False, ""),
            "runc": ProbeRun(0, _line(RESULT), False, ""),
        }
        self.calls: list[tuple[str, str, float]] = []
        self.removed = 0
        self.remove_error: Exception | None = None

    def docker_info(self) -> dict[str, Any]:
        if isinstance(self.info, Exception):
            raise self.info
        return self.info

    def image_present(self, ref: str) -> bool:
        assert ref == CODER_IMAGE
        if isinstance(self.image, Exception):
            raise self.image
        return self.image

    def run_coder_probe(
        self, probe_id: str, runtime: str, timeout_s: float
    ) -> ProbeRun:
        self.calls.append((probe_id, runtime, timeout_s))
        run = self.runs[runtime]
        if isinstance(run, Exception):
            raise run
        return run

    def remove_coder_probes(self) -> int:
        if self.remove_error is not None:
            raise self.remove_error
        self.removed += 1
        return 2


class Deferred:
    """Holds the probe's work instead of starting a thread, so a test can look at the
    running state and then run it to completion on its own schedule."""

    def __init__(self) -> None:
        self.pending: list[Callable[[], None]] = []

    def __call__(self, work: Callable[[], None]) -> None:
        self.pending.append(work)

    def run_all(self) -> None:
        while self.pending:
            self.pending.pop(0)()


def _probes(
    docker: FakeCoderDocker | None = None,
) -> tuple[CoderProbes, FakeCoderDocker, Deferred]:
    fake = docker or FakeCoderDocker()
    spawn = Deferred()
    return CoderProbes(fake, timeout_s=1200, spawn=spawn), fake, spawn


def test_a_probe_runs_gvisor_then_runc_and_reports_both() -> None:
    probes, fake, spawn = _probes()
    probe_id = probes.start()
    assert probes.status(probe_id) == {
        "state": "running",
        "runsc": None,
        "runc": None,
        "error": None,
    }
    spawn.run_all()
    assert [(r, t) for _, r, t in fake.calls] == [("runsc", 1200), ("runc", 1200)]
    assert all(pid == probe_id for pid, _, _ in fake.calls)
    status = probes.status(probe_id)
    assert status is not None
    assert status["state"] == "done" and status["error"] is None
    assert status["runsc"]["npm_ci_s"] == 12.5 and status["runc"]["build_s"] == 30.0


def test_a_second_probe_is_refused_while_one_runs() -> None:
    probes, _, spawn = _probes()
    probes.start()
    with pytest.raises(ProbeBusyError):
        probes.start()
    spawn.run_all()
    probes.start()  # finished, so the next one may run


def test_no_probe_without_the_runtime() -> None:
    fake = FakeCoderDocker()
    fake.info = {**GOOD_INFO, "Runtimes": {"runc": {}}}
    probes, _, spawn = _probes(fake)
    with pytest.raises(ProbeUnavailableError, match="runsc"):
        probes.start()
    assert spawn.pending == []


def test_no_probe_when_docker_info_fails() -> None:
    fake = FakeCoderDocker()
    fake.info = ConnectionError("socket gone")
    probes, _, _ = _probes(fake)
    check = probes.runtime()
    assert (
        check.runsc is False and check.reason == "docker info failed (ConnectionError)"
    )
    with pytest.raises(ProbeUnavailableError, match="docker info failed"):
        probes.start()


def test_no_probe_without_the_image() -> None:
    fake = FakeCoderDocker()
    fake.image = False
    probes, _, spawn = _probes(fake)
    with pytest.raises(ProbeUnavailableError, match="not built"):
        probes.start()
    fake.image = RuntimeError("daemon hiccup")
    with pytest.raises(ProbeUnavailableError, match="could not look up"):
        probes.start()
    assert spawn.pending == []


def test_a_timed_out_probe_is_reported_as_killed() -> None:
    fake = FakeCoderDocker()
    fake.runs["runsc"] = ProbeRun(None, _line(RESULT), False, "vite: building...\n")
    probes, _, spawn = _probes(fake)
    probe_id = probes.start()
    spawn.run_all()
    status = probes.status(probe_id)
    assert status is not None
    assert status["state"] == "failed"
    # Whatever a killed probe printed is not its result line.
    assert status["runsc"] is None and status["runc"] is not None
    assert "runsc: did not finish within 20 min; killed" in status["error"]
    assert "stderr tail: vite: building..." in status["error"]


def test_a_probe_that_fails_to_run_does_not_stop_the_other() -> None:
    fake = FakeCoderDocker()
    fake.runs["runsc"] = RuntimeError("unknown runtime specified runsc")
    fake.runs["runc"] = ProbeRun(1, b"garbage\n", False, "")
    probes, _, spawn = _probes(fake)
    probe_id = probes.start()
    spawn.run_all()
    status = probes.status(probe_id)
    assert status is not None and status["state"] == "failed"
    assert "runsc: could not run (RuntimeError: unknown runtime" in status["error"]
    assert "runc: the probe's last line is not JSON (exit 1)" in status["error"]


def test_status_refuses_malformed_and_unknown_ids() -> None:
    probes, _, _ = _probes()
    assert probes.status("../../etc") is None
    assert probes.status("A" * 32) is None
    assert probes.status("0" * 32) is None


def test_only_the_last_probes_are_kept() -> None:
    probes, _, spawn = _probes()
    first = probes.start()
    spawn.run_all()
    for _ in range(MAX_KEPT_PROBES):
        probes.start()
        spawn.run_all()
    assert probes.status(first) is None


def test_a_forgotten_probe_finishing_late_is_dropped() -> None:
    probes, _, spawn = _probes()
    probe_id = probes.start()
    probes._probes.clear()  # as if evicted while it ran
    spawn.run_all()
    assert probes.status(probe_id) is None


def test_cleanup_is_best_effort() -> None:
    probes, fake, _ = _probes()
    assert probes.cleanup_leftovers() == 2
    fake.remove_error = RuntimeError("daemon down")
    assert probes.cleanup_leftovers() == 0


def test_the_default_spawn_runs_the_work_on_a_thread() -> None:
    done = threading.Event()
    coder_mod._spawn(done.set)
    assert done.wait(5)


# --- the gateway's docker calls against a fake client -------------------------


class FakeStream:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        return iter(self._chunks)

    def close(self) -> None:
        self.closed = True


class FakeProbeContainer:
    def __init__(self, stdout: list[bytes], stderr: list[bytes]) -> None:
        self.stdout, self.stderr = stdout, stderr
        self.wait_result: dict[str, Any] | Exception = {"StatusCode": 0}
        self.start_error: Exception | None = None
        self.killed = False
        self.removed = False
        self.log_kwargs: list[dict[str, Any]] = []
        self.streams: list[FakeStream] = []

    def start(self) -> None:
        if self.start_error is not None:
            raise self.start_error

    def wait(self, timeout: float) -> dict[str, Any]:
        self.wait_timeout = timeout
        if isinstance(self.wait_result, Exception):
            raise self.wait_result
        return self.wait_result

    def kill(self) -> None:
        self.killed = True
        raise RuntimeError("already dead")  # must not escape

    def logs(self, **kwargs: Any) -> FakeStream:
        self.log_kwargs.append(kwargs)
        stream = FakeStream(self.stdout if kwargs["stdout"] else self.stderr)
        self.streams.append(stream)
        return stream

    def remove(self, force: bool = False) -> None:
        assert force
        self.removed = True


class FakeLabelled:
    def __init__(self, fails: bool = False) -> None:
        self.fails = fails
        self.removed = False

    def remove(self, force: bool = False) -> None:
        if self.fails:
            raise RuntimeError("gone already")
        self.removed = True


class FakeProbeClient:
    def __init__(self, container: FakeProbeContainer) -> None:
        self.container = container
        self.create_args: tuple[str, dict[str, Any]] | None = None
        self.labelled: list[FakeLabelled] = []
        self.list_filters: dict[str, str] | None = None
        self.present = True
        outer = self

        class Containers:
            def create(self, image: str, **kwargs: Any) -> FakeProbeContainer:
                outer.create_args = (image, kwargs)
                return outer.container

            def list(self, all: bool, filters: dict[str, str]) -> list[FakeLabelled]:
                assert all
                outer.list_filters = filters
                return outer.labelled

        class Images:
            def get(self, ref: str) -> object:
                if not outer.present:
                    raise ImageNotFound(ref)
                return object()

        self.containers = Containers()
        self.images = Images()

    def info(self) -> dict[str, Any]:
        return GOOD_INFO


def _gateway(
    container: FakeProbeContainer,
) -> tuple[ComposeDockerGateway, FakeProbeClient]:
    client = FakeProbeClient(container)
    gw = ComposeDockerGateway(
        cast(Any, client), project="jbrain", project_dir="/opt/jbrain2"
    )
    return gw, client


PID = "0123456789abcdef0123456789abcdef"


def test_the_probe_container_is_fixed_and_contained() -> None:
    container = FakeProbeContainer([_line(RESULT)], [b"npm notice\n"])
    gw, client = _gateway(container)
    run = gw.run_coder_probe(PID, "runsc", 1200)
    assert client.create_args is not None
    image, kwargs = client.create_args
    assert image == "jbrain2-coder:local"
    assert kwargs["entrypoint"] == ["/usr/local/bin/coder-probe"]
    assert "command" not in kwargs
    assert kwargs["runtime"] == "runsc"
    assert kwargs["network_mode"] == "none"
    assert kwargs["cgroup_parent"] == "jbrain-coder.slice"
    assert kwargs["pids_limit"] == 256
    assert kwargs["mem_limit"] == kwargs["memswap_limit"] == "4g"
    assert kwargs["cap_drop"] == ["ALL"]
    assert kwargs["cap_add"] == ["SYSLOG"]
    assert kwargs["labels"] == {CODER_LABEL: PID, CODER_KIND_LABEL: "probe"}
    assert kwargs["environment"] == {"CODER_PROBE_PIDS": "256"}
    assert "auto_remove" not in kwargs and "volumes" not in kwargs
    assert "mounts" not in kwargs
    assert container.wait_timeout == 1200
    assert run == ProbeRun(0, _line(RESULT), False, "npm notice\n")
    assert all(
        kw["follow"] is False and kw["stream"] is True for kw in container.log_kwargs
    )
    assert all(s.closed for s in container.streams)
    assert container.removed


@pytest.mark.parametrize(
    ("probe_id", "runtime"),
    [
        ("../x", "runsc"),
        (PID + "0", "runsc"),
        (PID.upper(), "runsc"),
        (PID, "kata"),
        (PID, "runsc --privileged"),
    ],
)
def test_the_gateway_rechecks_its_two_inputs(probe_id: str, runtime: str) -> None:
    gw, client = _gateway(FakeProbeContainer([], []))
    with pytest.raises(ValueError):
        gw.run_coder_probe(probe_id, runtime, 1)
    assert client.create_args is None


def test_a_probe_past_its_timeout_is_killed_and_removed() -> None:
    container = FakeProbeContainer([b"partial"], [])
    container.wait_result = TimeoutError("read timed out")
    gw, _ = _gateway(container)
    run = gw.run_coder_probe(PID, "runc", 5)
    assert run.exit_code is None
    assert container.killed and container.removed


def test_a_flooded_stdout_is_read_only_to_the_cap() -> None:
    chunk = b"y" * 40_000
    container = FakeProbeContainer([chunk, chunk, chunk, chunk], [b"e" * 5000])
    gw, _ = _gateway(container)
    run = gw.run_coder_probe(PID, "runc", 5)
    assert run.stdout_truncated and len(run.stdout) == CODER_PROBE_LOG_CAP
    assert len(run.stderr_tail) == 1024


def test_a_container_that_fails_to_start_is_still_removed() -> None:
    container = FakeProbeContainer([], [])
    container.start_error = RuntimeError("unknown or invalid runtime name: runsc")
    gw, _ = _gateway(container)
    with pytest.raises(RuntimeError, match="runsc"):
        gw.run_coder_probe(PID, "runsc", 5)
    assert container.removed


def test_read_capped_takes_a_plain_iterable() -> None:
    assert _read_capped([b"ab", b"cd"], cap=10) == (b"abcd", False)
    assert _read_capped(iter([b"abcdef"]), cap=3) == (b"abc", True)


def test_image_lookup_and_info() -> None:
    gw, client = _gateway(FakeProbeContainer([], []))
    assert gw.docker_info() == GOOD_INFO
    assert gw.image_present(CODER_IMAGE) is True
    client.present = False
    assert gw.image_present(CODER_IMAGE) is False


def test_the_sweep_removes_probes_by_kind_and_survives_a_failure() -> None:
    gw, client = _gateway(FakeProbeContainer([], []))
    ok, gone = FakeLabelled(), FakeLabelled(fails=True)
    client.labelled = [ok, gone]
    assert gw.remove_coder_probes() == 1
    assert ok.removed
    assert client.list_filters == {"label": "jbrain.coder.kind=probe"}


# --- HTTP routes ----------------------------------------------------------------


@pytest.fixture
def coder_client(
    gateway: FakeGateway,
) -> Iterator[tuple[TestClient, FakeCoderDocker, Deferred]]:
    probes, fake, spawn = _probes()
    app = create_app(
        Settings(supervisor_token=TOKEN), gateway, watch_api=False, coder=probes
    )
    with TestClient(app) as client:
        yield client, fake, spawn


def test_startup_sweeps_leftover_probe_containers(
    coder_client: tuple[TestClient, FakeCoderDocker, Deferred],
) -> None:
    _, fake, _ = coder_client
    assert fake.removed == 1


def test_routes_need_the_token(
    coder_client: tuple[TestClient, FakeCoderDocker, Deferred],
) -> None:
    client, _, spawn = coder_client
    assert client.get("/coder/runtime").status_code == 401
    assert client.post("/coder/probe").status_code == 401
    assert client.get(f"/coder/probe/{PID}").status_code == 401
    assert spawn.pending == []


def test_runtime_route(
    coder_client: tuple[TestClient, FakeCoderDocker, Deferred],
) -> None:
    client, fake, _ = coder_client
    assert client.get("/coder/runtime", headers=AUTH).json() == {
        "runsc": True,
        "systemd_cgroup": True,
        "reason": None,
        # No smoke holder wired here, so the host half reads as not ready.
        "input_rule": False,
        "slice": False,
    }
    fake.info = {**GOOD_INFO, "CgroupDriver": "cgroupfs"}
    body = client.get("/coder/runtime", headers=AUTH).json()
    assert body["systemd_cgroup"] is False and "cgroupfs" in body["reason"]


def test_probe_route_lifecycle(
    coder_client: tuple[TestClient, FakeCoderDocker, Deferred],
) -> None:
    client, _, spawn = coder_client
    # A body is ignored: nothing a caller sends reaches the probe.
    resp = client.post(
        "/coder/probe", headers=AUTH, json={"image": "evil", "cmd": "sh"}
    )
    assert resp.status_code == 202
    probe_id = resp.json()["probe_id"]
    assert (
        client.get(f"/coder/probe/{probe_id}", headers=AUTH).json()["state"]
        == "running"
    )
    busy = client.post("/coder/probe", headers=AUTH)
    assert busy.status_code == 409
    spawn.run_all()
    done = client.get(f"/coder/probe/{probe_id}", headers=AUTH).json()
    assert done["state"] == "done"
    assert done["runsc"]["dmesg_head"].endswith("Starting gVisor...")


def test_probe_route_503_without_runtime_or_image(
    coder_client: tuple[TestClient, FakeCoderDocker, Deferred],
) -> None:
    client, fake, _ = coder_client
    fake.info = {**GOOD_INFO, "Runtimes": {}}
    resp = client.post("/coder/probe", headers=AUTH)
    assert resp.status_code == 503 and "runsc" in resp.json()["detail"]
    fake.info = dict(GOOD_INFO)
    fake.image = False
    resp = client.post("/coder/probe", headers=AUTH)
    assert resp.status_code == 503 and "not built" in resp.json()["detail"]


@pytest.mark.parametrize("probe_id", ["0" * 32, "not-hex", "A" * 32, "%2e%2e"])
def test_status_route_404s_unknown_and_malformed_ids(
    coder_client: tuple[TestClient, FakeCoderDocker, Deferred], probe_id: str
) -> None:
    client, _, _ = coder_client
    assert client.get(f"/coder/probe/{probe_id}", headers=AUTH).status_code == 404


def test_status_route_bounds_the_id_length(
    coder_client: tuple[TestClient, FakeCoderDocker, Deferred],
) -> None:
    client, _, _ = coder_client
    assert client.get(f"/coder/probe/{'a' * 65}", headers=AUTH).status_code == 422


def test_routes_503_when_not_configured(client: TestClient) -> None:
    assert client.get("/coder/runtime", headers=AUTH).status_code == 503
    assert client.post("/coder/probe", headers=AUTH).status_code == 503
    assert client.get(f"/coder/probe/{PID}", headers=AUTH).status_code == 503


def test_only_runsc_gets_syslog() -> None:
    # Under runc CAP_SYSLOG would read the host kernel's log; gVisor's dmesg is virtual.
    container = FakeProbeContainer([_line(RESULT)], [])
    gw, client = _gateway(container)
    gw.run_coder_probe(PID, "runc", 1200)
    assert client.create_args is not None
    assert client.create_args[1]["cap_add"] == []
