"""Coder sessions on the debug API (CODER_SESSIONS_PLAN §5 C2), scope `coder.write`: create,
start, stop and delete as jobs, every fast refusal answered on the POST itself, the clone's result
in the job; and `coder.read` / `coder.write` advertised in `whoami`."""

from __future__ import annotations

import asyncio
import gzip
import json
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain.api import debug
from tests.unit.test_coder_sessions import OWNER, URL, FakeRepo, Gateway, Sup, _row, make_deps
from tests.unit.test_coder_web_tools import Streamed
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture
from tests.unit.test_debug_coder_smoke import _poll

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

SID = "abcdefghijk"


@pytest.fixture
def wired(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, str, Sup, Any]]:
    client, key = debug_client
    sup = Sup()
    deps = make_deps(sup, repo=FakeRepo([_row("running", sid=SID)]), gateway=Gateway())

    async def owner(maker: Any) -> str:
        return OWNER

    monkeypatch.setattr(debug, "owner_principal_id", owner)
    _state(client).coder_deps = deps
    yield client, key, sup, deps


def test_the_scopes_are_advertised(wired: tuple[TestClient, str, Sup, Any]) -> None:
    client, key, _, _ = wired
    scopes = client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]
    assert "coder.read" in scopes and "coder.write" in scopes


def test_create_is_a_job_with_the_clone_result(wired: tuple[TestClient, str, Sup, Any]) -> None:
    client, key, sup, deps = wired
    deps.repo.rows.clear()
    assert client.post("/api/debug/coder/sessions", json={"repo_url": URL}).status_code == 401
    r = client.post(
        "/api/debug/coder/sessions",
        json={"repo_url": URL, "branch": "dev", "turn_minutes": 10},
        headers=_auth(key),
    )
    assert r.status_code == 202
    sid = r.json()["sid"]
    status = _poll(client, key, r.json()["job_id"])
    assert status["status"] == "done", status
    result = status["result"]
    assert result["action"] == "create" and result["sid"] == sid and result["state"] == "running"
    assert result["clone"]["exit_code"] == 0
    assert deps.repo.rows[sid].turn_open_until is not None


def test_create_with_no_repo_inits_an_empty_work_dir(
    wired: tuple[TestClient, str, Sup, Any],
) -> None:
    client, key, _, deps = wired
    deps.repo.rows.clear()
    r = client.post("/api/debug/coder/sessions", json={}, headers=_auth(key))
    assert r.status_code == 202
    status = _poll(client, key, r.json()["job_id"])
    assert status["status"] == "done", status
    assert status["result"]["clone"]["exit_code"] == 0
    assert deps.repo.rows[r.json()["sid"]].repo_url == ""


def test_start_is_a_job_on_the_disk_with_no_clone(
    wired: tuple[TestClient, str, Sup, Any],
) -> None:
    client, key, sup, deps = wired
    deps.repo.rows[SID] = replace(_row("stopped", sid=SID), relay_generation=1)
    assert client.post(f"/api/debug/coder/sessions/{SID}/start").status_code == 401
    r = client.post(f"/api/debug/coder/sessions/{SID}/start", headers=_auth(key))
    assert r.status_code == 202 and r.json()["sid"] == SID
    status = _poll(client, key, r.json()["job_id"])
    assert status["status"] == "done", status
    result = status["result"]
    assert result["action"] == "start" and result["state"] == "running"
    assert result.get("clone") is None
    assert [x.url.path for x in sup.seen][-1] == "/coder/session"
    # Refused on the POST itself: it is running now.
    again = client.post(f"/api/debug/coder/sessions/{SID}/start", headers=_auth(key))
    assert again.status_code == 409 and "running" in again.json()["detail"]


def test_create_refusals_answer_on_the_post(wired: tuple[TestClient, str, Sup, Any]) -> None:
    client, key, _, _ = wired
    bad = client.post(
        "/api/debug/coder/sessions", json={"repo_url": "https://u:p@x.org/a"}, headers=_auth(key)
    )
    assert bad.status_code == 422
    too_long = {"repo_url": URL, "turn_minutes": 121}
    assert (
        client.post("/api/debug/coder/sessions", json=too_long, headers=_auth(key)).status_code
        == 422
    )


def test_a_launch_refusal_is_the_jobs_error(wired: tuple[TestClient, str, Sup, Any]) -> None:
    client, key, sup, deps = wired
    deps.repo.rows.clear()
    sup.create = httpx.Response(503, json={"detail": "jbc INPUT rule missing", "code": "host"})
    r = client.post("/api/debug/coder/sessions", json={"repo_url": URL}, headers=_auth(key))
    status = _poll(client, key, r.json()["job_id"])
    assert status["status"] == "error" and "INPUT" in status["error"]


def test_stop_and_delete_are_jobs(wired: tuple[TestClient, str, Sup, Any]) -> None:
    client, key, sup, deps = wired
    r = client.post(f"/api/debug/coder/sessions/{SID}/stop", headers=_auth(key))
    assert r.status_code == 202
    result = _poll(client, key, r.json()["job_id"])["result"]
    assert result["action"] == "stop" and result["state"] == "stopped"
    assert result["stopped_reason"] == "debug"
    r = client.delete(f"/api/debug/coder/sessions/{SID}", headers=_auth(key))
    result = _poll(client, key, r.json()["job_id"])["result"]
    assert result["action"] == "delete" and result["state"] == "deleted"
    assert [x.url.path for x in sup.calls("DELETE")] == [f"/coder/session/{SID}"]
    for path, method in (
        ("/api/debug/coder/sessions/zzzzzzzzzzz/stop", "post"),
        ("/api/debug/coder/sessions/zzzzzzzzzzz", "delete"),
    ):
        job = getattr(client, method)(path, headers=_auth(key)).json()["job_id"]
        status = _poll(client, key, job)
        assert status["status"] == "error" and "no such" in status["error"]


def test_unwired_or_ownerless_boxes_refuse(
    wired: tuple[TestClient, str, Sup, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, _, _ = wired

    async def nobody(maker: Any) -> None:
        return None

    monkeypatch.setattr(debug, "owner_principal_id", nobody)
    assert (
        client.post(f"/api/debug/coder/sessions/{SID}/stop", headers=_auth(key)).status_code == 409
    )
    _state(client).coder_deps = None
    for r in (
        client.post("/api/debug/coder/sessions", json={"repo_url": URL}, headers=_auth(key)),
        client.delete(f"/api/debug/coder/sessions/{SID}", headers=_auth(key)),
    ):
        assert r.status_code == 503


def test_a_refused_repo_url_never_reaches_the_activity_feed(
    wired: tuple[TestClient, str, Sup, Any],
) -> None:
    """The feed is shown on the console: a credential in a refused URL must not land there."""
    client, key, _, deps = wired
    deps.repo.rows.clear()
    secret_url = "https://user:hunter2@x.org/a"
    assert (
        client.post(
            "/api/debug/coder/sessions", json={"repo_url": secret_url}, headers=_auth(key)
        ).status_code
        == 422
    )
    client.post("/api/debug/coder/sessions", json={"repo_url": URL}, headers=_auth(key))
    events = client.get("/api/debug/activity", headers=_auth(key)).json()["events"]
    details = [e["detail"] for e in events if e["path"] == "/api/debug/coder/sessions"]
    assert details == ["coder session create", f"coder session create ({URL})"]
    assert all("hunter2" not in d for d in details)


# --- network modes (C2b) -------------------------------------------------------------------


def test_create_takes_the_network_mode(wired: tuple[TestClient, str, Sup, Any]) -> None:
    client, key, _, deps = wired
    deps.repo.rows.clear()
    body = {"repo_url": URL, "network_mode": "off", "extra_hosts": [".example.org"]}
    r = client.post("/api/debug/coder/sessions", json=body, headers=_auth(key))
    assert r.status_code == 202
    status = _poll(client, key, r.json()["job_id"])
    assert status["result"]["network_mode"] == "off"
    assert status["result"]["extra_hosts"] == [".example.org"]
    bad = {"repo_url": URL, "extra_hosts": ["10.0.0.1"]}
    assert client.post("/api/debug/coder/sessions", json=bad, headers=_auth(key)).status_code == 422


def test_patch_changes_the_mode_and_cuts_on_a_narrowing(
    wired: tuple[TestClient, str, Sup, Any],
) -> None:
    client, key, sup, deps = wired
    deps.repo.rows[SID] = replace(deps.repo.rows[SID], gateway_ip="10.230.0.40", network_mode="web")
    deps.gateway_client = Gateway(httpx.Response(200, json={"cut": 2})).factory
    url = f"/api/debug/coder/sessions/{SID}"
    assert client.patch(url, json={"network_mode": "off"}).status_code == 401
    r = client.patch(url, json={"network_mode": "code"}, headers=_auth(key))
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["action"], out["network_mode"], out["tunnels_cut"]) == ("network", "code", 2)
    assert sup.calls("POST", "/coder/egress_modes")
    r = client.patch(url, json={"network_mode": "web"}, headers=_auth(key))
    assert r.json()["tunnels_cut"] is None
    bad = client.patch(url, json={"network_mode": "open"}, headers=_auth(key))
    assert bad.status_code == 422
    missing = client.patch(
        "/api/debug/coder/sessions/zzzzzzzzzzz", json={"network_mode": "off"}, headers=_auth(key)
    )
    assert missing.status_code == 404


# --- C3: a debug turn and a preview probe ----------------------------------------------


class _Runner:
    def __init__(self, refuse: Exception | None = None) -> None:
        self.refuse = refuse
        self.calls: list[tuple[str, str, str]] = []
        self.modes: list[str | None] = []

    async def start_turn(  # noqa: ANN201
        self, owner: str, session_id: str, message: str, *, max_live: int, mode: str | None = None
    ):
        from jbrain.coder.runner import CoderTurn

        self.calls.append((owner, session_id, message))
        self.modes.append(mode)
        if self.refuse is not None:
            raise self.refuse
        live = CoderTurn(session_id, SID)

        async def drive() -> None:
            live.emit(b'data: {"type":"text_delta","text":"ok"}\n\n')
            live.emit(b'data: {"type":"done","stop_reason":"end_turn"}\n\n')
            live.finish()

        live.task = asyncio.ensure_future(drive())
        return "run-1", live

    def detach_all(self) -> list[Any]:
        return []


def test_a_debug_turn_is_a_job_with_the_translated_events(
    wired: tuple[TestClient, str, Sup, Any],
) -> None:
    client, key, _, _ = wired
    runner = _Runner()
    _state(client).coder_runner = runner
    r = client.post(
        f"/api/debug/coder/sessions/{SID}/turn", json={"message": "hi"}, headers=_auth(key)
    )
    assert r.status_code == 202
    result = _poll(client, key, r.json()["job_id"])["result"]
    assert result["run_id"] == "run-1" and result["stop_reason"] == "end_turn"
    assert result["events"][0] == {"type": "text_delta", "text": "ok"}
    assert result["events_total"] == 2
    assert result["reason"] is None
    assert runner.calls == [(OWNER, "11111111-1111-1111-1111-111111111111", "hi")]
    assert runner.modes == [None]
    r = client.post(
        f"/api/debug/coder/sessions/{SID}/turn",
        json={"message": "plan it", "mode": "plan"},
        headers=_auth(key),
    )
    _poll(client, key, r.json()["job_id"])
    assert runner.modes == [None, "plan"]


def test_debug_turn_refusals(wired: tuple[TestClient, str, Sup, Any]) -> None:
    from jbrain.coder.runner import TurnRefused

    client, key, _, _ = wired
    url = f"/api/debug/coder/sessions/{SID}/turn"
    assert client.post(url, json={"message": "hi"}, headers=_auth(key)).status_code == 503
    _state(client).coder_runner = _Runner(TurnRefused(409, "a turn is already running"))
    r = client.post(url, json={"message": "hi"}, headers=_auth(key))
    assert r.status_code == 409 and "already" in r.json()["detail"]
    missing = client.post(
        "/api/debug/coder/sessions/zzzzzzzzzzz/turn", json={"message": "hi"}, headers=_auth(key)
    )
    assert missing.status_code == 404
    assert client.post(url, json={"message": ""}, headers=_auth(key)).status_code == 422


def test_a_preview_probe_goes_through_the_gateway(
    wired: tuple[TestClient, str, Sup, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, _, deps = wired
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<h1>vite</h1>")

    deps.repo.rows[SID] = replace(deps.repo.rows[SID], gateway_ip="10.230.0.40")
    monkeypatch.setattr(
        deps,
        "gateway_client",
        lambda **kw: httpx.AsyncClient(transport=Streamed(handler), **kw),
    )
    r = client.get(f"/api/debug/coder/sessions/{SID}/preview/5173", headers=_auth(key))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "sid": SID,
        "port": 5173,
        "status": 200,
        "content_type": "text/html",
        "bytes": 13,
        "head": "<h1>vite</h1>",
    }
    assert str(seen[0].url) == "http://10.230.0.40:8090/preview/5173/"
    assert seen[0].headers["x-coder-relay"]
    assert seen[0].headers["accept-encoding"] == "identity"


def test_a_preview_probe_never_inflates_a_stacked_encoding(
    wired: tuple[TestClient, str, Sup, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, _, deps = wired
    bomb = gzip.compress(gzip.compress(gzip.compress(b"\0" * (64 * 1024 * 1024))))
    dense = gzip.compress(b"a" * (8 * 1024 * 1024))
    bodies = [(bomb, "gzip, gzip, gzip"), (dense, "gzip")]

    def handler(_request: httpx.Request) -> httpx.Response:
        body, coding = bodies.pop(0)
        headers = {"content-type": "text/html", "content-encoding": coding}
        return httpx.Response(200, headers=headers, stream=httpx.ByteStream(body))

    deps.repo.rows[SID] = replace(deps.repo.rows[SID], gateway_ip="10.230.0.40")
    monkeypatch.setattr(
        deps,
        "gateway_client",
        lambda **kw: httpx.AsyncClient(transport=Streamed(handler), **kw),
    )
    r = client.get(f"/api/debug/coder/sessions/{SID}/preview/5173", headers=_auth(key))
    assert r.status_code == 502 and "encoding" in r.json()["detail"]
    r = client.get(f"/api/debug/coder/sessions/{SID}/preview/5173", headers=_auth(key))
    assert r.status_code == 200 and r.json()["bytes"] == 1024 * 1024


def test_preview_probe_refusals(
    wired: tuple[TestClient, str, Sup, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, key, _, deps = wired
    deps.repo.rows[SID] = replace(deps.repo.rows[SID], gateway_ip="10.230.0.40")
    assert (
        client.get(f"/api/debug/coder/sessions/{SID}/preview/8080", headers=_auth(key)).status_code
        == 422
    )

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    monkeypatch.setattr(
        deps,
        "gateway_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(down), **kw),
    )
    r = client.get(f"/api/debug/coder/sessions/{SID}/preview/5173", headers=_auth(key))
    assert r.status_code == 502
    missing = client.get("/api/debug/coder/sessions/zzzzzzzzzzz/preview/5173", headers=_auth(key))
    assert missing.status_code == 404
    deps.repo.rows[SID] = replace(deps.repo.rows[SID], state="stopped")
    r = client.get(f"/api/debug/coder/sessions/{SID}/preview/5173", headers=_auth(key))
    assert r.status_code == 409


def test_create_and_start_take_the_desktop_switch(
    wired: tuple[TestClient, str, Sup, Any],
) -> None:
    client, key, sup, deps = wired
    deps.repo.rows.clear()
    r = client.post(
        "/api/debug/coder/sessions", json={"repo_url": URL, "desktop": True}, headers=_auth(key)
    )
    assert r.status_code == 202
    status = _poll(client, key, r.json()["job_id"])
    assert status["result"]["desktop"] is True
    assert json.loads(sup.calls("POST", "/coder/session")[-1].read())["desktop"] is True

    deps.repo.rows[SID] = replace(_row("stopped", sid=SID), relay_generation=1, desktop=True)
    r = client.post(
        f"/api/debug/coder/sessions/{SID}/start", json={"desktop": False}, headers=_auth(key)
    )
    assert r.status_code == 202
    assert _poll(client, key, r.json()["job_id"])["result"]["desktop"] is False
    bad = client.post(
        f"/api/debug/coder/sessions/{SID}/start", json={"desktop": 1, "x": 1}, headers=_auth(key)
    )
    assert bad.status_code == 422
