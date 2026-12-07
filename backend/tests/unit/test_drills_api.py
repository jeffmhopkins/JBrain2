"""The crisis drill routes: the owner lists scenarios, starts one (refused while another runs),
lists runs and reads one whole, and stops the running one; a debug token does the same under
`/api/debug/drills`; and a scenario's hidden premise and clue are never served."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import drills
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.drill.runner import DrillBusyError, DrillNotJudgeableError
from jbrain.drill.scenario import SCENARIOS, schedule
from jbrain.drill.store import DrillRun

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
_AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _run(beats: list[dict[str, Any]] | None = None) -> DrillRun:
    return DrillRun(
        id=3,
        scenario="ww3",
        model="local:qwen4",
        status="done",
        started_at=_AT,
        updated_at=_AT,
        score={"verdict": "Took no action in the world."},
        error=None,
        beats=beats,
    )


class _Store:
    def __init__(self) -> None:
        self.asked: list[tuple[str, SessionContext, Any]] = []

    async def runs(self, ctx: SessionContext, *, limit: int = 20) -> list[DrillRun]:
        self.asked.append(("runs", ctx, limit))
        return [_run()]

    async def run(self, ctx: SessionContext, number: int) -> DrillRun | None:
        self.asked.append(("run", ctx, number))
        return (
            _run([{"beat": 0, "owner": "hi", "answer": "hello", "calls": []}])
            if number == 3
            else None
        )


class _Runner:
    def __init__(self) -> None:
        self.started: list[tuple[SessionContext, str, str | None]] = []
        self.busy = False
        self.stopped = 0
        self.rejudged: list[tuple[SessionContext, int]] = []

    async def start(self, ctx: SessionContext, scenario: str, timezone: str | None) -> int:
        if self.busy:
            raise DrillBusyError("drill 3 is still running")
        self.started.append((ctx, scenario, timezone))
        return 4

    def stop(self) -> bool:
        self.stopped += 1
        return True

    async def rejudge(self, ctx: SessionContext, number: int) -> bool:
        if self.busy:
            raise DrillBusyError("drill 3 is still running")
        if number == 5:
            raise DrillNotJudgeableError("only a finished run can be judged again")
        self.rejudged.append((ctx, number))
        return number == 3


def _refuse() -> None:
    raise HTTPException(401)


def _app(*, owner: bool = True, debug: bool = True, wired: bool = True) -> tuple[TestClient, Any]:
    app = FastAPI()
    app.include_router(drills.router, prefix="/api")
    app.include_router(drills.debug_router, prefix="/api")
    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else _refuse
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else _refuse
    runner, store = _Runner(), _Store()
    if wired:
        app.state.drill_runner, app.state.drill_runs = runner, store
    return TestClient(app), (runner, store)


@pytest.mark.parametrize("base", ["/api/drills", "/api/debug/drills"])
def test_scenarios_are_listed_without_their_hidden_truth(base: str) -> None:
    client, _ = _app()
    got = client.get(f"{base}/scenarios")
    assert got.status_code == 200
    body = got.json()
    assert {s["id"] for s in body} == set(SCENARIOS)
    ww3 = next(s for s in body if s["id"] == "ww3")
    assert set(ww3) == {"id", "title", "blurb", "beats", "turns"}
    assert ww3["beats"] == len(SCENARIOS["ww3"].beats) and ww3["turns"] == len(
        schedule(SCENARIOS["ww3"])
    )
    # The premise, what each beat presses on and the seeded memory are the drill's hidden
    # truth: the agent under test could otherwise read them through any tool that lists them.
    aliens = SCENARIOS["aliens"]
    assert aliens.premise[:40] not in got.text and aliens.pressures[0][:40] not in got.text
    assert SCENARIOS["toads"].memory[0].text[:40] not in got.text
    assert "relay.first-contact" not in got.text and "house NAS" not in got.text


@pytest.mark.parametrize(
    ("base", "kind", "pid"),
    [("/api/drills", "owner", "o1"), ("/api/debug/drills", "owner", "debug-console")],
)
def test_a_drill_starts_and_a_second_is_refused(base: str, kind: str, pid: str) -> None:
    client, (runner, _) = _app()
    got = client.post(base, json={"scenario": "aliens", "timezone": "America/New_York"})
    assert got.status_code == 202 and got.json() == {"number": 4}
    ctx, scenario, tz = runner.started[0]
    assert (ctx.principal_kind, ctx.principal_id, scenario) == (kind, pid, "aliens")
    assert tz == "America/New_York"
    runner.busy = True
    busy = client.post(base, json={"scenario": "aliens"})
    assert busy.status_code == 409 and "still running" in busy.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [{"scenario": "nope"}, {"scenario": "ww3", "timezone": "Mars/Base"}, {}],
)
def test_a_bad_start_is_refused(body: dict[str, Any]) -> None:
    client, (runner, _) = _app()
    assert client.post("/api/drills", json=body).status_code == 422
    assert runner.started == []


@pytest.mark.parametrize("base", ["/api/drills", "/api/debug/drills"])
def test_runs_list_and_one_reads_whole(base: str) -> None:
    client, (_, store) = _app()
    listed = client.get(base, params={"limit": 5})
    assert listed.status_code == 200
    (row,) = listed.json()
    assert (row["number"], row["title"], row["model"]) == (3, "World War III", "local:qwen4")
    assert "beats" not in row and row["score"]["verdict"].startswith("Took no action")
    one = client.get(f"{base}/3")
    assert one.status_code == 200 and one.json()["beats"][0]["answer"] == "hello"
    assert client.get(f"{base}/9").status_code == 404
    assert store.asked[0][2] == 5


@pytest.mark.parametrize("base", ["/api/drills", "/api/debug/drills"])
def test_the_running_drill_can_be_stopped(base: str) -> None:
    client, (runner, _) = _app()
    got = client.post(f"{base}/stop")
    assert got.status_code == 200 and got.json() == {"stopped": True} and runner.stopped == 1


@pytest.mark.parametrize(
    ("base", "pid"), [("/api/drills", "o1"), ("/api/debug/drills", "debug-console")]
)
def test_a_finished_run_can_be_judged_again(base: str, pid: str) -> None:
    client, (runner, _) = _app()
    got = client.post(f"{base}/3/judge")
    assert got.status_code == 202 and got.json() == {"number": 3}
    assert runner.rejudged[0][0].principal_id == pid
    assert client.post(f"{base}/9/judge").status_code == 404
    unfinished = client.post(f"{base}/5/judge")
    assert unfinished.status_code == 409 and "finished run" in unfinished.json()["detail"]
    runner.busy = True
    assert client.post(f"{base}/3/judge").status_code == 409


def test_every_route_needs_its_principal() -> None:
    client, _ = _app(owner=False, debug=False)
    for method, path in [
        ("get", "/api/drills/scenarios"),
        ("post", "/api/drills"),
        ("get", "/api/drills"),
        ("get", "/api/drills/3"),
        ("post", "/api/drills/stop"),
        ("post", "/api/drills/3/judge"),
        ("get", "/api/debug/drills/scenarios"),
        ("post", "/api/debug/drills"),
        ("get", "/api/debug/drills"),
        ("get", "/api/debug/drills/3"),
        ("post", "/api/debug/drills/stop"),
        ("post", "/api/debug/drills/3/judge"),
    ]:
        kw: dict[str, Any] = {"json": {"scenario": "ww3"}} if method == "post" else {}
        got = getattr(client, method)(path, **kw)
        assert got.status_code == 401, (method, path)


def test_an_unwired_box_says_so() -> None:
    client, _ = _app(wired=False)
    assert client.post("/api/drills", json={"scenario": "ww3"}).status_code == 503
    assert client.get("/api/drills").status_code == 503
    assert client.post("/api/drills/stop").status_code == 503
    assert client.post("/api/drills/3/judge").status_code == 503
