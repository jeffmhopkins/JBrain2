"""The debug token's handle on the Coder desktop probe (CODER_SESSIONS_PLAN C6a).

The supervisor is faked at the HTTP boundary. What is pinned: the route needs a token and
forwards no body, the supervisor's refusals (409 busy, 503 runtime or image missing) are
the call's own answer, the job polls until the probe finishes and returns the sandbox's
report beside the host's measurements, and a forgotten or never-finishing probe ends the
job with a reason.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain.coder import supervisor as coder_sup
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture

PID = "fedcba9876543210fedcba9876543210"
RESULT: dict[str, Any] = {
    "ok": True,
    "chromium_version": "Chromium 156.0.8078.149",
    "userns": False,
    "chromium_sandbox": False,
    "sandbox_error": "chromium exited 1: No usable sandbox!",
    "desktop_start_s": 1.7,
    "tools": ["click", "drag", "key", "screenshot", "scroll", "type"],
    "screenshot": {"ok": True, "png_valid": True, "bytes": 22005, "width": 1280, "height": 800},
    "click_ok": True,
    "type_ok": True,
    "vnc_loopback": True,
    "vnc_external_refused": True,
    "memory_peak_bytes": None,
    "error": None,
}
HOST = {"image_bytes": 1_564_461_566, "peak_memory_bytes": 313_061_376, "wall_s": 8.1}
DONE = {"state": "done", "result": RESULT, "host": HOST, "error": None}


class FakeSupervisor:
    def __init__(self) -> None:
        self.start = httpx.Response(202, json={"probe_id": PID})
        self.statuses: list[httpx.Response | Exception] = [
            httpx.Response(
                200,
                json={"state": "running", "result": None, "host": None, "error": None},
            ),
            httpx.Response(200, json=DONE),
        ]
        self.seen: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.headers["Authorization"] == "Bearer sek"
        if request.url.path == "/coder/desktop-probe":
            return self.start
        assert request.url.path == f"/coder/desktop-probe/{PID}"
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
    assert client.post("/api/debug/coder/desktop-probe").status_code == 401
    assert sup.seen == []


def test_runs_as_a_job_and_returns_both_views(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
) -> None:
    client, key = debug_client
    resp = client.post("/api/debug/coder/desktop-probe", headers=_auth(key), json={"image": "x"})
    assert resp.status_code == 202 and resp.json()["probe_id"] == PID
    status = _poll(client, key, resp.json()["job_id"])
    assert status["status"] == "done", status
    result = status["result"]
    assert result == {"probe_id": PID, **DONE}
    start = next(r for r in sup.seen if r.url.path == "/coder/desktop-probe")
    # A body is never forwarded: the supervisor route takes none.
    assert start.method == "POST" and start.content == b""


@pytest.mark.parametrize(
    ("reply", "code", "words"),
    [
        (
            httpx.Response(409, json={"detail": "a desktop probe is already running"}),
            409,
            "already",
        ),
        (
            httpx.Response(503, json={"detail": "jbrain2-coder-desktop:local is not built"}),
            503,
            "built",
        ),
        (httpx.Response(202, json={"probe_id": "../../x"}), 502, "malformed"),
    ],
)
def test_start_refusals_are_the_calls_own_answer(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
    reply: httpx.Response,
    code: int,
    words: str,
) -> None:
    client, key = debug_client
    sup.start = reply
    resp = client.post("/api/debug/coder/desktop-probe", headers=_auth(key))
    assert resp.status_code == code and words in resp.json()["detail"]


def test_a_forgotten_probe_ends_the_job_with_a_reason(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
) -> None:
    client, key = debug_client
    sup.statuses = [httpx.Response(404, json={"detail": "unknown probe"})]
    job_id = client.post("/api/debug/coder/desktop-probe", headers=_auth(key)).json()["job_id"]
    status = _poll(client, key, job_id)
    assert status["status"] == "error" and "restarted" in status["error"]


def test_a_dropped_connection_is_retried(
    debug_client: tuple[TestClient, str],  # noqa: F811
    sup: FakeSupervisor,
) -> None:
    client, key = debug_client
    sup.statuses = [httpx.ConnectError("supervisor restarting"), httpx.Response(200, json=DONE)]
    job_id = client.post("/api/debug/coder/desktop-probe", headers=_auth(key)).json()["job_id"]
    assert _poll(client, key, job_id)["status"] == "done"


async def test_wait_gives_up_at_the_deadline() -> None:
    fake = FakeSupervisor()
    fake.statuses = [httpx.Response(200, json={"state": "running"})]
    now = [0.0]

    async def sleep(s: float) -> None:
        now[0] += s

    async with fake.client() as client:
        with pytest.raises(coder_sup.CoderSupervisorError) as err:
            await coder_sup.wait_for_desktop_probe(
                client, "sek", PID, poll_s=5, deadline_s=12, sleep=sleep, clock=lambda: now[0]
            )
    assert err.value.status == 504 and "desktop probe" in err.value.detail


async def test_status_refuses_a_malformed_id_without_asking() -> None:
    fake = FakeSupervisor()
    async with fake.client() as client:
        with pytest.raises(coder_sup.CoderSupervisorError) as err:
            await coder_sup.desktop_probe_status(client, "sek", "../coder/runtime")
    assert err.value.status == 404 and fake.seen == []
