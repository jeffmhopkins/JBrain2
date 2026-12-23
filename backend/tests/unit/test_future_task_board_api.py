"""The Tasks page's future-task routes (`/api/future-tasks`), with the board faked. Its RLS and
its limits are tests/integration/test_future_task_board_pg.py; every non-owner cookie is refused
route by route in test_route_auth_matrix."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.future_task_board import Board, Chat
from jbrain.agent.futuretasktools import BookingRefused
from jbrain.agent.live_turn import _LiveTurn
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

NOW = datetime.now(UTC)
BLENDER = Chat("6f1c1f9e-0000-4000-8000-000000000001", "Refund for the blender", "jerv", True)
GARDEN = Chat("6f1c1f9e-0000-4000-8000-000000000002", "Garden plan", "jerv", True)
SHOES = Chat("6f1c1f9e-0000-4000-8000-000000000003", "Health check-ins", "jerv", True, "health")
HIDDEN = Chat("6f1c1f9e-0000-4000-8000-000000000004", "Quiet chat", "jerv", False)


def _id(n: int) -> str:
    return f"6f1c1f9e-0000-4000-8000-0000000000{n:02d}"


def _task(n: int, chat: Chat, **kw: Any) -> Reminder:
    base = Reminder(
        id=_id(n),
        session_id=chat.id,
        message=f"Task {n}",
        title=f"Task {n}",
        fire_at=NOW + timedelta(days=n),
        late_until=NOW + timedelta(days=n, hours=6),
        prompt="look at the order page",
        kind="task",
    )
    return replace(base, **kw)


class FakeBoard:
    def __init__(self) -> None:
        due = NOW - timedelta(minutes=4)
        series = _id(90)
        self.rows: list[tuple[Reminder, Chat]] = [
            (_task(1, BLENDER, fire_at=due, late_until=due + timedelta(hours=6)), BLENDER),
            (_task(2, GARDEN, fire_at=due, late_until=due + timedelta(hours=6)), GARDEN),
            (
                _task(
                    3,
                    SHOES,
                    fire_at=NOW - timedelta(days=1),
                    finished_at=NOW - timedelta(hours=12),
                    outcome="missed",
                ),
                SHOES,
            ),
            (_task(4, HIDDEN), HIDDEN),
            (
                _task(
                    5,
                    GARDEN,
                    series_id=series,
                    every_minutes=7 * 24 * 60,
                    repeat_count=4,
                    repeat_index=1,
                    repeat_anchor=NOW - timedelta(hours=2, days=7),
                    fire_at=NOW - timedelta(hours=2),
                    fired_at=NOW - timedelta(hours=2),
                    finished_at=NOW - timedelta(hours=2),
                    outcome="done",
                ),
                GARDEN,
            ),
            (_task(6, BLENDER, late_until=NOW + timedelta(days=6, minutes=10)), BLENDER),
        ]
        self.calls: list[tuple[str, Any]] = []
        self.refuse: BookingRefused | None = None

    async def board(self, ctx: SessionContext, *, now: datetime) -> Board:
        return Board(sorted(self.rows, key=lambda x: x[0].fire_at), 46)

    async def find(self, ctx: SessionContext, task_id: str) -> tuple[Reminder, Chat] | None:
        return next((x for x in self.rows if task_id in (x[0].id, x[0].series_id)), None)

    async def edit(self, ctx: SessionContext, task_id: str, *, now: datetime, **kw: Any):  # type: ignore[no-untyped-def]
        self.calls.append(("edit", kw))
        if self.refuse is not None:
            raise self.refuse
        found = await self.find(ctx, task_id)
        return found[0] if found else None

    async def run_now(self, ctx: SessionContext, task_id: str, *, now: datetime):  # type: ignore[no-untyped-def]
        self.calls.append(("run", task_id))
        if self.refuse is not None:
            raise self.refuse
        found = await self.find(ctx, task_id)
        return found[0] if found else None

    async def remove(self, ctx: SessionContext, task_id: str, *, now: datetime) -> bool:
        self.calls.append(("remove", task_id))
        if self.refuse is not None:
            raise self.refuse
        return await self.find(ctx, task_id) is not None

    async def chat(self, ctx: SessionContext, session_id: str):  # type: ignore[no-untyped-def]
        return (ctx, "general", "yes")

    async def approve(self, ctx, session_id, task_id, *, now, fire_at=None):  # type: ignore[no-untyped-def]
        self.calls.append(("approve", (session_id, fire_at)))
        found = await self.find(ctx, task_id)
        return found[0] if found else None

    async def decline(self, ctx, session_id, task_id) -> bool:  # type: ignore[no-untyped-def]
        self.calls.append(("decline", session_id))
        return True


@pytest.fixture
def board(client: TestClient) -> FakeBoard:  # noqa: F811
    fake = FakeBoard()
    client.app.state.future_task_board = fake  # type: ignore[attr-defined]
    return fake


def test_every_route_needs_the_owner(client: TestClient, board: FakeBoard) -> None:  # noqa: F811
    tid = _id(1)
    assert client.get("/api/future-tasks").status_code == 401
    assert client.get(f"/api/future-tasks/{tid}").status_code == 401
    assert client.patch(f"/api/future-tasks/{tid}", json={"title": "x"}).status_code == 401
    assert client.delete(f"/api/future-tasks/{tid}").status_code == 401
    assert client.post(f"/api/future-tasks/{tid}/run").status_code == 401
    assert client.post(f"/api/future-tasks/{tid}/approve").status_code == 401
    assert client.post(f"/api/future-tasks/{tid}/decline").status_code == 401
    assert board.calls == []


def test_upcoming_groups_by_chat_with_the_lane_states_and_the_budget(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    board: FakeBoard,
) -> None:
    login(client, repo)
    # The owner is typing in the blender chat, so its due task waits; the garden one is next.
    client.app.state.live_turns = {"run": _LiveTurn(session_id=BLENDER.id)}  # type: ignore[attr-defined]
    got = client.get("/api/future-tasks").json()
    assert (got["open"], got["max"], got["hidden"]) == (46, 50, 1)
    chats = [(c["title"], c["domain"], c["listed"]) for c in got["upcoming"]]
    # By each chat's soonest live run: the chat holding only yesterday's miss goes last.
    assert chats == [
        ("Refund for the blender", "general", True),
        ("Garden plan", "general", True),
        ("Quiet chat", "general", False),
        ("Health check-ins", "health", True),
    ]
    blender = got["upcoming"][0]["rows"]
    # The lane skips the busy chat, so its due task holds no place in the line.
    assert [(r["state"], r["place"]) for r in blender] == [("waiting", None), ("scheduled", None)]
    # A *Skip it* window reads as 0 hours.
    assert blender[1]["late_hours"] == 0
    assert got["upcoming"][1]["rows"][0]["state"] == "queued"
    assert got["upcoming"][1]["rows"][0]["place"] == 1
    assert got["upcoming"][3]["rows"][0]["state"] == "missed"
    [ran] = got["ran"]
    assert ran["state"] == "done" and ran["chat_title"] == "Garden plan"
    # A repeat that ran shows the runs left after it and when the next is due.
    assert (ran["runs_left"], ran["repeat_count"]) == (2, 4)
    assert datetime.fromisoformat(ran["next_at"]) > NOW


def test_a_live_run_due_later_still_tops_an_older_miss(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    board: FakeBoard,
) -> None:
    login(client, repo)
    # The garden chat's soonest row is an old failure, but its live run is days out.
    board.rows.append(
        (
            _task(
                7,
                GARDEN,
                fire_at=NOW - timedelta(days=3),
                finished_at=NOW - timedelta(days=2),
                outcome="failed",
            ),
            GARDEN,
        )
    )
    board.rows = [x for x in board.rows if x[0].id != _id(2)]
    board.rows.append((_task(8, GARDEN, fire_at=NOW + timedelta(days=9)), GARDEN))
    got = client.get("/api/future-tasks").json()
    titles = [c["title"] for c in got["upcoming"]]
    assert titles == ["Refund for the blender", "Quiet chat", "Garden plan", "Health check-ins"]


def test_one_row_reads_its_place_over_the_whole_board(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    board: FakeBoard,
) -> None:
    login(client, repo)
    board.rows.append((_task(9, GARDEN, fire_at=NOW - timedelta(minutes=1)), GARDEN))
    # Blender and garden are both due ahead of row 9: it is third in line.
    row = client.get(f"/api/future-tasks/{_id(9)}").json()
    assert (row["state"], row["place"]) == ("queued", 3)
    assert client.patch(f"/api/future-tasks/{_id(9)}", json={"title": "x"}).json()["place"] == 3
    assert client.post(f"/api/future-tasks/{_id(9)}/run").json()["place"] == 3
    # With the blender chat busy, its due task is skipped, not counted ahead.
    client.app.state.live_turns = {"run": _LiveTurn(session_id=BLENDER.id)}  # type: ignore[attr-defined]
    assert client.get(f"/api/future-tasks/{_id(9)}").json()["place"] == 2
    waiting = client.get(f"/api/future-tasks/{_id(1)}").json()
    assert (waiting["state"], waiting["place"]) == ("waiting", None)


def test_one_row_by_its_id_or_its_series(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    board: FakeBoard,
) -> None:
    login(client, repo)
    assert client.get(f"/api/future-tasks/{_id(90)}").json()["id"] == _id(5)
    assert client.get(f"/api/future-tasks/{_id(77)}").status_code == 404
    assert client.get("/api/future-tasks/not-a-uuid").status_code == 404


def test_save_passes_each_field_and_a_refusal_is_in_the_owners_words(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    board: FakeBoard,
) -> None:
    login(client, repo)
    at = (NOW + timedelta(days=3)).replace(microsecond=0)
    body = {
        "fire_at": at.isoformat(),
        "title": "  Refund check  ",
        "note": "only the refund line",
        "late_hours": 0,
        "notify_done": False,
    }
    got = client.patch(f"/api/future-tasks/{_id(6)}", json=body)
    assert got.status_code == 200 and got.json()["id"] == _id(6)
    [(_, kw)] = board.calls
    assert kw["fire_at"] == at and kw["title"] == "Refund check" and kw["late"] == 0
    assert kw["notify_done"] is False and kw["note"] == "only the refund line"
    board.refuse = BookingRefused("jerv words", "soon")
    refused = client.patch(f"/api/future-tasks/{_id(6)}", json={"fire_at": at.isoformat()})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Pick a time at least 15 minutes ahead."
    board.refuse = None
    assert client.patch(f"/api/future-tasks/{_id(6)}", json={"title": "   "}).status_code == 422
    naive = client.patch(f"/api/future-tasks/{_id(6)}", json={"fire_at": "2027-01-05T09:00:00"})
    assert naive.status_code == 422
    assert client.patch(f"/api/future-tasks/{_id(6)}", json={"late_hours": 25}).status_code == 422
    assert client.patch(f"/api/future-tasks/{_id(77)}", json={"title": "x"}).status_code == 404


def test_run_now_cancel_and_drop(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    board: FakeBoard,
) -> None:
    login(client, repo)
    assert client.post(f"/api/future-tasks/{_id(3)}/run").status_code == 200
    assert client.delete(f"/api/future-tasks/{_id(3)}").status_code == 204
    assert client.delete(f"/api/future-tasks/{_id(77)}").status_code == 404
    assert client.post(f"/api/future-tasks/{_id(77)}/run").status_code == 404
    board.refuse = BookingRefused("It's running now.", "running")
    assert client.post(f"/api/future-tasks/{_id(1)}/run").status_code == 409
    assert client.delete(f"/api/future-tasks/{_id(1)}").status_code == 409
    assert ("run", _id(3)) in board.calls and ("remove", _id(3)) in board.calls


def test_an_ask_answered_from_tasks_runs_under_its_chat(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    board: FakeBoard,
) -> None:
    login(client, repo)
    assert client.post(f"/api/future-tasks/{_id(6)}/approve").status_code == 200
    assert client.post(f"/api/future-tasks/{_id(6)}/decline").status_code == 204
    assert board.calls == [("approve", (BLENDER.id, None)), ("decline", BLENDER.id)]
    assert client.post(f"/api/future-tasks/{_id(77)}/approve").status_code == 404
