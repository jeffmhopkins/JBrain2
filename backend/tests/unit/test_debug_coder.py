"""The debug token's handle on the Coder runtime check and build-speed probe (C0).

The supervisor is faked at the HTTP boundary. What is pinned: the routes need a token,
the probe starts with no body at all, the supervisor's refusals (409 busy, 503 runtime or
image missing) are this call's own answer, the job polls until the probe finishes and
returns its status, and a supervisor that forgets the probe (a restart) or never
finishes ends the job with a reason instead of hanging it.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain.coder import supervisor as coder_sup
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture

PID = "0123456789abcdef0123456789abcdef"
RESULT: dict[str, Any] = {
    "ok": True,
    "npm_ci_s": 41.2,
    "build_s": 18.0,
    "dmesg_head": "[   0.000000] Starting gVisor...",
    "cgroup": "0::/jbrain.slice/jbrain-coder.slice/docker-1.scope",
    "pids_limit_held": True,
    "error": None,
}
DONE = {"state": "done", "runsc": RESULT, "runc": {**RESULT, "dmesg_head": None}, "error": None}


class FakeSupervisor:
    """The supervisor's three Coder routes, scripted per test."""

    def __init__(self) -> None:
        self.runtime: httpx.Response = httpx.Response(
            200, json={"runsc": True, "systemd_cgroup": True, "reason": None}
        )
        self.start: httpx.Response = httpx.Response(202, json={"probe_id": PID})
        self.statuses: list[httpx.Response | Exception] = [
            httpx.Response(200, json={"state": "running", "runsc": None, "runc": None}),
            httpx.Response(200, json=DONE),
        ]
        self.seen: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.headers["Authorization"] == "Bearer sek"
        if request.url.path == "/coder/runtime":
            return self.runtime
        if request.url.path == "/coder/probe":
            return self.start
        nxt = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url="http://supervisor", transport=httpx.MockTransport(self.handler)
        )


@pytest.fixture
def sup(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> FakeSupervisor:
    client, _ = debug_client
    fake = FakeSupervisor()
    _state(client).supervisor_client = fake.client()
    monkeypatch.setattr(coder_sup, "POLL_INTERVAL_S", 0.0)
    return fake


def _poll(client: TestClient, key: str, job_id: str) -> dict[str, Any]:
    status: dict[str, Any] = {"status": "pending"}
    for _ in range(100):
        status = client.get(f"/api/debug/jobs/{job_id}", headers=_auth(key)).json()
        if status["status"] != "pending":
            break
        time.sleep(0.02)
    return status


def test_needs_a_token(debug_client: tuple[TestClient, str], sup: FakeSupervisor) -> None:  # noqa: F811
    client, _ = debug_client
    assert client.get("/api/debug/coder/runtime").status_code == 401
    assert client.post("/api/debug/coder/probe").status_code == 401
    assert sup.seen == []


def test_scope_is_advertised(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, key = debug_client
    assert "coder.probe" in client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]


def test_runtime_is_proxied(debug_client: tuple[TestClient, str], sup: FakeSupervisor) -> None:  # noqa: F811
    client, key = debug_client
    resp = client.get("/api/debug/coder/runtime", headers=_auth(key))
    assert resp.json() == {"runsc": True, "systemd_cgroup": True, "reason": None}
    sup.runtime = httpx.Response(
        200, json={"runsc": False, "systemd_cgroup": True, "reason": "runsc not installed"}
    )
    assert client.get("/api/debug/coder/runtime", headers=_auth(key)).json()["runsc"] is False


def test_runtime_supervisor_failure_is_a_502(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
) -> None:
    client, key = debug_client
    sup.runtime = httpx.Response(500, text="boom")
    resp = client.get("/api/debug/coder/runtime", headers=_auth(key))
    assert resp.status_code == 502 and "boom" in resp.json()["detail"]


def test_probe_runs_as_a_job_and_returns_both_results(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
) -> None:
    client, key = debug_client
    # A body is never forwarded: the supervisor route takes none.
    resp = client.post("/api/debug/coder/probe", headers=_auth(key), json={"image": "x"})
    assert resp.status_code == 202
    assert resp.json()["probe_id"] == PID
    status = _poll(client, key, resp.json()["job_id"])
    assert status["status"] == "done", status
    result = status["result"]
    assert result["probe_id"] == PID and result["state"] == "done"
    assert result["runsc"]["npm_ci_s"] == 41.2 and result["runc"]["dmesg_head"] is None
    start = next(r for r in sup.seen if r.url.path == "/coder/probe")
    assert start.method == "POST" and start.content == b""
    assert sum(r.url.path == f"/coder/probe/{PID}" for r in sup.seen) == 2


@pytest.mark.parametrize(
    ("reply", "code", "words"),
    [
        (httpx.Response(409, json={"detail": "a coder probe is already running"}), 409, "already"),
        (httpx.Response(503, json={"detail": "sandbox runtime missing: runsc"}), 503, "runsc"),
        (httpx.Response(202, json={"probe_id": "../../x"}), 502, "malformed"),
        (httpx.Response(202, json=["nope"]), 502, "unexpected"),
        (httpx.Response(500, json={"detail": {"nested": 1}}), 502, "nested"),
    ],
)
def test_probe_start_refusals_are_the_calls_own_answer(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
    reply: httpx.Response,
    code: int,
    words: str,
) -> None:
    client, key = debug_client
    sup.start = reply
    resp = client.post("/api/debug/coder/probe", headers=_auth(key))
    assert resp.status_code == code
    assert words in resp.json()["detail"]


def test_a_forgotten_probe_ends_the_job_with_a_reason(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
) -> None:
    client, key = debug_client
    sup.statuses = [httpx.Response(404, json={"detail": "unknown probe"})]
    job_id = client.post("/api/debug/coder/probe", headers=_auth(key)).json()["job_id"]
    status = _poll(client, key, job_id)
    assert status["status"] == "error" and "restarted" in status["error"]


def test_a_dropped_connection_is_retried(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
) -> None:
    client, key = debug_client
    sup.statuses = [httpx.ConnectError("supervisor restarting"), httpx.Response(200, json=DONE)]
    job_id = client.post("/api/debug/coder/probe", headers=_auth(key)).json()["job_id"]
    assert _poll(client, key, job_id)["status"] == "done"


# --- the client's deadline, without the app -------------------------------------


async def test_wait_gives_up_at_the_deadline() -> None:
    fake = FakeSupervisor()
    fake.statuses = [httpx.Response(200, json={"state": "running"})]
    now = [0.0]
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    async with fake.client() as client:
        with pytest.raises(coder_sup.CoderSupervisorError) as err:
            await coder_sup.wait_for_probe(
                client, "sek", PID, poll_s=5, deadline_s=12, sleep=sleep, clock=lambda: now[0]
            )
    assert err.value.status == 504 and "still running" in err.value.detail
    assert slept == [5, 5, 5]


async def test_status_refuses_a_malformed_id_without_asking() -> None:
    fake = FakeSupervisor()
    async with fake.client() as client:
        with pytest.raises(coder_sup.CoderSupervisorError) as err:
            await coder_sup.probe_status(client, "sek", "../coder/runtime")
    assert err.value.status == 404 and fake.seen == []


async def test_a_non_json_error_body_is_quoted() -> None:
    fake = FakeSupervisor()
    fake.runtime = httpx.Response(502, text="<html>bad gateway</html>")
    async with fake.client() as client:
        with pytest.raises(coder_sup.CoderSupervisorError) as err:
            await coder_sup.runtime(client, "sek")
    assert err.value.status == 502 and "bad gateway" in err.value.detail
