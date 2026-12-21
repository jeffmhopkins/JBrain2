"""Update history and per-step timings, read off the updater containers' own logs."""

from __future__ import annotations

from typing import Any, cast

from fastapi.testclient import TestClient

from supervisor.gateway import UPDATER_LABEL, ComposeDockerGateway, UpdateRun
from supervisor.update_runs import duration_seconds, parse_docker_time, step_timings
from tests.conftest import AUTH

LOG = "\n".join(
    [
        "2026-12-20T10:00:00.123456789Z [update] starting (90 GB available)",
        "2026-12-20T10:00:30.000000000Z backup: wrote db.dump",
        "2026-12-20T10:01:00.000000000Z [update] pulling latest main",
        "2026-12-20T10:01:05.500000000Z [update] building images (rev v1-2-gabc)",
        "2026-12-20T10:09:05.500000000Z #12 DONE 480.0s",
        "2026-12-20T10:09:10.000000000Z [update] complete",
    ]
)


def test_steps_run_from_one_marker_to_the_next_and_the_last_to_the_finish() -> None:
    steps = step_timings(LOG, "2026-12-20T10:09:12.000000000Z")
    assert [(s.line.split(" (")[0], s.duration_s) for s in steps] == [
        ("starting", 59.9),
        ("pulling latest main", 5.5),
        ("building images", 484.5),
        ("complete", 2.0),
    ]
    assert steps[2].offset_s == 65.4
    assert steps[0].started_at == "2026-12-20T10:00:00.123456789Z"


def test_a_running_update_ends_its_last_step_at_its_last_line() -> None:
    log = LOG.rsplit("\n", 1)[0]
    steps = step_timings(log, None)
    assert steps[-1].line.startswith("building images")
    assert steps[-1].duration_s == 480.0


def test_lines_without_a_timestamp_or_marker_are_not_steps() -> None:
    assert step_timings("[update] starting\nplain text", None) == []
    assert step_timings("", "2026-12-20T10:00:00Z") == []


def test_docker_times_parse_with_nanoseconds_and_zero_time_is_none() -> None:
    at = parse_docker_time("2026-12-20T10:00:00.123456789Z")
    assert at is not None and at.microsecond == 123456
    assert parse_docker_time("0001-01-01T00:00:00Z") is None
    assert parse_docker_time("garbage") is None
    assert parse_docker_time(None) is None
    assert duration_seconds("2026-12-20T10:00:00Z", "2026-12-20T10:12:30.5Z") == 750.5
    assert duration_seconds("2026-12-20T10:00:00Z", None) is None


def _run(name: str, *, finished: str | None = "2026-12-20T10:09:12Z") -> UpdateRun:
    return UpdateRun(
        name=name,
        state="exited" if finished else "running",
        exit_code=0 if finished else None,
        started_at="2026-12-20T10:00:00Z",
        finished_at=finished,
    )


def test_runs_route_lists_each_update_with_its_duration(
    client: TestClient, gateway: Any
) -> None:
    gateway.update_run_logs["jbrain-updater-2"] = (_run("jbrain-updater-2"), LOG)
    gateway.update_run_logs["jbrain-updater-1"] = (
        _run("jbrain-updater-1", finished=None),
        "",
    )
    body = client.get("/update/runs?limit=5", headers=AUTH).json()
    assert body["runs"][0] == {
        "name": "jbrain-updater-2",
        "state": "exited",
        "exit_code": 0,
        "started_at": "2026-12-20T10:00:00Z",
        "finished_at": "2026-12-20T10:09:12Z",
        "duration_s": 552.0,
    }
    assert body["runs"][1]["duration_s"] is None


def test_run_log_route_reads_the_whole_log_for_steps_and_trims_the_text(
    client: TestClient, gateway: Any
) -> None:
    gateway.update_run_logs["jbrain-updater-2"] = (_run("jbrain-updater-2"), LOG)
    body = client.get("/update/runs/jbrain-updater-2/log?tail=2", headers=AUTH).json()
    assert gateway.update_run_log_reads == [("jbrain-updater-2", None, True)]
    assert body["log_tail"].splitlines() == LOG.splitlines()[-2:]
    assert len(body["steps"]) == 4
    assert body["run"]["duration_s"] == 552.0


def test_run_log_route_refuses_other_names_and_unknown_runs(
    client: TestClient,
) -> None:
    assert client.get("/update/runs", headers={}).status_code == 401
    assert client.get("/update/runs/api/log", headers=AUTH).status_code == 422
    assert (
        client.get("/update/runs/jbrain-updater-9/log", headers=AUTH).status_code == 404
    )


class _Container:
    def __init__(self, name: str, created: str, state: dict[str, Any]) -> None:
        self.name = name
        self.attrs = {"Created": created, "State": state}
        self.log_calls: list[dict[str, Any]] = []

    def logs(self, **kwargs: Any) -> bytes:
        self.log_calls.append(kwargs)
        return b"2026-12-20T10:00:00Z [update] starting\n"


class _Containers:
    def __init__(self, items: list[_Container]) -> None:
        self.items = items
        self.filters: list[Any] = []

    def list(self, all: bool = False, filters: Any = None) -> list[_Container]:
        self.filters.append(filters)
        return self.items


def _gateway(items: list[_Container]) -> tuple[ComposeDockerGateway, _Containers]:
    containers = _Containers(items)
    client = type("_Client", (), {"containers": containers})()
    return ComposeDockerGateway(cast(Any, client), "jbrain", "/opt/jbrain2"), containers


def test_gateway_lists_updater_containers_newest_first() -> None:
    old = _Container(
        "jbrain-updater-1",
        "2026-12-01T00:00:00Z",
        {
            "Running": False,
            "ExitCode": 1,
            "StartedAt": "2026-12-01T00:00:01Z",
            "FinishedAt": "2026-12-01T00:10:00Z",
        },
    )
    new = _Container(
        "jbrain-updater-2",
        "2026-12-20T00:00:00Z",
        {
            "Running": True,
            "StartedAt": "2026-12-20T00:00:01Z",
            "FinishedAt": "0001-01-01T00:00:00Z",
        },
    )
    gw, containers = _gateway([old, new])
    runs = gw.update_runs(10)
    assert [r.name for r in runs] == ["jbrain-updater-2", "jbrain-updater-1"]
    assert runs[0].state == "running" and runs[0].finished_at is None
    assert runs[1].exit_code == 1 and runs[1].finished_at == "2026-12-01T00:10:00Z"
    assert containers.filters[0] == {"label": f"{UPDATER_LABEL}=1"}
    assert len(gw.update_runs(1)) == 1


def test_gateway_reads_a_log_only_from_an_updater_container() -> None:
    run = _Container("jbrain-updater-2", "2026-12-20T00:00:00Z", {"Running": False})
    gw, containers = _gateway([run])
    found = gw.update_run_log("jbrain-updater-2", None, timestamps=True)
    assert found is not None
    assert found[1].startswith("2026-12-20T10:00:00Z [update]")
    assert run.log_calls == [{"tail": "all", "timestamps": True}]
    assert containers.filters[-1] == {"label": f"{UPDATER_LABEL}=1"}
    assert gw.update_run_log("jbrain-db-1", 10, timestamps=False) is None


def test_update_status_carries_the_runs_times_and_hides_dockers_zero_time() -> None:
    running = _Container(
        "jbrain-updater-3",
        "2026-12-21T00:00:00Z",
        {
            "Running": True,
            "StartedAt": "2026-12-21T00:00:01Z",
            "FinishedAt": "0001-01-01T00:00:00Z",
        },
    )
    running.attrs["Config"] = {"Labels": {UPDATER_LABEL: "1"}}
    gw, _ = _gateway([running])
    status = gw.update_status(5)
    assert status.started_at == "2026-12-21T00:00:01Z"
    assert status.finished_at is None
