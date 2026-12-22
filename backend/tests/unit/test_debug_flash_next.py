"""The engine debug tooling (docs/archive/FLASH_NEXT_ENGINE_PLAN.md §5): the debug engine
switch's route (a thin wrapper over the owner switch's ONE orchestration, tested in
test_engine_switch), the engine-aware log reads, the Gufo probe one-shot, Gufo's cache logs,
and the retired llama.cpp jobs' absence. The supervisor and the gateway are faked; nothing here
touches docker or a model."""

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain import model_calls
from jbrain.api import engine as engine_api
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.llm import local_catalog
from jbrain.llm.engine_switch import EngineSwitcher, Timings
from jbrain.llm.local_gateway import LocalGatewayError
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeLocalGateway, FakeSettingsStore

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_UP = {"running", "restarting", "paused", "removing"}
_ENGINE_SERVICES = ("gufo",)
_FAST = Timings(
    drain_s=0.0, settle_s=0.0, memory_settle_s=0.0, poll_s=0.0, gate_wait_s=0.0, engine_cache_s=0.0
)
_TERMINAL = {"done", "rolled_back", "failed"}


class _Resp:
    def __init__(self, status_code: int, json_body: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._json = json_body
        self.text = text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "http://supervisor")
            raise httpx.HTTPStatusError(
                "boom", request=request, response=httpx.Response(self.status_code)
            )

    def json(self) -> Any:
        return self._json


class _Supervisor:
    """A stateful supervisor: container states that /stop and /start really change, and a
    shared event log so a test can assert ORDER across the gateway and the supervisor. It
    also records any start that happened while another engine was still up — the §4d
    violation the switch exists to make impossible."""

    def __init__(self, events: list[str], states: dict[str, str]) -> None:
        self.events = events
        self.states = states
        self.violations: list[str] = []
        # Services whose /start 404s even though /status lists them (a race the route
        # must still roll back from).
        self.start_404: set[str] = set()
        # Services whose /stop is accepted but never takes effect.
        self.stuck: set[str] = set()
        self.gufo_posts: list[dict] = []
        self.gufo_answer = 202
        self.gufo_tail = ""
        # Another one-shot kind in flight (update, refresh, ...), or None.
        self.oneshot: str | None = None
        # An older supervisor with no /oneshot route.
        self.no_oneshot_route = False

    async def get(self, url: str, params: dict | None = None, headers: dict | None = None) -> _Resp:
        assert headers == {"Authorization": "Bearer sek"}
        if url == "/status":
            containers = [{"service": s, "state": st} for s, st in self.states.items()]
            return _Resp(200, {"containers": containers})
        if url == "/oneshot":
            if self.no_oneshot_route:
                return _Resp(404)
            return _Resp(200, {"running": self.oneshot})
        if url == "/gufo-probe/status":
            if self.gufo_answer == 404:
                return _Resp(404)
            return _Resp(200, {"state": "exited", "exit_code": 0, "log_tail": self.gufo_tail})
        if url.startswith("/logs/"):
            service = url.removeprefix("/logs/")
            self.events.append(f"logs {service}")
            return _Resp(200, text=f"{service} log")
        return _Resp(404)

    async def post(self, url: str, json: dict | None = None, headers: dict | None = None) -> _Resp:
        assert headers == {"Authorization": "Bearer sek"}
        body = json or {}
        if url in ("/start", "/stop"):
            service = body["service"]
            self.events.append(f"{url[1:]} {service}")
            if service not in self.states:
                return _Resp(404)
            if url == "/start":
                if service in self.start_404:
                    return _Resp(404)
                others = [s for s in _ENGINE_SERVICES if s != service]
                if service in _ENGINE_SERVICES and any(self.states.get(o) in _UP for o in others):
                    self.violations.append(service)
                self.states[service] = "running"
            elif service not in self.stuck:
                self.states[service] = "exited"
            return _Resp(202, {"service": service})
        if url == "/gufo-probe":
            self.gufo_posts.append(body)
            self.events.append("gufo-probe")
            if self.gufo_answer == 202:
                return _Resp(202, {"oneshot": "jbrain-gufo-probe-1"})
            return _Resp(self.gufo_answer)
        return _Resp(404)

    async def aclose(self) -> None:
        pass


class _Gateway(FakeLocalGateway):
    def __init__(self, events: list[str], running: set[str]) -> None:
        super().__init__(running)
        self.events = events
        self.n_slots = 4
        self.fail_slots = False

    async def unload(self, served_model: str) -> None:
        self.events.append(f"unload {served_model}")
        await super().unload(served_model)

    async def slots(self, served_model: str) -> list[dict[str, object]]:
        if self.fail_slots:
            raise LocalGatewayError("simulated")
        return [{"id": i} for i in range(self.n_slots)]


@pytest.fixture(autouse=True)
def _quiet_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """No nightly window and no workflow run unless a test says otherwise."""

    async def _quiet(maker: object, **_kw: object) -> None:
        return None

    monkeypatch.setattr(engine_api, "quiet_window_guard", _quiet)


@pytest.fixture
def box(tmp_path: Path) -> Iterator[tuple[TestClient, str, Any]]:
    settings = Settings(
        secure_cookies=False,
        database_url=_DB,
        debug_access_enabled=True,
        supervisor_token="sek",
        local_models_dir=str(tmp_path),
        local_models=[local_catalog.GUFO_FLASH_NEXT_ID],
    )
    app = create_app(settings)
    repo = FakeAuthRepo()
    events: list[str] = []
    with TestClient(app) as client:
        app.state.auth_repo = repo
        app.state.settings_store = FakeSettingsStore()
        app.state.local_gateway = _Gateway(events, {local_catalog.GUFO_FLASH_NEXT_ID})
        app.state.supervisor_client = _Supervisor(events, {"api": "running", "gufo": "running"})
        app.state.gpu_probe = None
        app.state.engine_switcher = EngineSwitcher(_FAST)
        key, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=24))
        yield client, key, app.state


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _switch(
    client: TestClient, key: str, engine: str, **extra: Any
) -> tuple[httpx.Response, dict[str, Any] | None]:
    """POST the debug switch; when it was accepted, poll until it ends and return the final
    switch status (None for a refusal, which touched nothing)."""
    resp = client.post(
        "/api/debug/llm/engine", json={"engine": engine, **extra}, headers=_auth(key)
    )
    if resp.status_code != 202:
        return resp, None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        body = client.get("/api/debug/llm/engine", headers=_auth(key)).json()
        status = body.get("switch")
        # The stage turns terminal a moment before the switch lets go of its lock, so a
        # caller that reads `switching` next must wait for both.
        ended = status and status["id"] == resp.json()["id"] and status["stage"] in _TERMINAL
        if ended and not body.get("switching"):
            return resp, status
        time.sleep(0.005)
    raise AssertionError("the switch never ended")


# --- auth on every new route ------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/debug/llm/engine", None),
        ("POST", "/api/debug/llm/engine", {"engine": "gufo"}),
    ],
)
def test_every_new_route_requires_the_debug_token(
    box: tuple[TestClient, str, Any], method: str, path: str, body: Any
) -> None:
    client, _, state = box
    for headers in ({}, _auth("garbage")):
        resp = client.request(method, path, json=body, headers=headers)
        assert resp.status_code == 401
    # Nothing reached the supervisor or the gateway on the way to the refusal.
    assert state.supervisor_client.events == []


# --- engine read + switch ---------------------------------------------------------------


def test_switch_to_the_engine_already_up_is_a_noop(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box
    resp = client.post("/api/debug/llm/engine", json={"engine": "gufo"}, headers=_auth(key))
    assert resp.status_code == 202 and resp.json()["stage"] == "done"
    assert state.supervisor_client.events == []
    assert state.local_gateway.unloaded == []
    # Never closed admission: nothing was drained.
    assert "llm_local_admission" not in state.settings_store.values


def test_switch_rejects_an_unknown_engine(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box
    for body in ({"engine": "turbo"}, {"engine": "standard"}, {"engine": "gufo", "service": "api"}):
        resp = client.post("/api/debug/llm/engine", json=body, headers=_auth(key))
        assert resp.status_code == 422
    assert state.supervisor_client.events == []


def test_engine_read_502s_on_an_unreachable_supervisor(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box

    class _Down(_Supervisor):
        async def get(self, url: str, params: dict | None = None, headers: dict | None = None):
            raise httpx.ConnectError("no route")

    state.supervisor_client = _Down([], {})
    assert client.get("/api/debug/llm/engine", headers=_auth(key)).status_code == 502


# --- engine-aware logs ------------------------------------------------------------------


def test_jcode_logs_follow_the_active_engine(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box

    resp = client.get("/api/debug/jcode/logs", headers=_auth(key))

    assert resp.status_code == 200
    assert "===== gufo =====" in resp.text
    assert state.supervisor_client.events == ["logs jcode", "logs gufo"]


def test_gateway_and_upstream_logs_name_the_engine(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box
    state.local_gateway.logs_text = "a\nb"

    resp = client.get("/api/debug/llm/gateway-logs", headers=_auth(key))
    assert resp.status_code == 200 and resp.headers["X-JBrain-Engine"] == "gufo"

    state.local_gateway.fail_logs = True
    resp = client.get("/api/debug/llm/gateway-logs", headers=_auth(key))
    assert resp.status_code == 502
    assert "/debug/logs/gufo" in resp.json()["detail"]


def test_upstream_logs_502_names_the_engine(
    box: tuple[TestClient, str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, state = box

    async def broken(stream: str = "upstream") -> str:
        raise LocalGatewayError("refused")

    monkeypatch.setattr(state.local_gateway, "tail_upstream_logs", broken, raising=False)
    resp = client.get("/api/debug/llm/upstream-logs", headers=_auth(key))
    assert resp.status_code == 502
    assert "active engine: gufo" in resp.json()["detail"]


def test_upstream_logs_carry_the_engine_header(
    box: tuple[TestClient, str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, state = box

    async def tail(stream: str = "upstream") -> str:
        return "x\ny\nz"

    monkeypatch.setattr(state.local_gateway, "tail_upstream_logs", tail, raising=False)
    resp = client.get("/api/debug/llm/upstream-logs", params={"tail": 2}, headers=_auth(key))
    assert resp.text == "y\nz" and resp.headers["X-JBrain-Engine"] == "gufo"


def test_an_unreadable_engine_setting_reads_as_the_default(
    box: tuple[TestClient, str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, state = box

    async def broken(ctx: object) -> str:
        raise RuntimeError("db down")

    monkeypatch.setattr(state.settings_store, "llm_local_engine_effective", broken)
    resp = client.get("/api/debug/jcode/logs", headers=_auth(key))
    assert resp.status_code == 200
    assert state.supervisor_client.events == ["logs jcode", "logs gufo"]


# --- slot save/restore probe ------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/debug/llm/perplexity"),
        ("GET", "/api/debug/llm/perplexity/status"),
        ("POST", "/api/debug/llm/slot-probe"),
        ("GET", "/api/debug/llm/kv-prefix"),
        ("GET", "/api/debug/llm/slot-pin-leaks"),
    ],
)
def test_the_llama_cpp_jobs_are_gone_with_their_engines(
    box: tuple[TestClient, str, Any], method: str, path: str
) -> None:
    # They served the retired llama.cpp engines (owner, 2026-12-21, Gufo-only): none is a route.
    client, key, state = box
    resp = client.request(method, path, json={} if method == "POST" else None, headers=_auth(key))
    assert resp.status_code in (404, 405)
    assert state.supervisor_client.events == []


# --- Gufo probe one-shot (GUFO_ENGINE_PLAN G0) -------------------------------------------


def test_gufo_probe_unloads_then_starts_the_fixed_job(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box
    sup = state.supervisor_client

    resp = client.post("/api/debug/llm/gufo-probe", json={"keep_scratch": True}, headers=_auth(key))

    assert resp.status_code == 202, resp.text
    assert sup.gufo_posts == [{"keep_scratch": True}]
    assert sup.events == [f"unload {local_catalog.GUFO_FLASH_NEXT_ID}", "gufo-probe"]
    assert resp.json()["unloaded"] == [local_catalog.GUFO_FLASH_NEXT_ID]


@pytest.mark.parametrize(
    "body",
    [
        {"args": ["--sessions", "99"]},
        {"image": "x"},
        {"keep_scratch": "maybe"},
        {"stage": "g2"},
        {"stage": "g1; rm -rf /"},
    ],
)
def test_gufo_probe_takes_no_free_form_input(box: tuple[TestClient, str, Any], body: dict) -> None:
    client, key, state = box
    resp = client.post("/api/debug/llm/gufo-probe", json=body, headers=_auth(key))
    assert resp.status_code == 422
    assert state.supervisor_client.gufo_posts == []
    assert state.local_gateway.unloaded == []


def test_gufo_probe_checks_for_a_oneshot_before_unloading(
    box: tuple[TestClient, str, Any],
) -> None:
    client, key, state = box
    state.supervisor_client.oneshot = "update"
    resp = client.post("/api/debug/llm/gufo-probe", json={}, headers=_auth(key))
    assert resp.status_code == 409 and "update" in resp.json()["detail"]
    assert state.local_gateway.unloaded == []
    assert state.supervisor_client.gufo_posts == []


def test_gufo_probe_g1_names_its_stage(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box
    resp = client.post("/api/debug/llm/gufo-probe", json={"stage": "g1"}, headers=_auth(key))
    assert resp.status_code == 202, resp.text
    # A g0 run sends no stage, so it still reaches a supervisor older than the field.
    client.post("/api/debug/llm/gufo-probe", json={}, headers=_auth(key))
    client.post("/api/debug/llm/gufo-probe", json={"stage": "p4"}, headers=_auth(key))
    assert state.supervisor_client.gufo_posts == [
        {"keep_scratch": False, "stage": "g1"},
        {"keep_scratch": False},
        {"keep_scratch": False, "stage": "p4"},
    ]


@pytest.mark.parametrize(
    ("answer", "words"), [(404, "Ops → Update"), (409, "one-shot"), (422, "Ops → Update")]
)
def test_gufo_probe_maps_supervisor_refusals(
    box: tuple[TestClient, str, Any], answer: int, words: str
) -> None:
    client, key, state = box
    state.supervisor_client.gufo_answer = answer
    resp = client.post("/api/debug/llm/gufo-probe", json={}, headers=_auth(key))
    assert resp.status_code == 409 and words in resp.json()["detail"]


def test_gufo_probe_status_parses_results_and_gpu_memory(
    box: tuple[TestClient, str, Any],
) -> None:
    client, key, state = box
    state.supervisor_client.gufo_tail = (
        "[gufo-probe] before_stop mem_info_gtt_used=70000000000\n"
        "[gufo-probe] after_stop mem_info_gtt_used=1000000000\n"
        '[gufo-probe] RESULT serve {"sessions": 14, "context": 1048576}\n'
        "noise from gufo bench\n"
        '[gufo-probe] RESULT needle {"found": true, "prompt_tokens": 998000}\n'
        "[gufo-probe] RESULT broken {not json}\n"
    )

    body = client.get("/api/debug/llm/gufo-probe/status", headers=_auth(key)).json()

    assert body["state"] == "exited"
    assert body["results"]["serve"] == {"sessions": 14, "context": 1048576}
    assert body["results"]["needle"]["found"] is True
    assert body["results"]["broken"] == {"unparsed": "{not json}"}
    assert body["gpu"] == {
        "before_stop": {"mem_info_gtt_used": 70000000000},
        "after_stop": {"mem_info_gtt_used": 1000000000},
    }


def test_gufo_probe_status_against_an_older_supervisor_is_409(
    box: tuple[TestClient, str, Any],
) -> None:
    client, key, state = box
    state.supervisor_client.gufo_answer = 404
    resp = client.get("/api/debug/llm/gufo-probe/status", headers=_auth(key))
    assert resp.status_code == 409 and "Ops → Update" in resp.json()["detail"]


# --- edges ------------------------------------------------------------------------------


def test_a_supervisor_without_the_oneshot_route_reads_as_nothing_in_flight(
    box: tuple[TestClient, str, Any],
) -> None:
    client, key, state = box
    state.supervisor_client.no_oneshot_route = True
    body = client.get("/api/debug/llm/engine", headers=_auth(key)).json()
    assert body["oneshot"] is None


def test_the_engine_read_never_asks_for_the_retired_perplexity_job(
    box: tuple[TestClient, str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, state = box
    sup = state.supervisor_client
    sup.oneshot = "update"
    real_get = sup.get
    reads: list[str] = []

    async def counting(url: str, params: dict | None = None, headers: dict | None = None):
        reads.append(url)
        return await real_get(url, params=params, headers=headers)

    monkeypatch.setattr(sup, "get", counting)
    body = client.get("/api/debug/llm/engine", headers=_auth(key)).json()
    assert body["oneshot"] == "update"
    assert not any(url.startswith("/perplexity") for url in reads)


def test_switch_refuses_while_any_oneshot_runs(box: tuple[TestClient, str, Any]) -> None:
    client, key, state = box
    for kind in ("update", "refresh", "provision"):
        state.supervisor_client.oneshot = kind
        resp, _ = _switch(client, key, "gufo")
        assert resp.status_code == 409 and kind in resp.json()["detail"]
    assert state.supervisor_client.events == []
    assert state.local_gateway.unloaded == []


def test_switch_against_an_older_supervisor_goes_ahead(
    box: tuple[TestClient, str, Any],
) -> None:
    # No /oneshot route reads as nothing in flight; there is no second read to fall back on.
    client, key, state = box
    state.supervisor_client.no_oneshot_route = True
    resp, final = _switch(client, key, "gufo")
    assert resp.status_code == 202 and final is not None and final["stage"] == "done"


def test_debug_engine_affecting_routes_refuse_while_a_switch_runs(
    box: tuple[TestClient, str, Any],
) -> None:
    client, key, state = box
    switcher: EngineSwitcher = state.engine_switcher
    asyncio.run(switcher._lock.acquire())
    try:
        for path, body in (
            ("/api/debug/update", None),
            ("/api/debug/backup", None),
            ("/api/debug/refresh?service=api", None),
        ):
            resp = client.post(path, json=body, headers=_auth(key))
            assert resp.status_code == 409, (path, resp.text)
            assert "engine switch is in progress" in resp.json()["detail"]
    finally:
        switcher._lock.release()


def test_debug_cancel_is_409_outside_draining(box: tuple[TestClient, str, Any]) -> None:
    client, key, _ = box
    resp = client.post("/api/debug/llm/engine/cancel", headers=_auth(key))
    assert resp.status_code == 409 and "draining" in resp.json()["detail"]
    assert client.post("/api/debug/llm/engine/cancel").status_code == 401


def test_gufo_cache_log_parses_the_engines_cache_lines(
    box: tuple[TestClient, str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, state = box

    async def tail(stream: str = "upstream") -> str:
        return (
            "t0 [INFO] [http] request=1 event=completed\n"
            "t1 [INFO] [cache] schema=component-cache-v1 event=acquire reuse=none\n"
            "t2 [INFO] [cache] schema=component-cache-v1 event=retention action=2 reason=1"
        )

    monkeypatch.setattr(state.local_gateway, "tail_upstream_logs", tail, raising=False)
    resp = client.get("/api/debug/llm/gufo-cache-log", headers=_auth(key))
    assert resp.status_code == 200
    body = resp.json()
    assert body["acquire"] == {"none": 1}
    assert body["retention"] == {"removed:byte_capacity": 1}
    assert len(body["events"]) == 2
    counts = client.get(
        "/api/debug/llm/gufo-cache-log", params={"events": "false"}, headers=_auth(key)
    ).json()
    assert "events" not in counts

    async def broken(stream: str = "upstream") -> str:
        raise LocalGatewayError("refused")

    monkeypatch.setattr(state.local_gateway, "tail_upstream_logs", broken, raising=False)
    assert client.get("/api/debug/llm/gufo-cache-log", headers=_auth(key)).status_code == 502


def test_cache_trace_reads_the_window_it_was_asked_for(
    box: tuple[TestClient, str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, _state = box
    asked: dict[str, Any] = {}

    async def trace(maker: object, ctx: object, **kw: Any) -> dict[str, Any]:
        asked.update(kw)
        return {"calls": 0, "streams": []}

    monkeypatch.setattr(model_calls, "cache_trace", trace)
    resp = client.get(
        "/api/debug/llm/cache-trace", params={"hours": 2, "ref": "chat:1"}, headers=_auth(key)
    )
    assert resp.status_code == 200 and resp.json() == {"calls": 0, "streams": []}
    assert asked == {"seconds": 7200.0, "model": None, "ref": "chat:1"}
    assert (
        client.get(
            "/api/debug/llm/cache-trace", params={"hours": 999}, headers=_auth(key)
        ).status_code
        == 422
    )
