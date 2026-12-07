"""`/api/coder/sessions` and `/api/coder/settings` (CODER_SESSIONS_PLAN §5 C2): owner-only;
create answers 202 once the fast refusals pass and runs the launch in the background; stop
and delete; and settings are applied to the supervisor BEFORE they are saved, so a refused
budget is never stored. Fakes for the repo, supervisor and stores; no network, no DB."""

from __future__ import annotations

import time
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api.deps import owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.coder import routes
from jbrain.settings_store import CoderSettings
from tests.unit.test_coder_sessions import OWNER, URL, FakeRepo, Sup, _row, make_deps


class Store:
    def __init__(self) -> None:
        self.saved: list[CoderSettings] = []

    async def set_coder_settings(self, ctx: Any, values: CoderSettings) -> None:
        self.saved.append(values)


def _app(
    sup: Sup | None = None, repo: FakeRepo | None = None, *, owner: bool = True, wired: bool = True
) -> tuple[TestClient, Any, Store]:
    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    store = Store()
    deps = make_deps(sup or Sup(), repo=repo or FakeRepo())
    current = CoderSettings()

    async def limits() -> CoderSettings:
        return store.saved[-1] if store.saved else current

    deps.limits = limits
    if wired:
        app.state.coder_deps = deps
    app.state.settings_store = store

    async def principal() -> PrincipalInfo:
        if not owner:
            raise HTTPException(status_code=403, detail="owner access required")
        return PrincipalInfo(id=OWNER, kind="owner", label="owner")

    app.dependency_overrides[owner_only] = principal
    return TestClient(app), deps, store


def test_create_answers_202_and_launches_in_the_background() -> None:
    sup = Sup()
    client, deps, _ = _app(sup)
    with client:
        r = client.post("/api/coder/sessions", json={"repo_url": URL})
        assert r.status_code == 202
        sid = r.json()["sid"]
        assert r.json()["state"] == "creating" and "gateway_ip" not in r.json()
        for _ in range(200):
            if deps.repo.rows[sid].state == "running":
                break
            time.sleep(0.02)
        assert deps.repo.rows[sid].state == "running"
        assert client.get("/api/coder/sessions").json()[0]["sid"] == sid


def test_a_failed_launch_is_recorded_on_the_row() -> None:
    sup = Sup()
    sup.create = httpx.Response(503, json={"detail": "images missing", "code": "images"})
    client, deps, _ = _app(sup)
    with client:
        sid = client.post("/api/coder/sessions", json={"repo_url": URL}).json()["sid"]
        for _ in range(200):
            if deps.repo.rows[sid].state == "stopped":
                break
            time.sleep(0.02)
    assert "images missing" in (deps.repo.rows[sid].stopped_reason or "")


def test_create_refusals_and_body_shape() -> None:
    client, _, _ = _app()
    assert (
        client.post("/api/coder/sessions", json={"repo_url": "http://x.org/a"}).status_code == 422
    )
    extra = {"repo_url": URL, "token": "x"}
    assert client.post("/api/coder/sessions", json=extra).status_code == 422
    off, _, _ = _app(wired=False)
    assert off.post("/api/coder/sessions", json={"repo_url": URL}).status_code == 503
    stranger, _, _ = _app(owner=False)
    assert stranger.get("/api/coder/sessions").status_code == 403


def test_get_stop_and_delete() -> None:
    sid = "abcdefghijk"
    sup = Sup()
    client, deps, _ = _app(sup, FakeRepo([_row("running", sid=sid)]))
    got = client.get(f"/api/coder/sessions/{sid}").json()
    assert got["state"] == "running" and got["live"]["state"] == "running"
    sup.status = httpx.Response(502, json={"detail": "x"})
    assert client.get(f"/api/coder/sessions/{sid}").json()["live"] is None
    assert client.get("/api/coder/sessions/BAD").status_code == 404
    assert client.get("/api/coder/sessions/zzzzzzzzzzz").status_code == 404
    r = client.post(f"/api/coder/sessions/{sid}/stop")
    assert r.status_code == 200 and r.json()["state"] == "stopped"
    assert client.post("/api/coder/sessions/zzzzzzzzzzz/stop").status_code == 404
    r = client.delete(f"/api/coder/sessions/{sid}")
    assert r.status_code == 202 and r.json()["state"] == "deleting"
    assert client.delete("/api/coder/sessions/zzzzzzzzzzz").status_code == 404
    deps.repo.rows[sid] = _row("deleted", sid=sid)
    assert client.get(f"/api/coder/sessions/{sid}").json()["live"] is None


def test_settings_apply_the_budget_and_limits_before_saving() -> None:
    sup = Sup()
    client, _, store = _app(sup)
    got = client.get("/api/coder/settings").json()
    assert got["coder_max_live"] == 2 and got["bounds"]["memory_gb"]["min"] == 7
    r = client.put("/api/coder/settings", json={"memory_gb": 24, "idle_stop_h": 6})
    assert r.status_code == 200 and r.json()["coder_memory_gb"] == 24
    # Limits first: a refused limit must not leave a new budget applied but unsaved.
    assert [x.url.path for x in sup.seen] == ["/coder/limits", "/coder/budget"]
    assert store.saved == [CoderSettings(memory_gb=24, idle_stop_h=6)]
    # An unchanged budget is not re-applied; limits always are.
    sup.seen.clear()
    client.put("/api/coder/settings", json={"max_live": 3})
    assert [x.url.path for x in sup.seen] == ["/coder/limits"]


def test_a_refused_budget_is_never_saved() -> None:
    sup = Sup()
    sup.budget = httpx.Response(409, json={"detail": "below what live sessions hold"})
    client, _, store = _app(sup)
    r = client.put("/api/coder/settings", json={"memory_gb": 7})
    assert r.status_code == 409 and store.saved == []


def test_settings_bounds() -> None:
    client, _, _ = _app()
    for body in ({"max_live": 9}, {"disk_gb": 4}, {"memory_gb": 6}, {"bogus": 1}):
        assert client.put("/api/coder/settings", json=body).status_code == 422


def test_a_per_session_disk_over_the_total_is_a_422_before_the_supervisor() -> None:
    sup = Sup()
    client, _, store = _app(sup)
    both = {"disk_gb": 60, "disk_total_gb": 50}
    assert client.put("/api/coder/settings", json=both).status_code == 422
    # One side alone is checked against the stored other side.
    store.saved.append(CoderSettings(disk_total_gb=30))
    assert client.put("/api/coder/settings", json={"disk_gb": 40}).status_code == 422
    store.saved.append(CoderSettings(disk_gb=40, disk_total_gb=100))
    assert client.put("/api/coder/settings", json={"disk_total_gb": 30}).status_code == 422
    store.saved.clear()
    assert sup.seen == [] and store.saved == []


def test_a_supervisor_422_on_limits_is_a_422_and_nothing_is_applied() -> None:
    sup = Sup()
    sup.limits = httpx.Response(422, json={"detail": "disk_gb over disk_total_gb"})
    client, _, store = _app(sup)
    r = client.put("/api/coder/settings", json={"memory_gb": 24})
    assert r.status_code == 422 and "disk_gb" in r.json()["detail"]
    assert [x.url.path for x in sup.seen] == ["/coder/limits"] and store.saved == []
