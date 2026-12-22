"""The future-task lane's SQL against real Postgres: what is due, asks expiring at their time,
late runs missed, a repeat's next run opened on claim and on miss, the one retry's window, and
what a finished run records.

This module gets its own database; each test cancels what it booked.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.futuretasktools import FutureTaskLaneRepo, FutureTaskRepo
from jbrain.agent.remindertools import Reminder, _info
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import ChatReminder
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    _session,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

T = datetime(2026, 12, 22, 16, 0, tzinfo=UTC)
BOOKED = T - timedelta(hours=2)


@pytest.fixture
def sessions(maker: async_sessionmaker) -> AgentSessionRepo:  # noqa: F811
    return AgentSessionRepo(maker)


@pytest.fixture
def tasks(maker: async_sessionmaker, sessions: AgentSessionRepo) -> FutureTaskRepo:  # noqa: F811
    return FutureTaskRepo(maker, sessions)


@pytest.fixture
def lane(maker: async_sessionmaker) -> FutureTaskLaneRepo:  # noqa: F811
    return FutureTaskLaneRepo(maker)


@pytest.fixture
async def owner(maker: async_sessionmaker) -> AsyncIterator[SessionContext]:  # noqa: F811
    pid = await _owner_principal(maker)
    ctx = SessionContext(principal_id=pid, principal_kind="owner")
    yield ctx
    async with scoped_session(maker, ctx) as s:
        await s.execute(
            # Finished too: a claimed run left open would hold every later test's claims.
            text(
                "UPDATE app.chat_reminders SET canceled_at = coalesce(canceled_at, now()),"
                " finished_at = coalesce(finished_at, now())"
                " WHERE kind = 'task' AND (canceled_at IS NULL OR finished_at IS NULL)"
            )
        )


async def _book(
    tasks: FutureTaskRepo,
    owner: SessionContext,
    sid: str,
    *,
    at: datetime = T,
    late: timedelta = timedelta(hours=6),
    propose: bool = False,
    every_minutes: int | None = None,
    times: int | None = None,
) -> Reminder:
    booked = await tasks.book(
        read_context(owner.principal_id, ("general",)),
        sid,
        domain_code="general",
        title="Check the renewal",
        note="search it",
        fire_at=at,
        late_until=at + late,
        now=BOOKED,
        propose=propose,
        every_minutes=every_minutes,
        times=times,
    )
    return booked.task


async def _rows(maker: async_sessionmaker, owner: SessionContext, sid: str) -> list[Reminder]:  # noqa: F811
    async with scoped_session(maker, owner) as s:
        rows = (
            (
                await s.execute(
                    select(ChatReminder)
                    .where(ChatReminder.session_id == uuid.UUID(sid))
                    .order_by(ChatReminder.repeat_index, ChatReminder.fire_at)
                )
            )
            .scalars()
            .all()
        )
    return [_info(r) for r in rows]


async def test_only_a_booked_or_approved_task_is_due_and_an_ask_expires_at_its_time(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
) -> None:
    sid = await _session(sessions, owner, ("general",))
    booked = await _book(tasks, owner, sid)
    other = await _session(sessions, owner, ("general",))
    ask = await _book(tasks, owner, other, propose=True)
    assert await lane.due(owner, now=T - timedelta(minutes=1)) == []
    assert [t.id for t in await lane.due(owner, now=T)] == [booked.id]
    # Not before its time; at its time, unanswered, it is taken back.
    assert await lane.expire_asks(owner, now=T - timedelta(seconds=1)) == 0
    assert await lane.expire_asks(owner, now=T) == 1
    [row] = await _rows(lane._maker, owner, other)
    assert row.canceled_at is not None and row.id == ask.id
    # An approved ask is due like any other.
    third = await _session(sessions, owner, ("general",))
    approved = await _book(tasks, owner, third, propose=True, at=T + timedelta(hours=1))
    ctx = read_context(owner.principal_id, ("general",))
    await tasks.approve(ctx, third, approved.id, now=BOOKED)
    due = await lane.due(owner, now=T + timedelta(hours=1))
    assert approved.id in [t.id for t in due]


async def test_past_its_late_window_it_is_missed_and_holds_no_place(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
) -> None:
    sid = await _session(sessions, owner, ("general",))
    made = await _book(tasks, owner, sid, late=timedelta(hours=1))
    assert await lane.miss_late(owner, now=T + timedelta(hours=1)) == []
    assert [t.id for t in await lane.due(owner, now=T + timedelta(hours=1))] == [made.id]
    [missed] = await lane.miss_late(owner, now=T + timedelta(hours=1, seconds=1))
    assert missed.outcome == "missed" and missed.finished_at is not None
    assert await lane.due(owner, now=T + timedelta(hours=1, seconds=1)) == []
    ctx = read_context(owner.principal_id, ("general",))
    assert (await tasks.counts(ctx, sid, now=T + timedelta(hours=2))).chat == 0


async def test_a_repeat_opens_its_next_run_on_claim_and_on_miss(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    first = await _book(tasks, owner, sid, every_minutes=60, times=5)
    # Its window was capped at the gap when it was booked.
    assert first.late_until == T + timedelta(hours=1)
    # Run 1 runs out of time; the next run opened skips the slot that already passed.
    [missed] = await lane.miss_late(owner, now=T + timedelta(hours=1, minutes=30))
    assert missed.id == first.id
    rows = await _rows(maker, owner, sid)
    assert [(r.repeat_index, r.fire_at) for r in rows] == [(0, T), (2, T + timedelta(hours=2))]
    assert rows[1].late_until == T + timedelta(hours=3)
    # Claiming that run opens the one after, though the missed run never started.
    [claimed] = await lane.claim(owner, [rows[1].id], now=T + timedelta(hours=2))
    assert claimed.attempts == 1 and claimed.fired_at is not None
    rows = await _rows(maker, owner, sid)
    assert [r.repeat_index for r in rows] == [0, 2, 3]
    assert rows[2].fire_at == T + timedelta(hours=3)
    # The series still takes one place.
    ctx = read_context(owner.principal_id, ("general",))
    assert (await tasks.counts(ctx, sid, now=T + timedelta(hours=2))).chat == 1


async def test_a_claim_is_taken_once(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
) -> None:
    sid = await _session(sessions, owner, ("general",))
    made = await _book(tasks, owner, sid)
    results = await asyncio.gather(
        lane.claim(owner, [made.id], now=T), lane.claim(owner, [made.id], now=T)
    )
    assert sorted(len(r) for r in results) == [0, 1]
    # A canceled one is never claimed.
    other = await _book(tasks, owner, await _session(sessions, owner, ("general",)))
    await tasks.cancel(read_context(owner.principal_id, ("general",)), other.session_id, other.id)
    assert await lane.claim(owner, [other.id], now=T) == []


async def test_the_retry_runs_ten_minutes_on_and_a_finished_run_says_how(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    made = await _book(tasks, owner, sid, late=timedelta(hours=1))
    late_start = T + timedelta(minutes=55)
    await lane.claim(owner, [made.id], now=late_start)
    assert await lane.retry(owner, made.id, now=late_start, error="model down")
    [row] = await _rows(maker, owner, sid)
    assert row.fired_at is None and row.fire_at == late_start + timedelta(minutes=10)
    # Its window stretches to cover the retry, past the hour it had.
    assert row.late_until == late_start + timedelta(minutes=20)
    assert row.last_error == "model down"
    assert await lane.due(owner, now=late_start + timedelta(minutes=9)) == []
    [again] = await lane.claim(owner, [made.id], now=late_start + timedelta(minutes=10))
    assert again.attempts == 2
    run_id = str(uuid.uuid4())
    await lane.finish(
        owner, [made.id], now=late_start + timedelta(minutes=12), outcome="done", run_id=run_id
    )
    [row] = await _rows(maker, owner, sid)
    assert (row.outcome, row.run_id, row.last_error) == ("done", run_id, None)
    assert row.finished_at == late_start + timedelta(minutes=12)


async def test_a_repeat_s_retry_never_reaches_its_next_run(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
) -> None:
    sid = await _session(sessions, owner, ("general",))
    first = await _book(tasks, owner, sid, every_minutes=60, times=3)
    at = T + timedelta(minutes=55)
    await lane.claim(owner, [first.id], now=at)
    # Ten minutes on is past the next run at T + 1 h: no retry.
    assert not await lane.retry(owner, first.id, now=at, error="model down")
    await lane.finish(owner, [first.id], now=at, outcome="failed", error="model down")
    second = await _book(tasks, owner, await _session(sessions, owner, ("general",)))
    await lane.claim(owner, [second.id], now=T)
    assert await lane.retry(owner, second.id, now=T, error="x")


async def test_a_run_the_box_lost_in_a_restart_is_failed(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    made = await _book(tasks, owner, sid)
    await lane.claim(owner, [made.id], now=T)
    assert [t.id for t in await lane.orphans(owner, now=T + timedelta(minutes=5))] == [made.id]
    [row] = await _rows(maker, owner, sid)
    assert row.outcome == "failed" and "restarted" in (row.last_error or "")
    assert await lane.orphans(owner, now=T + timedelta(minutes=6)) == []


async def test_one_turn_at_a_time_holds_across_lanes(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """Two processes' lanes share nothing but the database: while one task's turn runs, no
    claim of another lands, however the two race."""
    a = await _book(tasks, owner, await _session(sessions, owner, ("general",)))
    b = await _book(tasks, owner, await _session(sessions, owner, ("general",)))
    other = FutureTaskLaneRepo(maker)
    results = await asyncio.gather(
        lane.claim(owner, [a.id], now=T), other.claim(owner, [b.id], now=T)
    )
    assert sorted(len(r) for r in results) == [0, 1]
    [won] = [r for r in results if r][0]
    lost = b if won.id == a.id else a
    assert await lane.claim(owner, [lost.id], now=T) == []
    await lane.finish(owner, [won.id], now=T, outcome="done")
    assert [t.id for t in await other.claim(owner, [lost.id], now=T)] == [lost.id]


async def test_a_run_canceled_while_it_ran_is_swept_but_not_pinged(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
) -> None:
    """A cancel mid-run leaves the row started and open, which would hold every claim: the
    sweep closes it, and says nothing of it, since the owner canceled it."""
    made = await _book(tasks, owner, await _session(sessions, owner, ("general",)))
    await lane.claim(owner, [made.id], now=T)
    async with scoped_session(lane._maker, owner) as s:
        await s.execute(
            text("UPDATE app.chat_reminders SET canceled_at = now() WHERE id = :id"),
            {"id": made.id},
        )
    nxt = await _book(tasks, owner, await _session(sessions, owner, ("general",)))
    assert await lane.claim(owner, [nxt.id], now=T) == []
    assert await lane.orphans(owner, now=T) == []
    assert [t.id for t in await lane.claim(owner, [nxt.id], now=T)] == [nxt.id]


async def test_an_archived_chat_still_runs_and_a_deleted_one_takes_its_tasks(
    tasks: FutureTaskRepo,
    lane: FutureTaskLaneRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    made = await _book(tasks, owner, sid)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_sessions SET status = 'archived' WHERE id = :sid"),
            {"sid": sid},
        )
    assert made.id in [t.id for t in await lane.due(owner, now=T)]
    async with scoped_session(maker, owner) as s:
        await s.execute(text("DELETE FROM app.agent_sessions WHERE id = :sid"), {"sid": sid})
    assert made.id not in [t.id for t in await lane.due(owner, now=T)]
