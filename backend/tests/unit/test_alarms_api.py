"""The owner's alarm routes (api/alarms.py): validation, the sync shape, owner-only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.alarms.repo import Alarm, NotForTimers, TooMany
from jbrain.api import alarms
from jbrain.api.deps import current_principal, owner_only
from jbrain.auth.service import PrincipalInfo

AID = "3f2a9c1e-0000-4000-8000-000000000001"
TIMER_ID = "3f2a9c1e-0000-4000-8000-000000000002"
NOW = datetime(2026, 12, 22, 23, 0, tzinfo=UTC)
ROW = Alarm(
    id=AID,
    kind="alarm",
    label="Work",
    minute=390,
    days=31,
    zone="America/New_York",
    duration_s=None,
    fire_at=None,
    ring_at=None,
    sound="beacon",
    snooze_min=10,
    enabled=True,
    session_id=None,
    last_event=None,
    last_event_at=None,
    version=4,
    deleted_at=None,
    updated_at=NOW,
)


class _Repo:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.full = False

    async def live(self, ctx: Any) -> list[Alarm]:
        return [ROW]

    async def create_alarm(self, ctx: Any, **kw: Any) -> Alarm:
        if self.full:
            raise TooMany
        self.calls.append(("alarm", kw))
        return ROW

    async def create_timer(self, ctx: Any, **kw: Any) -> Alarm:
        self.calls.append(("timer", kw))
        return replace(ROW, kind="timer", minute=None, duration_s=kw["seconds"], fire_at=NOW)

    async def changes(self, ctx: Any, after: int) -> tuple[list[Alarm], int, int]:
        self.calls.append(("changes", after))
        return [ROW, replace(ROW, id="x", version=5, deleted_at=NOW)], 5, 5

    async def update(self, ctx: Any, alarm_id: str, **kw: Any) -> Alarm | None:
        self.calls.append(("update", kw))
        if alarm_id == TIMER_ID:
            raise NotForTimers
        return ROW if alarm_id == AID else None

    async def delete(self, ctx: Any, alarm_id: str) -> bool:
        return alarm_id == AID

    async def record_event(self, ctx: Any, alarm_id: str, event: str, at: datetime) -> Alarm:
        self.calls.append(("event", (event, at)))
        return replace(ROW, last_event=event, last_event_at=at)  # type: ignore[arg-type]


def _app(repo: _Repo, kind: str | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(alarms.router, prefix="/api")
    app.state.alarm_repo = repo
    who = PrincipalInfo(id="p1", kind=kind or "owner", label="p")
    if kind is None:
        app.dependency_overrides[owner_only] = lambda: who
    else:
        app.dependency_overrides[current_principal] = lambda: who
    return TestClient(app)


def test_list_shows_when_each_next_rings() -> None:
    r = _app(_Repo()).get("/api/alarms")
    assert r.status_code == 200
    assert r.json()[0]["next_ring"] is not None and r.json()[0]["label"] == "Work"


def test_add_an_alarm_and_a_timer() -> None:
    repo = _Repo()
    client = _app(repo)
    r = client.post("/api/alarms", json={"minute": 390, "days": 31, "label": "Work"})
    assert r.status_code == 201
    assert repo.calls[0] == (
        "alarm",
        {
            "minute": 390,
            "days": 31,
            "zone": "America/New_York",
            "label": "Work",
            "sound": "beacon",
            "snooze_min": 10,
        },
    )
    assert client.post("/api/alarms/timers", json={"seconds": 720}).status_code == 201


def test_bad_input_is_refused() -> None:
    client = _app(_Repo())
    for body in (
        {"minute": 1440},
        {"minute": 1, "days": 128},
        {"minute": 1, "zone": "Mars/Base"},
        {"minute": 1, "sound": "siren"},
        {"minute": 1, "snooze_min": 0},
    ):
        assert client.post("/api/alarms", json=body).status_code == 422, body
    assert client.post("/api/alarms/timers", json={"seconds": 0}).status_code == 422
    assert client.patch(f"/api/alarms/{AID}", json={"zone": "Nowhere"}).status_code == 422


def test_full_is_a_conflict() -> None:
    repo = _Repo()
    repo.full = True
    assert _app(repo).post("/api/alarms", json={"minute": 1}).status_code == 409


def test_sync_carries_deletes_and_the_next_version() -> None:
    repo = _Repo()
    r = _app(repo).get("/api/alarms/sync?after=3")
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == body["head"] == 5 and [a["deleted"] for a in body["alarms"]] == [
        False,
        True,
    ]
    assert repo.calls == [("changes", 3)]


def test_change_delete_and_event() -> None:
    repo = _Repo()
    client = _app(repo)
    assert client.patch(f"/api/alarms/{AID}", json={"enabled": False}).status_code == 200
    assert repo.calls[-1] == ("update", {"enabled": False})
    assert client.patch("/api/alarms/not-a-uuid", json={"enabled": False}).status_code == 404
    assert client.patch(f"/api/alarms/{TIMER_ID}", json={"minute": 5}).status_code == 409
    other = "00000000-0000-4000-8000-000000000000"
    assert client.delete(f"/api/alarms/{other}").status_code == 404
    assert client.delete(f"/api/alarms/{AID}").status_code == 204
    r = client.post(
        f"/api/alarms/{AID}/events", json={"event": "snoozed", "at": "2026-12-23T11:30:00Z"}
    )
    assert r.status_code == 200 and r.json()["last_event"] == "snoozed"
    assert (
        client.post(f"/api/alarms/{AID}/events", json={"event": "nap", "at": "x"}).status_code
        == 422
    )
    naive = {"event": "rang", "at": "2026-12-23T11:30:00"}
    assert client.post(f"/api/alarms/{AID}/events", json=naive).status_code == 422


def test_only_the_owner() -> None:
    client = _app(_Repo(), kind="device")
    assert client.get("/api/alarms").status_code == 403
    assert client.get("/api/alarms/sync").status_code == 403
    assert client.post("/api/alarms", json={"minute": 1}).status_code == 403
