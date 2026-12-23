"""The stream and ack routes (api/notifications.py): where a reconnect resumes, and that only
an enrolled phone keeps a cursor."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import notifications
from jbrain.api.deps import current_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.notify import Notification, NotifyBus
from jbrain.owner_tunnel.guard import STATE_KEY


class _Device:
    id = "dev-1"


class _Outbox:
    def __init__(self) -> None:
        self.asked: list[int] = []
        self.acks: list[tuple[str, int]] = []

    async def cursor(self, device_id: str) -> int:
        return 5

    async def since(self, after: int) -> list[Notification]:
        self.asked.append(after)
        return [Notification(kind="task_run", title="caught up", body="", seq=after + 1)]

    async def ack(self, device_id: str, seq: int) -> int:
        self.acks.append((device_id, seq))
        return seq


def _app(*, device: bool, outbox: Any = None, kind: str | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(notifications.router, prefix="/api")
    app.state.notify_bus = NotifyBus()
    app.state.notify_outbox = outbox
    who = PrincipalInfo(id="p1", kind=kind or "owner", label="p")
    if kind is None:
        app.dependency_overrides[owner_only] = lambda: who
    else:
        app.dependency_overrides[current_principal] = lambda: who
    if device:

        @app.middleware("http")
        async def _phone(request, call_next):  # type: ignore[no-untyped-def]
            request.scope.setdefault("state", {})[STATE_KEY] = _Device()
            return await call_next(request)

    return TestClient(app)


@pytest.fixture(autouse=True)
def _finite_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """The live loop never ends under TestClient; the routes' job is choosing the replay."""

    async def once(bus, is_disconnected, *, replay=None, **_):  # type: ignore[no-untyped-def]
        for note in await replay() if replay else []:
            yield notifications.sse_event(note)

    monkeypatch.setattr(notifications, "stream_notifications", once)


def _first_event(client: TestClient, url: str, **kw: Any) -> str:
    r = client.get(url, **kw)
    assert r.status_code == 200
    return next(line for line in r.text.splitlines() if line.startswith("data:"))


def test_a_phone_resumes_from_its_cursor() -> None:
    box = _Outbox()
    line = _first_event(_app(device=True, outbox=box), "/api/notifications/stream")
    assert box.asked == [5]
    assert "caught up" in line


def test_after_and_last_event_id_name_the_resume_point() -> None:
    box = _Outbox()
    client = _app(device=True, outbox=box)
    _first_event(client, "/api/notifications/stream?after=9")
    _first_event(client, "/api/notifications/stream", headers={"Last-Event-ID": "12"})
    assert box.asked == [9, 12]


def test_ack_moves_the_phones_cursor() -> None:
    box = _Outbox()
    r = _app(device=True, outbox=box).post("/api/notifications/ack", json={"seq": 30})
    assert r.status_code == 200
    assert r.json() == {"acked_seq": 30}
    assert box.acks == [("dev-1", 30)]


def test_ack_without_an_enrolled_phone_is_refused() -> None:
    r = _app(device=False, outbox=_Outbox()).post("/api/notifications/ack", json={"seq": 1})
    assert r.status_code == 409


def test_ack_without_a_store_is_refused() -> None:
    r = _app(device=True, outbox=None).post("/api/notifications/ack", json={"seq": 1})
    assert r.status_code == 503


def test_only_the_owner_streams_or_acks() -> None:
    client = _app(device=True, outbox=_Outbox(), kind="device")
    assert client.get("/api/notifications/stream").status_code == 403
    assert client.post("/api/notifications/ack", json={"seq": 1}).status_code == 403


def test_a_browser_with_no_resume_point_gets_live_events_only() -> None:
    box = _Outbox()
    r = _app(device=False, outbox=box).get("/api/notifications/stream")
    assert r.status_code == 200
    assert box.asked == []


def test_a_test_notification_goes_down_the_real_path_and_says_who_listens() -> None:
    client = _app(device=False)
    bus: NotifyBus = client.app.state.notify_bus  # type: ignore[attr-defined]
    seen: list[Notification] = []
    bus.publish_live = seen.append  # type: ignore[method-assign]
    r = client.post("/api/notifications/test")
    assert r.status_code == 200
    assert r.json() == {"channel": "replies", "listening": 0}
    q = bus.subscribe()
    r = client.post("/api/notifications/test", json={"channel": "needs_you"})
    assert r.json() == {"channel": "needs_you", "listening": 1}
    bus.unsubscribe(q)
    assert [(n.kind, n.channel) for n in seen] == [("test", "replies"), ("test", "needs_you")]
    # The phone's own alarm channel is never the box's to ring, and nothing made up is.
    assert client.post("/api/notifications/test", json={"channel": "alarms"}).status_code == 422
    assert client.post("/api/notifications/test", json={"channel": "x"}).status_code == 422


def test_only_the_owner_sends_a_test() -> None:
    client = _app(device=False, kind="device")
    assert client.post("/api/notifications/test").status_code == 403


class _Store:
    def __init__(self) -> None:
        self.replies = True

    async def notify_replies(self, ctx: Any) -> bool:
        return self.replies

    async def set_notify_replies(self, ctx: Any, on: bool) -> None:
        self.replies = on


def test_the_answer_notifications_switch() -> None:
    from jbrain.api.settings import get_settings_store

    client = _app(device=False)
    store = _Store()
    client.app.dependency_overrides[get_settings_store] = lambda: store  # type: ignore[attr-defined]
    assert client.get("/api/notifications/settings").json() == {"replies": True}
    r = client.put("/api/notifications/settings", json={"replies": False})
    assert r.json() == {"replies": False} and store.replies is False
    stranger = _app(device=False, kind="device")
    assert stranger.get("/api/notifications/settings").status_code == 403
    assert stranger.put("/api/notifications/settings", json={"replies": True}).status_code == 403
