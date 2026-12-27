"""The chat's reminder-strip routes, with the repo faked (its RLS is
`test_chat_reminders_rls`)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.remindertools import Reminder
from jbrain.db.session import SessionContext
from tests.unit.test_agent_api import (  # noqa: F401
    FakeAgentSessions,
    FakeAuthRepo,
    FakeTranscript,
    chat_attachments,
    chat_blobs,
    client,
    login,
    repo,
    runlog,
    sessions_store,
    transcript,
)

SID = "6f1c1f9e-0000-4000-8000-000000000001"
RID = "6f1c1f9e-0000-4000-8000-0000000000aa"
FIRE = datetime(2026, 12, 19, 21, 33, tzinfo=UTC)


class FakeReminderRepo:
    def __init__(self) -> None:
        self.rows = {
            RID: Reminder(
                id=RID,
                session_id=SID,
                message="Check the oven",
                fire_at=FIRE,
                created_at=FIRE - timedelta(minutes=2),
            )
        }
        self.calls: list[tuple[str, Any]] = []

    async def session_context(self, ctx: SessionContext, session_id: str):  # type: ignore[no-untyped-def]
        return None if session_id != SID else (ctx, "general")

    async def pending(self, ctx: SessionContext, session_id: str) -> list[Reminder]:
        return [r for r in self.rows.values() if r.session_id == session_id]

    async def summary(self, ctx: SessionContext) -> dict[str, tuple[int, datetime]]:
        out: dict[str, tuple[int, datetime]] = {}
        for r in self.rows.values():
            n, at = out.get(r.session_id, (0, r.fire_at))
            out[r.session_id] = (n + 1, min(at, r.fire_at))
        return out

    async def reschedule(  # type: ignore[no-untyped-def]
        self, ctx, session_id, reminder_id, *, fire_at, now
    ):
        self.calls.append(("reschedule", fire_at))
        cur = self.rows.get(reminder_id)
        if cur is None:
            return None
        if fire_at <= now:
            raise ValueError("pick a time later than now")
        moved = replace(cur, fire_at=fire_at)
        self.rows[reminder_id] = moved
        return moved

    async def cancel(self, ctx: SessionContext, session_id: str, reminder_id: str) -> bool:
        self.calls.append(("cancel", reminder_id))
        return self.rows.pop(reminder_id, None) is not None

    async def snooze(  # type: ignore[no-untyped-def]
        self, ctx, session_id, reminder_id, *, minutes, now
    ):
        self.calls.append(("snooze", minutes))
        cur = self.rows.get(reminder_id)
        if cur is None:
            return None
        if minutes == 60 and cur.message == "far":
            raise ValueError("a reminder can be at most 30 days ahead")
        moved = replace(cur, fire_at=max(cur.fire_at, now) + timedelta(minutes=minutes))
        self.rows[reminder_id] = moved
        return moved


@pytest.fixture
def reminders(client: TestClient) -> FakeReminderRepo:  # noqa: F811
    fake = FakeReminderRepo()
    client.app.state.reminders = fake  # type: ignore[attr-defined]
    return fake


def _base() -> str:
    return f"/api/sessions/{SID}/reminders"


def test_reminder_routes_require_the_owner(
    client: TestClient,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    assert client.get(_base()).status_code == 401
    assert client.post(f"{_base()}/{RID}/snooze").status_code == 401
    assert client.delete(f"{_base()}/{RID}").status_code == 401
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert client.patch(f"{_base()}/{RID}", json={"fire_at": later}).status_code == 401
    assert reminders.calls == []


def test_lists_a_chats_pending_reminders(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    got = client.get(_base())
    assert got.status_code == 200
    [row] = got.json()
    assert row["id"] == RID
    assert row["message"] == "Check the oven"
    assert row["notified"] is False
    assert datetime.fromisoformat(row["fire_at"]) == FIRE


def test_the_chats_list_carries_each_chats_timer_count_and_soonest(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    timed = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]
    quiet = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]
    later = FIRE + timedelta(hours=1)
    reminders.rows = {
        "a": Reminder(id="a", session_id=timed, message="hourly", fire_at=later),
        "b": Reminder(id="b", session_id=timed, message="hourly", fire_at=FIRE),
    }
    rows = {s["id"]: s for s in client.get("/api/sessions").json()}
    assert rows[timed]["reminder_count"] == 2
    assert datetime.fromisoformat(rows[timed]["next_reminder_at"]) == FIRE
    assert rows[quiet]["reminder_count"] == 0
    assert rows[quiet]["next_reminder_at"] is None


def test_the_chats_list_carries_a_watch_pill_only_for_a_chat_with_an_open_watch(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    from jbrain.agent.watches import Listed, Watch

    login(client, repo)
    watched = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]
    quiet = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]
    now = datetime.now(UTC)
    watch = Watch(
        id="w-1",
        session_id=watched,
        widget_id="wid-1",
        every_seconds=300,
        expires_at=now + timedelta(hours=1),
        fire_at=now,
        created_at=now,
        approved_at=now,
    )

    class Watches:
        async def listed(self, ctx, *, now, ended_since=None, limit=50):  # type: ignore[no-untyped-def]
            return [Listed(watch, "ISS", "jerv", "wheres-the-iss", "general")]

    client.app.state.watches = Watches()  # type: ignore[attr-defined]
    rows = {s["id"]: s for s in client.get("/api/sessions").json()}
    assert rows[watched]["watch_pill"] == {
        "count": 1,
        "state": "watching",
        "started_at": now.isoformat(),
        "expires_at": watch.expires_at.isoformat(),
    }
    assert rows[quiet]["watch_pill"] is None


def test_an_unknown_or_malformed_chat_is_not_found(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    assert client.get("/api/sessions/not-a-uuid/reminders").status_code == 404
    other = "6f1c1f9e-0000-4000-8000-0000000000ff"
    assert client.get(f"/api/sessions/{other}/reminders").status_code == 404
    assert client.delete(f"{_base()}/not-a-uuid").status_code == 404
    later = {"fire_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()}
    assert client.patch(f"/api/sessions/{other}/reminders/{RID}", json=later).status_code == 404
    assert client.patch(f"{_base()}/not-a-uuid", json=later).status_code == 404
    assert reminders.calls == []


def test_snooze_moves_it_later(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    got = client.post(f"{_base()}/{RID}/snooze")
    assert got.status_code == 200
    assert reminders.calls == [("snooze", 5)]
    assert datetime.fromisoformat(got.json()["fire_at"]) >= FIRE + timedelta(minutes=5)
    assert client.post(f"{_base()}/{RID}/snooze", json={"minutes": 61}).status_code == 422
    assert client.post(f"{_base()}/{RID}/snooze", json={"minutes": 0}).status_code == 422


def test_the_edit_sheet_sets_a_new_time(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    later = datetime.now(UTC) + timedelta(hours=2)
    got = client.patch(f"{_base()}/{RID}", json={"fire_at": later.isoformat()})
    assert got.status_code == 200
    assert datetime.fromisoformat(got.json()["fire_at"]) == later
    past = datetime.now(UTC) - timedelta(minutes=1)
    assert client.patch(f"{_base()}/{RID}", json={"fire_at": past.isoformat()}).status_code == 409
    # A time with no offset is ambiguous, so it is refused before the repo sees it.
    naive = client.patch(f"{_base()}/{RID}", json={"fire_at": "2026-12-20T15:00:00"})
    assert naive.status_code == 422
    gone = "6f1c1f9e-0000-4000-8000-0000000000bb"
    assert client.patch(f"{_base()}/{gone}", json={"fire_at": later.isoformat()}).status_code == 404
    assert [c[0] for c in reminders.calls] == ["reschedule"] * 3


def test_snooze_past_the_limit_or_of_a_gone_reminder(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    reminders.rows[RID] = replace(reminders.rows[RID], message="far")
    assert client.post(f"{_base()}/{RID}/snooze", json={"minutes": 60}).status_code == 409
    gone = "6f1c1f9e-0000-4000-8000-0000000000bb"
    assert client.post(f"{_base()}/{gone}/snooze").status_code == 404


def test_cancel_takes_it_back_once(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    assert client.delete(f"{_base()}/{RID}").status_code == 204
    assert client.delete(f"{_base()}/{RID}").status_code == 404
    assert client.get(_base()).json() == []


def test_the_chats_list_counts_a_chats_reminders(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
) -> None:
    login(client, repo)
    some = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]
    none = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]
    reminders.rows = {"a": Reminder(id="a", session_id=some, message="oven", fire_at=FIRE)}
    rows = {s["id"]: s for s in client.get("/api/sessions").json()}
    assert rows[some]["reminder_count"] == 1
    assert datetime.fromisoformat(rows[some]["next_reminder_at"]) == FIRE
    assert rows[none]["reminder_count"] == 0
    assert rows[none]["next_reminder_at"] is None


def test_moving_or_stopping_one_by_hand_tells_jerv(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    reminders: FakeReminderRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login(client, repo)
    changes: list[Any] = []
    runner = client.app.state.reminder_runner  # type: ignore[attr-defined]
    monkeypatch.setattr(runner, "owner_changed", changes.append)
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert client.patch(f"{_base()}/{RID}", json={"fire_at": later}).status_code == 200
    assert client.delete(f"{_base()}/{RID}").status_code == 204
    # A miss tells nobody.
    assert client.delete(f"{_base()}/{RID}").status_code == 404
    assert [(c.action, c.message, c.session_id) for c in changes] == [
        ("moved", "Check the oven", SID),
        ("stopped", "Check the oven", SID),
    ]
    assert changes[1].left == 1
