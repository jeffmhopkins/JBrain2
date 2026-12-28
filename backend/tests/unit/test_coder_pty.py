"""The Coder terminal bridge (CODER_SESSIONS_PLAN §5 C2). A security path: unlike jcode's, the
upstream is opened with a 1 MiB `max_size` and a bounded `max_queue`, a browser frame over
1 MiB closes the socket (1009), at most 4 terminals are open per session (4429), only the
owner reaches it, only a running session's gateway on `coder_core` is dialed, and the relay
secret is re-derived from the row's current generation. Fakes for the upstream and auth."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jbrain.auth.service import PrincipalInfo
from jbrain.coder import pty_bridge
from jbrain.coder.secrets import relay_secret
from tests.unit.test_coder_sessions import GW_IP, KEY, OWNER, FakeRepo, _row, make_deps

SID = "abcdefghijk"


class Browser:
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = messages
        self.sent: list[Any] = []

    async def receive(self) -> dict[str, Any]:
        if not self.messages:
            await asyncio.Event().wait()
        return self.messages.pop(0)

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)

    async def send_text(self, data: str) -> None:
        self.sent.append(data)


class Upstream:
    def __init__(self, out: list[Any] | None = None, hang: bool = False) -> None:
        self.out = out or []
        self.hang = hang
        self.got: list[Any] = []

    async def send(self, data: Any) -> None:
        self.got.append(data)

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iter()

    async def _iter(self) -> AsyncIterator[Any]:
        for item in self.out:
            yield item
        if self.hang:
            await asyncio.Event().wait()


async def test_frames_pass_both_ways_and_input_counts_as_activity() -> None:
    touched: list[int] = []

    async def on_input() -> None:
        touched.append(1)

    browser = Browser(
        [
            {"type": "websocket.receive", "bytes": b"ls\r"},
            {"type": "websocket.receive", "text": '{"cols":80,"rows":24}'},
            {"type": "websocket.receive"},
            {"type": "websocket.disconnect"},
        ]
    )
    up = Upstream([b"out", "txt"], hang=True)
    await pty_bridge.bridge(browser, up, on_input)
    assert up.got == [b"ls\r", '{"cols":80,"rows":24}'] and len(touched) == 2
    assert browser.sent == [b"out", "txt"]


async def test_a_browser_frame_over_1_mib_is_refused() -> None:
    up = Upstream(hang=True)
    big = {"type": "websocket.receive", "bytes": b"x" * (pty_bridge.MAX_FRAME + 1)}
    with pytest.raises(pty_bridge.FrameTooLarge):
        await pty_bridge.bridge(Browser([big]), up)
    assert up.got == []


async def test_a_text_frame_is_measured_in_bytes_not_characters() -> None:
    # 4 bytes per character: under the cap in characters, four times over it in bytes.
    wide = "\U0001f600" * (pty_bridge.MAX_FRAME // 2)
    up = Upstream(hang=True)
    with pytest.raises(pty_bridge.FrameTooLarge):
        await pty_bridge.bridge(Browser([{"type": "websocket.receive", "text": wide}]), up)
    assert up.got == []


async def test_the_upstream_ending_ends_the_bridge() -> None:
    browser = Browser([])
    await pty_bridge.bridge(browser, Upstream([b"bye"]))
    assert browser.sent == [b"bye"]


# --- the route --------------------------------------------------------------------------------


class Connect:
    def __init__(self, behaviour: str = "ok") -> None:
        self.behaviour = behaviour
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, **kw: Any) -> Any:
        self.calls.append((url, kw))
        outer = self

        @contextlib.asynccontextmanager
        async def ctx() -> AsyncIterator[Upstream]:
            if outer.behaviour == "fail":
                raise OSError("refused")
            yield Upstream([b"hello"])

        return ctx()


def _app(
    monkeypatch: pytest.MonkeyPatch,
    *,
    repo: FakeRepo | None = None,
    kind: str = "owner",
    connect: Connect | None = None,
    origin_ok: bool = True,
    wired: bool = True,
) -> tuple[FastAPI, Any]:
    app = FastAPI()
    app.include_router(pty_bridge.router, prefix="/api")
    app.state.settings = SimpleNamespace()
    app.state.auth_repo = object()
    deps = make_deps(repo=repo or FakeRepo([replace(_row("running"), gateway_ip=GW_IP)]))
    if wired:
        app.state.coder_deps = deps

    async def authenticate(
        repo: Any, token: Any, *, device: Any, internet: bool
    ) -> PrincipalInfo | None:
        return PrincipalInfo(id=OWNER, kind=kind, label="x") if kind else None

    async def until_revoked(ws: Any, auth: Any, work: Any) -> None:
        await work

    monkeypatch.setattr(pty_bridge, "origin_allowed", lambda ws: origin_ok)
    monkeypatch.setattr(pty_bridge.service, "authenticate", authenticate)
    monkeypatch.setattr(pty_bridge, "session_token", lambda ws, s: "t")
    monkeypatch.setattr(pty_bridge, "device_key", lambda ws: None)
    monkeypatch.setattr(pty_bridge, "SocketAuth", lambda ws, p: None)
    monkeypatch.setattr(pty_bridge, "run_until_revoked", until_revoked)
    monkeypatch.setattr(pty_bridge.websockets, "connect", connect or Connect())
    return app, deps


def _close_code(app: FastAPI, sid: str = SID) -> int:
    with (
        pytest.raises(WebSocketDisconnect) as info,
        TestClient(app).websocket_connect(f"/api/coder/sessions/{sid}/pty") as ws,
    ):
        ws.receive_bytes()
        ws.receive_bytes()
    return info.value.code


def test_the_bridge_dials_the_gateway_with_the_current_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect = Connect()
    row = replace(_row("running"), gateway_ip=GW_IP, relay_generation=3)
    app, deps = _app(monkeypatch, connect=connect, repo=FakeRepo([row]))
    with TestClient(app).websocket_connect(f"/api/coder/sessions/{SID}/pty") as ws:
        assert ws.receive_bytes() == b"hello"
    url, kw = connect.calls[0]
    assert url == f"ws://{GW_IP}:8090/pty"
    assert kw["additional_headers"] == {"X-Coder-Relay": relay_secret(KEY, SID, 3)}
    assert kw["max_size"] == 1024 * 1024 and kw["max_queue"] == pty_bridge.MAX_QUEUE
    assert deps.repo.touched == [SID] and deps.registry.pty_open == {}


async def test_the_first_touch_lands_on_a_freshly_booted_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeRepo([_row("running")])
    deps = make_deps(repo=repo)
    monkeypatch.setattr(pty_bridge.time, "monotonic", lambda: 1.0)
    toucher = pty_bridge.Toucher(deps, OWNER, SID)
    await toucher()
    await toucher()
    assert repo.touched == [SID]


def test_an_upstream_failure_closes_1011(monkeypatch: pytest.MonkeyPatch) -> None:
    app, deps = _app(monkeypatch, connect=Connect("fail"))
    assert _close_code(app) == 1011
    assert deps.registry.pty_open == {}


def test_an_oversized_browser_frame_closes_1009(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Hang(Connect):
        def __call__(self, url: str, **kw: Any) -> Any:
            @contextlib.asynccontextmanager
            async def ctx() -> AsyncIterator[Upstream]:
                yield Upstream(hang=True)

            return ctx()

    app, _ = _app(monkeypatch, connect=_Hang())
    with (
        pytest.raises(WebSocketDisconnect) as info,
        TestClient(app).websocket_connect(f"/api/coder/sessions/{SID}/pty") as ws,
    ):
        ws.send_bytes(b"x" * (pty_bridge.MAX_FRAME + 1))
        ws.receive_bytes()
    assert info.value.code == 1009


def test_refusals_close_before_any_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = Connect()
    app, _ = _app(monkeypatch, connect=connect, origin_ok=False)
    assert _close_code(app) == 4403
    app, _ = _app(monkeypatch, connect=connect, kind="")
    assert _close_code(app) == 4401
    app, _ = _app(monkeypatch, connect=connect, kind="capability_token")
    assert _close_code(app) == 4401
    app, _ = _app(monkeypatch, connect=connect, wired=False)
    assert _close_code(app) == 4404
    app, _ = _app(monkeypatch, connect=connect)
    assert _close_code(app, "BAD") == 4404
    assert _close_code(app, "zzzzzzzzzzz") == 4404
    app, _ = _app(monkeypatch, connect=connect, repo=FakeRepo([_row("stopped")]))
    assert _close_code(app) == 4404
    off_core = replace(_row("running"), gateway_ip="192.168.1.10")
    app, _ = _app(monkeypatch, connect=connect, repo=FakeRepo([off_core]))
    assert _close_code(app) == 4404
    assert connect.calls == []


def test_a_fifth_terminal_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = Connect()
    app, deps = _app(monkeypatch, connect=connect)
    deps.registry.pty_open[SID] = pty_bridge.MAX_PTYS
    assert _close_code(app) == 4429 and connect.calls == []
    # One below the cap opens, and the count returns to where it was.
    deps.registry.pty_open[SID] = pty_bridge.MAX_PTYS - 1
    with TestClient(app).websocket_connect(f"/api/coder/sessions/{SID}/pty") as ws:
        assert ws.receive_bytes() == b"hello"
    assert deps.registry.pty_open[SID] == pty_bridge.MAX_PTYS - 1


async def test_activity_is_written_at_most_every_few_minutes() -> None:
    repo = FakeRepo([_row("running")])
    toucher = pty_bridge.Toucher(make_deps(repo=repo), OWNER, SID)
    await toucher()
    await toucher()
    assert repo.touched == [SID]

    class Broken(FakeRepo):
        async def touch(self, ctx: Any, sid: str) -> None:
            raise RuntimeError("db down")

    await pty_bridge.Toucher(make_deps(repo=Broken()), OWNER, SID)()
