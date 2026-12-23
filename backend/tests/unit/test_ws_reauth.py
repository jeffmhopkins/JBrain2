"""Long-lived WebSockets re-check their session (security plan S3.1, F10).

The terminals (jlaunch's here, the Coder pty in test_coder_pty.py) authenticate on the handshake
and then re-resolve the same session token on a tick; a revoked or lapsed session closes
the socket 4401. The tick is shortened per app here (`ws_reauth_interval_s`) so a test
waits milliseconds, not the production 30 s.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import jlaunch_terminal
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_COOKIE = "jbrain_session"
_TICK = 0.05


class _EchoUpstream:
    """The control server's PTY socket, echoing every frame back."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes | str] = asyncio.Queue()
        self.closed = False

    async def send(self, data: bytes | str) -> None:
        await self.queue.put(data)

    def __aiter__(self) -> "_EchoUpstream":
        return self

    async def __anext__(self) -> bytes | str:
        return await self.queue.get()


class _FakeConnect:
    def __init__(self) -> None:
        self.upstreams: list[_EchoUpstream] = []

    def __call__(self, *_: Any, **__: Any) -> Any:
        @asynccontextmanager
        async def cm() -> AsyncIterator[_EchoUpstream]:
            upstream = _EchoUpstream()
            self.upstreams.append(upstream)
            try:
                yield upstream
            finally:
                upstream.closed = True

        return cm()


def _app(**overrides: Any) -> FastAPI:
    return create_app(
        Settings(secure_cookies=False, database_url=_DB, session_cookie=_COOKIE, **overrides)
    )


def _owner_token(repo: FakeAuthRepo) -> str:
    key = asyncio.run(auth_service.rotate_owner_key(repo))
    return asyncio.run(auth_service.login(repo, key, "pwa"))


def _revoke_principal(repo: FakeAuthRepo, principal_id: str) -> None:
    for p in repo.principals:
        if p.id == principal_id:
            p.revoked = True


def _closed_with(ws: Any) -> int | None:
    message = ws.receive()
    assert message["type"] == "websocket.close", message
    return message.get("code")


# --- jlaunch terminal ----------------------------------------------------------------


@pytest.fixture
def jlaunch(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[FastAPI, TestClient, FakeAuthRepo]]:
    monkeypatch.setattr(jlaunch_terminal.websockets, "connect", _FakeConnect())
    app = _app(jlaunch_url="http://jlaunch:9101", jlaunch_token="t")
    repo = FakeAuthRepo()
    with TestClient(app) as client:
        app.state.auth_repo = repo
        app.state.ws_reauth_interval_s = _TICK
        yield app, client, repo


def test_the_jlaunch_terminal_closes_on_logout_and_survives_ticks(
    jlaunch: tuple[FastAPI, TestClient, FakeAuthRepo],
) -> None:
    _, client, repo = jlaunch
    token = _owner_token(repo)
    client.cookies.set(_COOKIE, token)
    with client.websocket_connect("/api/jlaunch/jobs/job1/terminal") as ws:
        time.sleep(_TICK * 4)
        ws.send_text("hi")
        assert ws.receive_text() == "hi"
        asyncio.run(auth_service.logout(repo, token))
        assert _closed_with(ws) == 4401


# --- a re-check that cannot be made ---------------------------------------------------


class _FlakyRepo(FakeAuthRepo):
    """Re-checks (`touch=False`) raise while `fail_rechecks` is positive; the handshake's
    own lookup is never affected."""

    fail_rechecks = 0

    async def find_principal_by_session_token_hash(
        self, token_hash: str, *, device_key: str | None = None, touch: bool = True
    ) -> Any:
        if not touch and self.fail_rechecks > 0:
            self.fail_rechecks -= 1
            raise ConnectionError("pool timeout")
        return await super().find_principal_by_session_token_hash(
            token_hash, device_key=device_key, touch=touch
        )


def _flaky_owner_terminal(app: FastAPI, client: TestClient, fails: int) -> _FlakyRepo:
    repo = _FlakyRepo()
    app.state.auth_repo = repo
    client.cookies.set(_COOKIE, _owner_token(repo))
    repo.fail_rechecks = fails
    return repo


def test_a_transient_check_failure_keeps_the_terminal_open(
    jlaunch: tuple[FastAPI, TestClient, FakeAuthRepo],
) -> None:
    app, client, _ = jlaunch
    repo = _flaky_owner_terminal(app, client, fails=2)
    with client.websocket_connect("/api/jlaunch/jobs/job1/terminal") as ws:
        time.sleep(_TICK * 6)
        assert repo.fail_rechecks == 0  # both failures were spent, and retried past
        ws.send_text("still here")
        assert ws.receive_text() == "still here"


def test_persistent_check_failures_close_1011_not_4401(
    jlaunch: tuple[FastAPI, TestClient, FakeAuthRepo],
) -> None:
    app, client, _ = jlaunch
    _flaky_owner_terminal(app, client, fails=10**6)
    with client.websocket_connect("/api/jlaunch/jobs/job1/terminal") as ws:
        assert _closed_with(ws) == 1011


def test_a_revoke_after_a_failed_check_still_closes_4401(
    jlaunch: tuple[FastAPI, TestClient, FakeAuthRepo],
) -> None:
    app, client, _ = jlaunch
    repo = _flaky_owner_terminal(app, client, fails=1)
    with client.websocket_connect("/api/jlaunch/jobs/job1/terminal") as ws:
        time.sleep(_TICK * 3)
        _revoke_principal(repo, repo.principals[0].id)
        assert _closed_with(ws) == 4401


def test_a_recheck_does_not_stamp_last_seen(
    jlaunch: tuple[FastAPI, TestClient, FakeAuthRepo],
) -> None:
    _, client, repo = jlaunch
    client.cookies.set(_COOKIE, _owner_token(repo))
    with client.websocket_connect("/api/jlaunch/jobs/job1/terminal") as ws:
        ws.send_text("x")
        assert ws.receive_text() == "x"
        before = repo.touches
        time.sleep(_TICK * 4)
        assert repo.touches == before


# --- the bridge itself ---------------------------------------------------------------


class _Blocking:
    """A browser and an upstream that never produce a frame, recording cancellation."""

    def __init__(self) -> None:
        self.cancelled: list[str] = []

    async def _forever(self, who: str) -> Any:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.append(who)
            raise

    async def receive(self) -> Any:
        return await self._forever("browser")

    def __aiter__(self) -> "_Blocking":
        return self

    async def __anext__(self) -> Any:
        return await self._forever("upstream")


@pytest.mark.parametrize("module", [jlaunch_terminal])
def test_cancelling_the_bridge_cancels_both_pumps(module: Any) -> None:
    async def scenario() -> list[str]:
        ends = _Blocking()
        bridge = asyncio.ensure_future(module._bridge(ends, ends))
        await asyncio.sleep(0.01)
        bridge.cancel()
        with pytest.raises(asyncio.CancelledError):
            await bridge
        return ends.cancelled

    assert sorted(asyncio.run(scenario())) == ["browser", "upstream"]
