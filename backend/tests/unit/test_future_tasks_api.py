"""The chat's future-task routes (its cards and its Settings tab), with the repo faked. Its RLS
is tests/integration/test_future_tasks_pg.py; every non-owner cookie is refused route by route
in test_route_auth_matrix."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.futuretasktools import BookingRefused, ProposalExpired
from jbrain.agent.remindertools import Reminder
from jbrain.api.sessions import FutureTaskOut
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
TID = "6f1c1f9e-0000-4000-8000-0000000000bb"
NEXT = "6f1c1f9e-0000-4000-8000-0000000000cc"
NOW = datetime.now(UTC)
FIRE = NOW + timedelta(days=2)


def _task(**kw: Any) -> Reminder:
    base = Reminder(
        id=TID,
        session_id=SID,
        message="Check the refund",
        fire_at=FIRE,
        prompt="Open the order page for order 5521 and read the refund line.",
        kind="task",
        title="Check the refund",
    )
    return replace(base, **kw)


class FakeFutureTasks:
    def __init__(self) -> None:
        self.rows: list[Reminder] = [_task(proposed_at=NOW)]
        self.calls: list[tuple[str, Any]] = []
        self.refuse: BookingRefused | None = None

    async def chat(self, ctx: SessionContext, session_id: str):  # type: ignore[no-untyped-def]
        return None if session_id != SID else (ctx, "general", "yes")

    async def pending(self, ctx: SessionContext, session_id: str) -> list[Reminder]:
        return [r for r in self.rows if r.canceled_at is None and r.fired_at is None]

    async def booking(self, ctx: SessionContext, session_id: str, task_id: str) -> list[Reminder]:
        return [r for r in self.rows if task_id in (r.id, r.series_id)]

    async def approve(self, ctx, session_id, task_id, *, now, fire_at=None):  # type: ignore[no-untyped-def]
        self.calls.append(("approve", fire_at))
        if self.refuse is not None:
            raise self.refuse
        if task_id != TID or self.rows[0].canceled_at is not None:
            return None
        self.rows[0] = replace(self.rows[0], approved_at=now, fire_at=fire_at or FIRE)
        return self.rows[0]

    async def decline(self, ctx, session_id, task_id) -> bool:  # type: ignore[no-untyped-def]
        self.calls.append(("decline", task_id))
        row = self.rows[0]
        if task_id != TID or row.approved_at is not None or row.canceled_at is not None:
            return False
        self.rows[0] = replace(row, canceled_at=NOW)
        return True

    async def cancel(self, ctx, session_id, task_id) -> bool:  # type: ignore[no-untyped-def]
        self.calls.append(("cancel", task_id))
        for i, r in enumerate(self.rows):
            if r.id == task_id and r.canceled_at is None:
                self.rows[i] = replace(r, canceled_at=NOW)
                return True
        return False


@pytest.fixture
def tasks(client: TestClient) -> FakeFutureTasks:  # noqa: F811
    fake = FakeFutureTasks()
    client.app.state.future_tasks = fake  # type: ignore[attr-defined]
    return fake


def _base(task: str = TID) -> str:
    return f"/api/sessions/{SID}/future-tasks/{task}"


def test_the_future_task_routes_require_the_owner(
    client: TestClient,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    assert client.get(f"/api/sessions/{SID}/reminders?kind=task").status_code == 401
    assert client.get(_base()).status_code == 401
    assert client.post(f"{_base()}/approve").status_code == 401
    assert client.post(f"{_base()}/decline").status_code == 401
    assert client.delete(_base()).status_code == 401
    body = {"future_tasks_policy": "never"}
    assert client.patch(f"/api/sessions/{SID}", json=body).status_code == 401
    assert tasks.calls == []


def test_the_chats_list_of_future_tasks_rides_the_reminders_route(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    [row] = client.get(f"/api/sessions/{SID}/reminders?kind=task").json()
    assert row["kind"] == "task" and row["title"] == "Check the refund"
    assert row["note"].startswith("Open the order page") and row["awaiting_approval"] is True
    assert client.get(f"/api/sessions/{SID}/reminders?kind=nope").status_code == 422
    other = "6f1c1f9e-0000-4000-8000-000000000009"
    assert client.get(f"/api/sessions/{other}/reminders?kind=task").status_code == 404


def test_schedule_it_approves_and_the_card_reads_scheduled(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    assert client.get(_base()).json()["state"] == "asking"
    got = client.post(f"{_base()}/approve")
    assert got.status_code == 200 and got.json()["state"] == "scheduled"
    assert tasks.calls == [("approve", None)]
    assert client.get(_base()).json()["state"] == "scheduled"


def test_pick_another_time_passes_the_time_and_a_refusal_is_in_the_owners_words(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    later = (NOW + timedelta(days=5)).replace(microsecond=0)
    tasks.refuse = BookingRefused("jerv words (action list shows them)", "chat")
    refused = client.post(f"{_base()}/approve", json={"fire_at": later.isoformat()})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "This chat already holds 3 future tasks. Cancel one first."
    tasks.refuse = ProposalExpired("gone")
    assert client.post(f"{_base()}/approve").status_code == 410
    tasks.refuse = None
    got = client.post(f"{_base()}/approve", json={"fire_at": later.isoformat()})
    assert got.status_code == 200
    assert datetime.fromisoformat(got.json()["fire_at"]) == later
    # A time without its offset can't say whose 9:00 it is.
    naive = client.post(f"{_base()}/approve", json={"fire_at": "2027-01-05T09:00:00"})
    assert naive.status_code == 422


def test_dont_declines_once(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    got = client.post(f"{_base()}/decline")
    assert got.status_code == 200 and got.json()["state"] == "declined"
    assert client.post(f"{_base()}/decline").status_code == 404
    assert client.post(f"{_base(NEXT)}/approve").status_code == 404


def test_an_ask_the_lane_already_expired_is_gone_not_missing(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    past = NOW - timedelta(minutes=1)
    tasks.rows[0] = replace(tasks.rows[0], fire_at=past, canceled_at=NOW)
    got = client.post(f"{_base()}/approve")
    assert got.status_code == 410 and "Expired" in got.json()["detail"]
    # A declined ask is still not there to approve.
    tasks.rows[0] = replace(tasks.rows[0], fire_at=FIRE, canceled_at=NOW)
    assert client.post(f"{_base()}/approve").status_code == 404


def test_a_new_time_for_an_approved_task_is_a_conflict(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    tasks.refuse = BookingRefused("It is already scheduled.", "approved")
    later = (FIRE + timedelta(days=1)).isoformat()
    got = client.post(f"{_base()}/approve", json={"fire_at": later})
    assert got.status_code == 409 and "already scheduled" in got.json()["detail"]


def test_cancel_ends_whichever_run_of_a_series_is_open(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    series = {"series_id": TID, "every_minutes": 60, "repeat_count": 3}
    tasks.rows = [
        _task(**series, fired_at=NOW, outcome="done", finished_at=NOW),
        _task(id=NEXT, **series, repeat_index=1, fire_at=FIRE + timedelta(hours=1)),
    ]
    card = client.get(_base()).json()
    assert card["state"] == "scheduled" and card["runs_left"] == 2 and card["outcome"] == "done"
    assert client.delete(_base()).status_code == 204
    assert tasks.calls == [("cancel", NEXT)]
    assert client.get(_base()).json()["state"] == "canceled"
    assert client.delete(_base()).status_code == 404


def test_an_unknown_or_malformed_id_is_not_found(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
) -> None:
    login(client, repo)
    assert client.get(_base("nope")).status_code == 404
    assert client.get(_base(NEXT)).status_code == 404
    assert client.get("/api/sessions/nope/future-tasks/x").status_code == 404
    other = "6f1c1f9e-0000-4000-8000-000000000009"
    assert client.delete(f"/api/sessions/{other}/future-tasks/{TID}").status_code == 404


@pytest.mark.parametrize(
    ("row", "state"),
    [
        (_task(proposed_at=NOW - timedelta(days=3), fire_at=NOW - timedelta(hours=1)), "expired"),
        (
            _task(
                proposed_at=NOW,
                fire_at=NOW - timedelta(hours=1),
                canceled_at=NOW,
            ),
            "expired",
        ),
        (_task(proposed_at=NOW, canceled_at=NOW), "declined"),
        (_task(canceled_at=NOW), "canceled"),
        (_task(fired_at=NOW, finished_at=NOW, outcome="done"), "ran"),
        (_task(finished_at=NOW, outcome="missed"), "ran"),
        (_task(), "scheduled"),
    ],
)
def test_a_cards_state(row: Reminder, state: str) -> None:
    assert FutureTaskOut.of([row], NOW).state == state


def test_the_chats_two_future_task_controls_save_through_the_policy_patch(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    sessions_store: FakeAgentSessions,  # noqa: F811
) -> None:
    login(client, repo)
    sid = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]

    def flags() -> tuple[str, bool]:
        out = next(s for s in client.get("/api/sessions").json() if s["id"] == sid)
        return out["future_tasks_policy"], out["future_tasks_listed"]

    assert flags() == ("yes", True)
    body = {"future_tasks_policy": "ask"}
    assert client.patch(f"/api/sessions/{sid}", json=body).status_code == 204
    assert flags() == ("ask", True)
    body = {"future_tasks_listed": False}
    assert client.patch(f"/api/sessions/{sid}", json=body).status_code == 204
    assert flags() == ("ask", False)
    body = {"future_tasks_policy": "always"}
    assert client.patch(f"/api/sessions/{sid}", json=body).status_code == 422
    assert flags() == ("ask", False)


def test_the_card_hears_whether_its_chat_shows_on_tasks(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    tasks: FakeFutureTasks,
    sessions_store: FakeAgentSessions,  # noqa: F811
) -> None:
    login(client, repo)
    made = client.post("/api/sessions", json={"agent": "jerv"}).json()["id"]
    # The fake's ids aren't UUIDs; the card's routes take only one.
    sid = SID
    sessions_store._by_id[sid] = replace(sessions_store._by_id.pop(made), id=sid)
    card = f"/api/sessions/{sid}/future-tasks/{TID}"
    assert client.get(card).json()["listed"] is True
    body = {"future_tasks_listed": False}
    assert client.patch(f"/api/sessions/{sid}", json=body).status_code == 204
    assert client.get(card).json()["listed"] is False
    assert client.post(f"{card}/approve").json()["listed"] is False
