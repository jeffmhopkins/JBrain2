"""The held-box one-shot (the Gufo probe) and the gateway around it.

The job stops the engine, runs a fixed script and puts the engine back. These run the
generated script for real under `sh` against a fake `docker` on PATH, so the
stop-then-restore is exercised, not pattern-matched; then the gateway's labels, the
orphan sweep and the reaper, against a fake Docker client.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from supervisor import gateway as gw
from supervisor import watchdog
from supervisor.gateway import (
    COMPOSE_ONEOFF_LABEL,
    COMPOSE_PROJECT_LABEL,
    COMPOSE_SERVICE_LABEL,
    ComposeDockerGateway,
    ContainerInfo,
    UnknownServiceError,
    UpdateStatus,
)
from tests.conftest import AUTH, FakeGateway

# A `docker` stand-in with STATE: a file per up engine under $STATE, so a stop really
# stops and the script's re-check sees it. STOP_FAIL makes `stop` fail; STOP_NOOP makes
# it "succeed" without stopping. The job (a stub inner script) logs which engines are up
# while it runs, which is what the hold assertions read.
_FAKE_DOCKER = """#!/bin/sh
echo "$*" >> "$LOG"
case "$1" in
  ps)
    # An up-state lookup sees what $STATE holds; a bare -aq lookup sees every engine.
    case "$*" in
      *status=running*) pool=$(ls "$STATE") ;;
      *) pool="gufo local-llm flash-next" ;;
    esac
    for s in $pool; do
      case "$*" in *"service=$s"*) echo "id-$s";; esac
    done ;;
  stop)
    [ -n "${STOP_FAIL:-}" ] && exit 1
    [ -n "${STOP_NOOP:-}" ] && exit 0
    shift 3
    for id in "$@"; do rm -f "$STATE/${id#id-}"; done ;;
  start)
    shift
    for id in "$@"; do touch "$STATE/${id#id-}"; done ;;
esac
exit 0
"""


def _run_script(
    tmp_path: Path,
    running: str,
    *,
    restore: str = "",
    job_rc: int = 0,
    **env_extra: str,
) -> tuple[int, list[str], str]:
    log = tmp_path / "docker.log"
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    for svc in running.split():
        (state / svc).touch()
    fake = tmp_path / "docker"
    fake.write_text(_FAKE_DOCKER)
    fake.chmod(0o755)
    inner = tmp_path / "src" / "deploy" / "gufo-probe-inner.sh"
    inner.parent.mkdir(parents=True, exist_ok=True)
    inner.write_text(
        'echo "job-with-up:[$(ls "$STATE" | tr \'\\n\' \' \')]" >> "$LOG"\n'
        'exit "$JOB_RC"\n'
    )
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "LOG": str(log),
        "STATE": str(state),
        "JOB_RC": str(job_rc),
        **env_extra,
    }
    proc = subprocess.run(
        ["sh", "-c", gw._gufo_probe_command("jbrain", False, restore)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return proc.returncode, calls, proc.stdout


def test_the_script_stops_the_running_engine_first_and_restarts_it(
    tmp_path: Path,
) -> None:
    rc, calls, out = _run_script(tmp_path, "gufo", restore="gufo")

    assert rc == 0, out
    acts = ("stop", "job-with-up:[]", "start")
    verbs = [c.split()[0] for c in calls if c.split()[0] in acts]
    assert verbs == ["stop", "job-with-up:[]", "start"], calls
    assert any(c.startswith("start id-gufo") for c in calls)
    # Every lookup is scoped to the project's long-running containers, never a one-off.
    for c in (c for c in calls if c.startswith("ps")):
        assert f"label={COMPOSE_PROJECT_LABEL}=jbrain" in c
        assert f"label={COMPOSE_ONEOFF_LABEL}=False" in c
    assert "restarting gufo" in out


def test_the_script_counts_a_paused_or_crash_looping_engine_as_up(
    tmp_path: Path,
) -> None:
    """A bare `docker ps` lists only what docker calls running, so a crash-looping
    (restarting) engine slipped past the stop and re-took its memory beside the run.
    The up check names every state `engine_up` counts, so it is STOPPED, not skipped."""
    _, calls, _ = _run_script(tmp_path, "gufo", restore="gufo")

    up_checks = [c for c in calls if c.startswith("ps") and "status=" in c]
    assert up_checks, calls
    for c in up_checks:
        for state in gw.ENGINE_UP_STATES:
            assert f"status={state}" in c
    assert {"running", "paused", "restarting"} <= gw.ENGINE_UP_STATES
    assert any(c.startswith("stop") and "id-gufo" in c for c in calls)


def test_the_script_stops_a_retired_engine_the_box_still_runs(tmp_path: Path) -> None:
    """Until its next update removes it, a box can still run the old standard gateway:
    its memory beside the job is the same freeze, so it is stopped and not put back."""
    rc, calls, _ = _run_script(tmp_path, "local-llm", restore="")

    assert rc == 0
    assert "job-with-up:[]" in calls
    assert any(c.startswith("stop") and "id-local-llm" in c for c in calls)
    assert not any(c.startswith("start") for c in calls)


def test_the_script_restores_the_engine_even_when_the_job_fails(
    tmp_path: Path,
) -> None:
    rc, calls, out = _run_script(tmp_path, "gufo", restore="gufo", job_rc=3)

    assert rc == 3
    assert any(c.startswith("start id-gufo") for c in calls)
    assert "exit 3" in out


def test_the_script_fails_closed_when_a_stop_fails(tmp_path: Path) -> None:
    rc, calls, out = _run_script(tmp_path, "gufo", restore="gufo", STOP_FAIL="1")

    assert rc != 0
    assert not any(c.startswith("job-with-up") for c in calls)
    assert "could not stop gufo" in out


def test_the_script_fails_closed_when_an_engine_survives_its_stop(
    tmp_path: Path,
) -> None:
    rc, calls, out = _run_script(tmp_path, "gufo", restore="gufo", STOP_NOOP="1")

    assert rc != 0
    assert not any(c.startswith("job-with-up") for c in calls)
    assert "still running" in out


@pytest.mark.parametrize("restore", ["local-llm", "flash-next", "api; rm -rf /"])
def test_the_hold_restores_only_gufo(restore: str) -> None:
    with pytest.raises(ValueError):
        gw._gufo_probe_command("jbrain", False, restore)


# --- the gateway: labels, orphans, the reaper ---------------------------------------


class _Container:
    def __init__(
        self,
        service: str = "",
        *,
        oneoff: bool = False,
        running: bool = True,
        labels: dict[str, str] | None = None,
        name: str = "",
    ) -> None:
        self.name = name
        self.labels = labels or {
            COMPOSE_PROJECT_LABEL: "jbrain",
            COMPOSE_SERVICE_LABEL: service,
            COMPOSE_ONEOFF_LABEL: "True" if oneoff else "False",
        }
        self.attrs: dict[str, Any] = {
            "State": {"Status": "running" if running else "exited", "Running": running},
            "Config": {"Image": "img"},
            "Created": "2026-10-01T00:00:00Z",
        }
        self.started = False
        self.removed = False

    def start(self) -> None:
        self.started = True
        self.attrs["State"].update(Status="running", Running=True)

    def remove(self, force: bool = False) -> None:
        self.removed = True


class _NotFound(Exception):
    pass


_NotFound.__name__ = "NotFound"

ORPHAN = gw.GUFO_PROBE_CONTAINERS[0]


class _Containers:
    def __init__(self, items: list[_Container]) -> None:
        self._items = items
        self.runs: list[dict[str, Any]] = []
        self.orphan: _Container | None = None

    def run(self, image: str, **kwargs: Any) -> None:
        self.runs.append(kwargs)

    def get(self, name: str) -> _Container:
        if name == ORPHAN and self.orphan and not self.orphan.removed:
            return self.orphan
        raise _NotFound(name)

    def list(self, all: bool = False, filters: dict[str, Any] | None = None) -> list:
        raw = (filters or {}).get("label", [])
        wanted = [raw] if isinstance(raw, str) else list(raw)

        def ok(c: _Container) -> bool:
            for w in wanted:
                key, sep, value = str(w).partition("=")
                if key not in c.labels or (sep and c.labels[key] != value):
                    return False
            return not c.removed

        return [c for c in self._items if ok(c)]


def _compose(items: list[_Container]) -> tuple[ComposeDockerGateway, _Containers]:
    containers = _Containers(items)
    client = type("C", (), {"containers": containers})()
    return ComposeDockerGateway(cast(Any, client), "jbrain", "/opt/jbrain2"), containers


def test_a_running_oneoff_never_stands_in_for_its_service() -> None:
    """`compose run gufo-probe` carries a service label too. A start aimed at the
    engine must reach the real (stopped) container, not a one-off of it."""
    real = _Container("gufo", running=False)
    run = _Container("gufo", oneoff=True)
    gateway, _ = _compose([run, real])

    gateway.start("gufo")

    assert real.started and not run.started
    assert [(c.service, c.state) for c in gateway.list_containers()] == [
        ("gufo", "running")
    ]
    # ...but it is not hidden either: it is listed as what it is.
    assert [c.service for c in gateway.list_oneoffs()] == ["gufo"]


def test_a_service_with_only_a_oneoff_is_not_provisioned() -> None:
    gateway, _ = _compose([_Container("gufo", oneoff=True)])

    with pytest.raises(UnknownServiceError):
        gateway.start("gufo")


def test_a_retired_engine_is_never_the_one_put_back() -> None:
    gateway, containers = _compose([_Container("local-llm")])
    gateway.start_gufo_probe(False)
    assert containers.runs[0]["labels"][gw.HOLD_RESTORE_LABEL] == ""


def _hung_probe(restore: str) -> _Container:
    epoch = int(time.time()) - gw._ONESHOT_MAX_RUNTIME_S - 60
    return _Container(
        labels={gw.ONESHOT_LABEL: "gufo-probe", gw.HOLD_RESTORE_LABEL: restore},
        name=f"jbrain-gufo-probe-{epoch}",
    )


def test_the_reaper_never_starts_gufo_beside_a_retired_engine() -> None:
    hung = _hung_probe("gufo")
    engine = _Container("gufo", running=False)
    gateway, _ = _compose([hung, engine, _Container("local-llm")])

    gateway.running_oneshot()

    assert hung.removed and not engine.started


def test_the_reaper_restores_nothing_when_the_run_will_not_die() -> None:
    hung = _hung_probe("gufo")
    engine = _Container("gufo", running=False)
    gateway, containers = _compose([hung, engine])
    stuck = _Container(name=ORPHAN)

    def refuse(force: bool = False) -> None:
        raise RuntimeError("device busy")

    stuck.remove = refuse  # type: ignore[method-assign]
    containers.orphan = stuck

    gateway.running_oneshot()

    assert not engine.started


def test_any_oneshot_start_clears_an_orphaned_probe_model() -> None:
    """An update must never start the engine beside a run nobody is tracking."""
    gateway, containers = _compose([])
    containers.orphan = _Container(name=ORPHAN)

    gateway.start_update()

    assert containers.orphan.removed
    assert len(containers.runs) == 1


def test_running_oneshot_names_the_kind() -> None:
    live = _Container(
        labels={gw.ONESHOT_LABEL: "refresh"}, name=f"jbrain-refresh-{int(time.time())}"
    )
    gateway, _ = _compose([live])
    assert gateway.running_oneshot() == "refresh"
    updater = _Container(
        labels={gw.UPDATER_LABEL: "1"}, name=f"jbrain-updater-{int(time.time())}"
    )
    gateway, _ = _compose([updater])
    assert gateway.running_oneshot() == "update"


# --- /oneshot, /status, the watchdog --------------------------------------------------


def test_oneshot_reports_what_is_in_flight(
    client: TestClient, gateway: FakeGateway
) -> None:
    assert client.get("/oneshot").status_code == 401
    assert client.get("/oneshot", headers=AUTH).json() == {"running": None}
    gateway.oneshot_running = "refresh"
    assert client.get("/oneshot", headers=AUTH).json() == {"running": "refresh"}


def test_status_lists_oneoffs_apart(client: TestClient, gateway: FakeGateway) -> None:
    gateway.oneoffs.append(
        ContainerInfo(
            service="gufo-probe",
            state="running",
            health=None,
            started_at=None,
            image="i",
        )
    )
    body = client.get("/status", headers=AUTH).json()
    assert [c["service"] for c in body["oneoffs"]] == ["gufo-probe"]
    assert "gufo-probe" not in [c["service"] for c in body["containers"]]


def test_the_perplexity_route_is_gone(client: TestClient) -> None:
    """It ran llama.cpp's perplexity tool from the retired Pooled engine's image."""
    resp = client.post(
        "/perplexity", json={"model_path": "/models/a/b.gguf"}, headers=AUTH
    )
    assert resp.status_code in (404, 405)
    assert client.get("/perplexity/status", headers=AUTH).status_code == 404


@pytest.mark.parametrize("kind", ["gufo-probe", "refresh"])
def test_the_watchdog_treats_a_held_box_and_a_refresh_as_busy(kind: str) -> None:
    class _Only:
        def update_status(self, tail: int) -> UpdateStatus:
            return UpdateStatus(state="none", exit_code=None, log_tail="")

        def oneshot_status(self, name: str, tail: int) -> UpdateStatus:
            state = "running" if name == kind else "none"
            return UpdateStatus(state=state, exit_code=None, log_tail="")

    assert watchdog._update_running(cast(Any, _Only())) is True
