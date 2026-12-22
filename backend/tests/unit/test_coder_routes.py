"""`/api/coder/sessions` and `/api/coder/settings` (CODER_SESSIONS_PLAN §5 C2): owner-only;
create answers 202 once the fast refusals pass and runs the launch in the background; stop
and delete; and settings are applied to the supervisor BEFORE they are saved, so a refused
budget is never stored. Fakes for the repo, supervisor and stores; no network, no DB."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api.deps import owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.coder import netmode, routes
from jbrain.settings_store import CoderSettings, SqlSettingsStore
from tests.unit.test_coder_sessions import OWNER, URL, FakeRepo, Sup, _row, make_deps

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")


class Store:
    def __init__(self) -> None:
        self.saved: list[CoderSettings] = []
        self.code_hosts: list[tuple[str, ...]] = []

    async def set_coder_settings(self, ctx: Any, values: CoderSettings) -> None:
        self.saved.append(values)

    async def set_coder_code_hosts(self, ctx: Any, hosts: tuple[str, ...]) -> None:
        self.code_hosts.append(hosts)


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

    async def code_hosts() -> tuple[str, ...]:
        return store.code_hosts[-1] if store.code_hosts else netmode.DEFAULT_CODE_HOSTS

    deps.code_hosts = code_hosts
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


def test_create_with_no_repo_starts_an_empty_workspace() -> None:
    client, deps, _ = _app(Sup())
    with client:
        r = client.post("/api/coder/sessions", json={})
        assert r.status_code == 202 and r.json()["repo_url"] == ""
        sid = r.json()["sid"]
        for _ in range(200):
            if deps.repo.rows[sid].state == "running":
                break
            time.sleep(0.02)
        assert deps.repo.rows[sid].state == "running"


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


def test_start_answers_202_and_starts_on_the_disk_in_the_background() -> None:
    sid = "abcdefghijk"
    sup = Sup()
    stopped = replace(_row("stopped", sid=sid), relay_generation=1, stopped_reason="update")
    client, deps, _ = _app(sup, FakeRepo([stopped]))
    with client:
        r = client.post(f"/api/coder/sessions/{sid}/start")
        assert r.status_code == 202, r.text
        assert r.json()["state"] == "creating" and "gateway_ip" not in r.json()
        for _ in range(200):
            if deps.repo.rows[sid].state == "running":
                break
            time.sleep(0.02)
    assert deps.repo.rows[sid].state == "running"
    # No clone: nothing after the create (a clone re-pushes the modes once it returns).
    assert [x.url.path for x in sup.seen][-1] == "/coder/session"


@pytest.mark.parametrize("state", ["creating", "running", "deleting", "deleted"])
def test_start_refuses_a_session_that_is_not_stopped(state: str) -> None:
    sid = "abcdefghijk"
    client, deps, _ = _app(repo=FakeRepo([_row(state, sid=sid)]))
    r = client.post(f"/api/coder/sessions/{sid}/start")
    assert r.status_code == 409 and state in r.json()["detail"]
    assert deps.repo.rows[sid].state == state
    assert client.post("/api/coder/sessions/zzzzzzzzzzz/start").status_code == 404
    assert client.post("/api/coder/sessions/BAD/start").status_code == 404
    stranger, _, _ = _app(owner=False)
    assert stranger.post(f"/api/coder/sessions/{sid}/start").status_code == 403


class _Runner:
    def __init__(self, held: dict[str, dict[str, str]]) -> None:
        self.held = held

    def hold(self, sid: str) -> dict[str, str] | None:
        return self.held.get(sid)


def test_the_hold_is_on_the_session_and_its_list_row() -> None:
    sid = "abcdefghijk"
    client, _, _ = _app(repo=FakeRepo([_row("running", sid=sid)]))
    # No runner wired (C2 only): no hold.
    assert client.get(f"/api/coder/sessions/{sid}").json()["hold"] is None
    assert client.get("/api/coder/sessions").json()[0]["hold"] is None
    held = {"reason": "busy", "since": "2026-12-12T10:00:00+00:00"}
    client.app.state.coder_runner = _Runner({sid: held})  # type: ignore[attr-defined]
    assert client.get(f"/api/coder/sessions/{sid}").json()["hold"] == held
    assert client.get("/api/coder/sessions").json()[0]["hold"] == held
    client.app.state.coder_runner = _Runner({})  # type: ignore[attr-defined]
    assert client.get(f"/api/coder/sessions/{sid}").json()["hold"] is None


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


# --- network modes (C2b) -------------------------------------------------------------------


def test_create_takes_the_network_mode_and_the_session_s_hosts() -> None:
    client, deps, _ = _app()
    with client:
        body = {"repo_url": URL, "network_mode": "off", "extra_hosts": ["Docs.Example.org"]}
        r = client.post("/api/coder/sessions", json=body)
        assert r.status_code == 202
        assert r.json()["network_mode"] == "off"
        assert r.json()["extra_hosts"] == ["docs.example.org"]
    for bad in (
        {"repo_url": URL, "network_mode": "open"},
        {"repo_url": URL, "extra_hosts": ["1.2.3.4"]},
        {"repo_url": URL, "extra_hosts": [f"h{i}.io" for i in range(17)]},
        {"repo_url": URL, "extra_hosts": ["x" * 254]},
    ):
        assert client.post("/api/coder/sessions", json=bad).status_code == 422


def test_patch_changes_a_session_s_network_mode() -> None:
    sid = "abcdefghijk"
    sup = Sup()
    client, deps, _ = _app(sup, FakeRepo([_row("stopped", sid=sid)]))
    r = client.patch(f"/api/coder/sessions/{sid}", json={"network_mode": "web"})
    assert r.status_code == 200
    assert (r.json()["network_mode"], r.json()["tunnels_cut"]) == ("web", None)
    r = client.patch(
        f"/api/coder/sessions/{sid}", json={"network_mode": "code", "extra_hosts": [".x.io"]}
    )
    assert r.json()["extra_hosts"] == [".x.io"]
    assert deps.repo.rows[sid].extra_hosts == (".x.io",)
    for bad in (
        {"network_mode": "open"},
        {"network_mode": "code", "extra_hosts": ["*.x.io"]},
        {"network_mode": "code", "extra": 1},
        {},
    ):
        assert client.patch(f"/api/coder/sessions/{sid}", json=bad).status_code == 422
    assert client.patch("/api/coder/sessions/BAD", json={"network_mode": "off"}).status_code == 404
    missing = client.patch("/api/coder/sessions/zzzzzzzzzzz", json={"network_mode": "off"})
    assert missing.status_code == 404


def test_settings_carry_the_code_host_list() -> None:
    sup = Sup()
    client, _, store = _app(sup)
    got = client.get("/api/coder/settings").json()
    assert got["coder_code_hosts"] == list(netmode.DEFAULT_CODE_HOSTS)
    assert got["code_hosts_default"] == list(netmode.DEFAULT_CODE_HOSTS)
    r = client.put("/api/coder/settings", json={"code_hosts": ["GitHub.com", ".pypi.org"]})
    assert r.status_code == 200 and r.json()["coder_code_hosts"] == [".pypi.org", "github.com"]
    assert store.code_hosts == [(".pypi.org", "github.com")]
    assert sup.calls("POST", "/coder/egress_modes")
    # The same list again: nothing to push.
    sup.seen.clear()
    client.put("/api/coder/settings", json={"code_hosts": ["github.com", ".pypi.org"]})
    assert not sup.calls("POST", "/coder/egress_modes")
    assert client.put("/api/coder/settings", json={"code_hosts": ["1.1.1.1"]}).status_code == 422
    too_many = {"code_hosts": [f"h{i}.io" for i in range(65)]}
    assert client.put("/api/coder/settings", json=too_many).status_code == 422


def test_a_code_list_the_supervisor_refuses_is_put_back() -> None:
    sup = Sup()
    sup.modes = httpx.Response(503, json={"detail": "coder-egress refused the modes"})
    client, _, store = _app(sup)
    r = client.put("/api/coder/settings", json={"code_hosts": ["github.com"]})
    assert r.status_code == 503 and "not applied" in r.json()["detail"]
    assert store.code_hosts[-1] == netmode.DEFAULT_CODE_HOSTS
    # Pushed with the change, then once more from the restored list.
    assert len(sup.calls("POST", "/coder/egress_modes")) == 2


async def test_a_stored_code_list_that_no_longer_validates_reads_empty(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stored: list[object] = [None]

    async def get(self: Any, ctx: Any, key: str, default: object) -> object:
        return stored[0]

    monkeypatch.setattr(SqlSettingsStore, "get", get)
    store = SqlSettingsStore(None)  # type: ignore[arg-type]
    assert await store.coder_code_hosts(None) == netmode.DEFAULT_CODE_HOSTS  # type: ignore[arg-type]
    for junk in (["*.evil.com"], "github.com", 5):
        stored[0] = junk
        assert await store.coder_code_hosts(None) == ()  # type: ignore[arg-type]
    assert "reading it as empty" in caplog.text
    stored[0] = ["GitHub.com"]
    assert await store.coder_code_hosts(None) == ("github.com",)  # type: ignore[arg-type]


def test_create_and_start_take_the_desktop_switch() -> None:
    sid = "abcdefghijk"
    sup = Sup()
    stopped = replace(_row("stopped", sid=sid), relay_generation=1)
    client, deps, _ = _app(sup, FakeRepo([stopped]))
    with client:
        r = client.post("/api/coder/sessions", json={"repo_url": URL, "desktop": True})
        assert r.status_code == 202 and r.json()["desktop"] is True
        r = client.post(f"/api/coder/sessions/{sid}/start", json={"desktop": True})
        assert r.status_code == 202 and r.json()["desktop"] is True
        assert (
            client.post(f"/api/coder/sessions/{sid}/start", json={"desktop": "maybe"}).status_code
            == 422
        )
    assert deps.repo.rows[sid].desktop is True
