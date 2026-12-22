"""The C1 smoke as a debug job (CODER_SESSIONS_PLAN C1) and the supervisor client behind it.

Pinned: the route refuses up front on the Standard engine, a wrong model, a live smoke or an
unknown public address; the job reserves the sandbox's memory BEFORE the supervisor starts
anything, marks it RESIDENT once started, and on every way out deletes the sandbox, releases
the reservation and revokes the token; the report carries the api's own counters.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain.coder import smoke as coder_smoke
from jbrain.coder import supervisor as coder_sup
from jbrain.coder.registry import CoderRegistry, SmokeHooks
from jbrain.llm import engine as engines
from jbrain.llm.admission import Phase
from jbrain.llm.residency import ResidencyError
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

MODEL = "qwen3.8-flash-next"
SID = "abcdefghijk"
FINAL = {
    "state": "done",
    "report": [{"kind": "check", "name": "gw resolves", "ok": True}],
    "report_truncated": False,
    "exit_code": 0,
    "host": {"runtime": "runsc", "cgroup": "x", "slice": None, "pids_limit": 1024},
    "egress_log": [],
    "error": None,
}


def _answer(reply: httpx.Response | Exception) -> httpx.Response:
    if isinstance(reply, Exception):
        raise reply
    return reply


class Sup:
    def __init__(self) -> None:
        self.start: httpx.Response | Exception = httpx.Response(202, json={"sid": SID})
        self.statuses: list[httpx.Response | Exception] = [
            httpx.Response(200, json={"state": "running"}),
            httpx.Response(200, json=FINAL),
        ]
        self.list = httpx.Response(200, json={"containers": [], "networks": []})
        self.delete: httpx.Response | Exception = httpx.Response(204)
        self.acl = httpx.Response(204)
        self.seen: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.headers["Authorization"] == "Bearer sek"
        path, method = request.url.path, request.method
        if path == "/coder/smoke":
            return _answer(self.start)
        if path == "/coder/list":
            return self.list
        if path == "/coder/egress_acl":
            return self.acl
        if method == "DELETE":
            return _answer(self.delete)
        nxt = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url="http://supervisor", transport=httpx.MockTransport(self.handler)
        )


class Residency:
    def __init__(self, refuse: str | None = None) -> None:
        self.refuse = refuse
        self.reserved: list[tuple[str, float]] = []

    async def admit_reservation(self, name: str, *, host_gb: float, device_gb: float) -> str:
        if self.refuse:
            raise ResidencyError(self.refuse)
        self.reserved.append((name, host_gb))
        return "inst-1"


class Ledger:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    async def advance(self, instance_id: str, phase: Phase) -> None:
        self.events.append(("advance", phase))

    async def discharge(self, instance_id: str | None) -> None:
        self.events.append(("discharge", instance_id))


class Address:
    known = True


def _deps(sup: Sup, *, engine: str = engines.FLASH_NEXT, **kw: Any) -> coder_smoke.SmokeDeps:
    async def active() -> Any:
        return engine

    return coder_smoke.SmokeDeps(
        registry=kw.get("registry", CoderRegistry()),
        residency=kw.get("residency", Residency()),  # type: ignore[arg-type]
        ledger=kw.get("ledger", Ledger()),  # type: ignore[arg-type]
        supervisor=sup.client(),
        token="sek",
        public_address=kw.get("address", Address()),  # type: ignore[arg-type]
        engine=active,
    )


# --- the job's core ------------------------------------------------------------------------


async def test_resolve_model() -> None:
    deps = _deps(Sup())
    assert await coder_smoke.resolve_model(deps, None) == MODEL
    assert await coder_smoke.resolve_model(deps, MODEL) == MODEL
    with pytest.raises(coder_smoke.SmokeRefused):
        await coder_smoke.resolve_model(deps, "qwen4-35b-a3b")
    with pytest.raises(coder_smoke.SmokeRefused) as info:
        await coder_smoke.resolve_model(_deps(Sup(), engine=engines.STANDARD), None)
    assert info.value.status == 409


def test_precheck() -> None:
    coder_smoke.precheck(_deps(Sup()))

    class Unknown:
        known = False

    for deps in (_deps(Sup(), address=Unknown()), _deps(Sup(), address=None)):
        with pytest.raises(coder_smoke.SmokeRefused) as info:
            coder_smoke.precheck(deps)
        assert info.value.status == 503
    reg = CoderRegistry()
    reg.live_smokes.add("zzzzzzzzzzz")
    with pytest.raises(coder_smoke.SmokeRefused) as info:
        coder_smoke.precheck(_deps(Sup(), registry=reg))
    assert info.value.status == 409
    with pytest.raises(coder_smoke.SmokeRefused):
        coder_smoke.precheck(_deps(Sup(), residency=None))


async def test_a_smoke_reserves_first_and_cleans_up_everything() -> None:
    sup, ledger, res, reg = Sup(), Ledger(), Residency(), CoderRegistry()
    deps = _deps(sup, ledger=ledger, residency=res, registry=reg)
    out = await coder_smoke.run_smoke(
        deps, sid=SID, model=MODEL, variant="hostile", hooks=SmokeHooks(), poll_s=0
    )
    assert res.reserved == [(f"coder:{SID}", 6.25)]
    start = next(r for r in sup.seen if r.url.path == "/coder/smoke")
    sent = start.read()
    import json

    body = json.loads(sent)
    assert body["sid"] == SID and body["model"] == MODEL and body["variant"] == "hostile"
    assert len(body["model_token"]) == 43
    # The token was live while the smoke ran, and is revoked now.
    assert reg.lookup(body["model_token"]) is None
    assert ledger.events == [("advance", Phase.RESIDENT), ("discharge", "inst-1")]
    assert any(r.method == "DELETE" for r in sup.seen)
    assert reg.live_smokes == set()
    assert out["supervisor"] == FINAL and out["api"]["completions"] == 0


async def test_a_refused_reservation_starts_nothing() -> None:
    sup, ledger = Sup(), Ledger()
    deps = _deps(sup, ledger=ledger, residency=Residency("not enough memory beside x"))
    with pytest.raises(coder_smoke.SmokeRefused) as info:
        await coder_smoke.run_smoke(
            deps, sid=SID, model=MODEL, variant="normal", hooks=SmokeHooks()
        )
    assert "beside" in info.value.detail
    assert sup.seen == [] and ledger.events == []


async def test_a_failed_start_releases_the_reservation_and_deletes() -> None:
    sup, ledger, reg = Sup(), Ledger(), CoderRegistry()
    sup.start = httpx.Response(503, json={"detail": "jbc INPUT rule missing"})
    deps = _deps(sup, ledger=ledger, registry=reg)
    with pytest.raises(coder_smoke.SmokeRefused) as info:
        await coder_smoke.run_smoke(
            deps, sid=SID, model=MODEL, variant="normal", hooks=SmokeHooks()
        )
    assert info.value.status == 503 and "INPUT" in info.value.detail
    assert ledger.events == [("discharge", "inst-1")]
    assert any(r.method == "DELETE" for r in sup.seen)
    assert reg._by_digest == {} and reg.live_smokes == set()


async def test_a_smoke_that_never_ends_is_cut_and_cleaned(monkeypatch: pytest.MonkeyPatch) -> None:
    sup, ledger = Sup(), Ledger()
    sup.statuses = [httpx.Response(200, json={"state": "running"})]
    monkeypatch.setattr(coder_sup, "SMOKE_DEADLINE_S", 0)
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_smoke.run_smoke(
            _deps(sup, ledger=ledger),
            sid=SID,
            model=MODEL,
            variant="normal",
            hooks=SmokeHooks(),
            poll_s=0,
        )
    assert info.value.status == 504
    assert ledger.events[-1] == ("discharge", "inst-1")


# --- the supervisor client ---------------------------------------------------------------


async def test_supervisor_client_paths_and_errors() -> None:
    sup = Sup()
    client = sup.client()
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_sup.smoke_status(client, "sek", "../etc")
    assert info.value.status == 400
    sup.statuses = [httpx.Response(404)]
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_sup.smoke_status(client, "sek", SID)
    assert info.value.status == 404
    sup.delete = httpx.Response(500, text="x")
    with pytest.raises(coder_sup.CoderSupervisorError):
        await coder_sup.delete_smoke(client, "sek", SID)
    sup.delete = httpx.Response(404)
    await coder_sup.delete_smoke(client, "sek", SID)
    assert await coder_sup.list_coder(client, "sek") == {"containers": [], "networks": []}
    sup.list = httpx.Response(200, json={"containers": 5, "networks": []})
    with pytest.raises(coder_sup.CoderSupervisorError):
        await coder_sup.list_coder(client, "sek")
    await coder_sup.egress_acl(client, "sek", public_ips=["8.8.8.8"], open_=True)
    acl = [r for r in sup.seen if r.url.path == "/coder/egress_acl"][-1]
    assert acl.read() == b'{"public_ips":["8.8.8.8"],"open":true}'
    sup.acl = httpx.Response(500)
    with pytest.raises(coder_sup.CoderSupervisorError):
        await coder_sup.egress_acl(client, "sek", public_ips=[], open_=False)


async def test_smoke_start_and_delete_wait_out_the_supervisors_slow_steps() -> None:
    sup = Sup()
    client = sup.client()
    await coder_sup.start_smoke(
        client, "sek", sid=SID, model_token="t" * 43, model=MODEL, variant="normal"
    )
    await coder_sup.delete_smoke(client, "sek", SID)
    await coder_sup.list_coder(client, "sek")
    timeouts = {(r.method, r.url.path): r.extensions["timeout"]["read"] for r in sup.seen}
    assert timeouts[("POST", "/coder/smoke")] == coder_sup.SMOKE_CALL_TIMEOUT_S
    assert timeouts[("DELETE", f"/coder/smoke/{SID}")] == coder_sup.SMOKE_CALL_TIMEOUT_S
    # Above the supervisor's own helper and disk step budgets (60 s twice, 300 s).
    assert coder_sup.SMOKE_CALL_TIMEOUT_S > 60 * 2 + 300
    # Everything else keeps the shared client's own timeout.
    assert timeouts[("GET", "/coder/list")] != coder_sup.SMOKE_CALL_TIMEOUT_S


async def test_a_supervisor_that_drops_the_call_is_a_coder_error() -> None:
    sup = Sup()
    sup.start = httpx.ReadTimeout("slow disk")
    sup.delete = httpx.ConnectError("gone")
    client = sup.client()
    for call in (
        coder_sup.start_smoke(
            client, "sek", sid=SID, model_token="t" * 43, model=MODEL, variant="normal"
        ),
        coder_sup.delete_smoke(client, "sek", SID),
    ):
        with pytest.raises(coder_sup.CoderSupervisorError) as info:
            await call
        assert info.value.status == 504


async def test_a_sandbox_that_may_still_run_keeps_its_charge() -> None:
    sup, ledger, reg = Sup(), Ledger(), CoderRegistry()
    sup.delete = httpx.ConnectError("gone")
    out = await coder_smoke.run_smoke(
        _deps(sup, ledger=ledger, registry=reg),
        sid=SID,
        model=MODEL,
        variant="normal",
        hooks=SmokeHooks(),
        poll_s=0,
    )
    assert out["supervisor"] == FINAL
    # The bookkeeping sweep releases it once the supervisor stops listing the sid.
    assert ledger.events == [("advance", Phase.RESIDENT)]
    assert reg.live_smokes == set() and SID not in reg._sid_locks


async def test_wait_for_smoke_rides_out_a_dropped_connection() -> None:
    sup = Sup()
    sup.statuses = [httpx.ConnectError("x"), httpx.Response(200, json=FINAL)]
    out = await coder_sup.wait_for_smoke(sup.client(), "sek", SID, poll_s=0)
    assert out["state"] == "done"


# --- the debug routes ----------------------------------------------------------------------


@pytest.fixture
def wired(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, str, Sup, Ledger]:
    client, key = debug_client
    sup, ledger = Sup(), Ledger()
    state = _state(client)
    state.supervisor_client = sup.client()
    state.reservation_ledger = ledger
    state.residency = Residency()
    state.coder_public_address = Address()

    class Active:
        async def get(self) -> str:
            return engines.FLASH_NEXT

    state.active_engine = Active()
    monkeypatch.setattr(coder_sup, "POLL_INTERVAL_S", 0.0)
    return client, key, sup, ledger


def _poll(client: TestClient, key: str, job_id: str) -> dict[str, Any]:
    status: dict[str, Any] = {"status": "pending"}
    for _ in range(200):
        status = client.get(f"/api/debug/jobs/{job_id}", headers=_auth(key)).json()
        if status["status"] != "pending":
            break
        time.sleep(0.02)
    return status


def test_smoke_route_needs_a_token_and_is_advertised(
    wired: tuple[TestClient, str, Sup, Ledger],
) -> None:
    client, key, sup, _ = wired
    assert client.post("/api/debug/coder/smoke", json={}).status_code == 401
    assert client.get("/api/debug/coder/sandboxes").status_code == 401
    assert "coder.smoke" in client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]
    assert sup.seen == []


def test_smoke_route_runs_the_job(wired: tuple[TestClient, str, Sup, Ledger]) -> None:
    client, key, sup, ledger = wired
    resp = client.post(
        "/api/debug/coder/smoke",
        headers=_auth(key),
        json={"variant": "normal", "hold_completion": 3, "fail_completion": 4},
    )
    assert resp.status_code == 202, resp.text
    status = _poll(client, key, resp.json()["job_id"])
    assert status["status"] == "done", status
    assert status["result"]["sid"] == resp.json()["sid"]
    assert status["result"]["supervisor"]["state"] == "done"
    assert ledger.events[-1] == ("discharge", "inst-1")


def test_smoke_route_refusals(wired: tuple[TestClient, str, Sup, Ledger]) -> None:
    client, key, _, _ = wired
    r = client.post("/api/debug/coder/smoke", headers=_auth(key), json={"model": "other"})
    assert r.status_code == 409
    r = client.post("/api/debug/coder/smoke", headers=_auth(key), json={"variant": "evil"})
    assert r.status_code == 422
    r = client.post("/api/debug/coder/smoke", headers=_auth(key), json={"hold_completion": 0})
    assert r.status_code == 422
    _state(client).coder_public_address = None
    assert client.post("/api/debug/coder/smoke", headers=_auth(key), json={}).status_code == 503


def test_smoke_job_errors_are_reported(wired: tuple[TestClient, str, Sup, Ledger]) -> None:
    client, key, sup, _ = wired
    sup.start = httpx.Response(409, json={"detail": "a smoke runs"})
    resp = client.post("/api/debug/coder/smoke", headers=_auth(key), json={})
    status = _poll(client, key, resp.json()["job_id"])
    assert status["status"] == "error" and "a smoke runs" in status["error"]
    sup.start = httpx.Response(202, json={})
    sup.statuses = [httpx.Response(404)]
    resp = client.post("/api/debug/coder/smoke", headers=_auth(key), json={})
    status = _poll(client, key, resp.json()["job_id"])
    assert status["status"] == "error" and "restarted" in status["error"]


def test_smoke_route_without_an_engine_reader_is_standard(
    wired: tuple[TestClient, str, Sup, Ledger],
) -> None:
    client, key, _, _ = wired
    _state(client).active_engine = None
    assert client.post("/api/debug/coder/smoke", headers=_auth(key), json={}).status_code == 409


def test_sandboxes_lists(wired: tuple[TestClient, str, Sup, Ledger]) -> None:
    client, key, sup, _ = wired
    sup.list = httpx.Response(
        200, json={"containers": [{"sid": SID, "role": "gw"}], "networks": []}
    )
    out = client.get("/api/debug/coder/sandboxes", headers=_auth(key)).json()
    assert out["containers"] == [{"sid": SID, "role": "gw"}] and out["live_smokes"] == []
    sup.list = httpx.Response(500, text="down")
    assert client.get("/api/debug/coder/sandboxes", headers=_auth(key)).status_code == 502


def test_the_coder_routes_are_mounted_on_the_app(
    debug_client: tuple[TestClient, str],  # noqa: F811
) -> None:
    client, _ = debug_client
    # From outside coder_core: refused before the token is looked at.
    assert client.get("/api/coder/llm/v1/models").status_code == 403
    gateway = TestClient(client.app, client=("10.230.0.40", 1))
    assert gateway.get("/api/coder/llm/v1/models").status_code == 401
    assert gateway.post("/api/coder/llm/v1/chat/completions", json={}).status_code == 401
    assert gateway.get("/api/coder/mcp").status_code == 401


def test_a_smoke_is_claimed_before_its_job_starts(
    wired: tuple[TestClient, str, Sup, Ledger], monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from jbrain.api import debug

    client, key, sup, _ = wired
    held: list[Any] = []

    def submit(request: Any, run: Any) -> Any:
        held.append(run)
        return SimpleNamespace(job_id="j1")

    monkeypatch.setattr(debug, "_submit_job", submit)
    first = client.post("/api/debug/coder/smoke", headers=_auth(key), json={})
    assert first.status_code == 202
    # The job has not run yet, and a second POST is already refused.
    assert client.post("/api/debug/coder/smoke", headers=_auth(key), json={}).status_code == 409
    assert sup.seen == []

    def refuse(request: Any, run: Any) -> Any:
        raise RuntimeError("job table full")

    _state(client).coder_registry.live_smokes.clear()
    monkeypatch.setattr(debug, "_submit_job", refuse)
    with pytest.raises(RuntimeError):
        client.post("/api/debug/coder/smoke", headers=_auth(key), json={})
    assert _state(client).coder_registry.live_smokes == set()
