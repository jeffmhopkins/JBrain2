"""The Tasks page's Upcoming section against real Postgres (FUTURE_TASKS_PLAN §7, §12): it reads
every domain only under the owner's whole context, and every change the owner makes there is
held to the booking limits again.

This module gets its own database; each test cancels what it booked.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.future_task_board import SKIP_GRACE, FutureTaskBoard, late_hours
from jbrain.agent.futuretasktools import BookingRefused, FutureTaskLaneRepo
from jbrain.agent.remindertools import Reminder
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import (  # noqa: F401
    _admin_url,
    _Cluster,
    _pg_cluster,
    database_url,
)
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    _session,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 22, 16, 0, tzinfo=UTC)
TOMORROW = NOW + timedelta(days=1)
DAY = 24 * 60


@pytest.fixture
def sessions(maker: async_sessionmaker) -> AgentSessionRepo:  # noqa: F811
    return AgentSessionRepo(maker)


@pytest.fixture
def board(maker: async_sessionmaker, sessions: AgentSessionRepo) -> FutureTaskBoard:  # noqa: F811
    return FutureTaskBoard(maker, sessions)


@pytest.fixture
async def owner(maker: async_sessionmaker) -> AsyncIterator[SessionContext]:  # noqa: F811
    pid = await _owner_principal(maker)
    ctx = SessionContext(principal_id=pid, principal_kind="owner")
    yield ctx
    async with scoped_session(maker, ctx) as s:
        await s.execute(
            text(
                "UPDATE app.chat_reminders SET canceled_at = now()"
                " WHERE kind = 'task' AND canceled_at IS NULL"
            )
        )


async def _book(
    board: FutureTaskBoard,
    owner: SessionContext,
    session_id: str,
    domain: str = "general",
    *,
    fire_at: datetime = TOMORROW,
    every_minutes: int | None = None,
    times: int | None = None,
    propose: bool = False,
) -> Reminder:
    ctx = read_context(owner.principal_id, (domain,))
    booked = await board.book(
        ctx,
        session_id,
        domain_code=domain,
        title="Check the swim sign-ups",
        note="look at the rec center page",
        fire_at=fire_at,
        late_until=fire_at + timedelta(hours=6),
        now=NOW,
        propose=propose,
        every_minutes=every_minutes,
        times=times,
    )
    return booked.task


async def test_the_board_shows_every_domain_only_to_the_owners_whole_context(
    board: FutureTaskBoard, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    health_chat = await _session(sessions, owner, ("health",))
    general_chat = await _session(sessions, owner, ("general",))
    health = await _book(board, owner, health_chat, "health")
    general = await _book(board, owner, general_chat)

    seen = await board.board(owner, now=NOW)
    domains = {r.id: chat.domain for r, chat in seen.rows}
    assert domains == {health.id: "health", general.id: "general"}
    assert seen.open == 2
    assert (await board.find(owner, health.id)) is not None

    pid = owner.principal_id
    narrowed = read_context(pid, ("general",))
    assert [r.id for r, _ in (await board.board(narrowed, now=NOW)).rows] == [general.id]
    assert await board.find(narrowed, health.id) is None
    assert await board.edit(narrowed, health.id, now=NOW, title="Moved") is None
    assert await board.run_now(narrowed, health.id, now=NOW) is None
    assert not await board.remove(narrowed, health.id, now=NOW)
    assert await board.find(read_context(pid, ("finance",)), health.id) is None

    token = SessionContext(principal_kind="capability_token", domain_scopes=("health",))
    assert (await board.board(token, now=NOW)).rows == []
    assert await board.find(token, health.id) is None
    assert not await board.remove(token, health.id, now=NOW)
    # Untouched by any of them.
    found = await board.find(owner, health.id)
    assert found is not None and found[0].title == "Check the swim sign-ups"
    assert found[0].canceled_at is None


async def test_a_moved_time_keeps_the_lead_and_the_year(
    board: FutureTaskBoard, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    task = await _book(board, owner, sid)
    with pytest.raises(BookingRefused) as soon:
        await board.edit(owner, task.id, now=NOW, fire_at=NOW + timedelta(minutes=14))
    assert soon.value.limit == "soon"
    moved = await board.edit(owner, task.id, now=NOW, fire_at=NOW + timedelta(minutes=15))
    assert moved is not None and moved.fire_at == NOW + timedelta(minutes=15)
    with pytest.raises(BookingRefused) as far:
        await board.edit(owner, task.id, now=NOW, fire_at=NOW + timedelta(days=365, minutes=1))
    assert far.value.limit == "far"
    assert await board.edit(owner, task.id, now=NOW, fire_at=NOW + timedelta(days=365))


async def test_moving_a_repeat_moves_the_series_and_its_last_run_stays_in_the_year(
    board: FutureTaskBoard, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    series = await _book(board, owner, sid, every_minutes=90 * DAY, times=4)
    assert series.repeat_anchor == TOMORROW
    # Four runs 90 days apart: the last is 270 days after the first, so the first may move to
    # 95 days out and no further.
    edge = NOW + timedelta(days=95)
    moved = await board.edit(owner, series.id, now=NOW, fire_at=edge)
    assert moved is not None and moved.repeat_anchor == edge
    with pytest.raises(BookingRefused) as far:
        await board.edit(owner, series.id, now=NOW, fire_at=edge + timedelta(minutes=1))
    assert far.value.limit == "far"


async def test_a_repeat_may_lose_runs_but_never_gain_them(
    board: FutureTaskBoard, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    series = await _book(board, owner, sid, every_minutes=DAY, times=4)
    with pytest.raises(BookingRefused, match="lose runs"):
        await board.edit(owner, series.id, now=NOW, repeat_count=5)
    shorter = await board.edit(owner, series.id, now=NOW, repeat_count=2)
    assert shorter is not None and shorter.repeat_count == 2
    one_off = await _book(board, owner, await _session(sessions, owner, ("general",)))
    with pytest.raises(BookingRefused, match="Only a repeat"):
        await board.edit(owner, one_off.id, now=NOW, repeat_count=2)


async def test_the_owners_note_late_rule_and_ping(
    board: FutureTaskBoard, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    task = await _book(board, owner, sid)
    edited = await board.edit(
        owner,
        task.id,
        now=NOW,
        title="Swim sign-ups for Tamsin",
        note="Only the Saturday sessions.",
        late=0,
        notify_done=False,
    )
    assert edited is not None
    assert (edited.title, edited.message) == ("Swim sign-ups for Tamsin",) * 2
    # The brief tells jerv the note is now the owner's words.
    assert (edited.prompt, edited.set_by) == ("Only the Saturday sessions.", "owner_ui")
    assert edited.late_until == edited.fire_at + SKIP_GRACE and late_hours(edited) == 0
    assert edited.notify_done is False
    back = await board.edit(owner, task.id, now=NOW, late=6)
    assert back is not None and late_hours(back) == 6


async def test_an_ask_is_answered_in_its_chat_not_edited(
    board: FutureTaskBoard, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ask = await _book(board, owner, sid, propose=True, fire_at=NOW + timedelta(days=2))
    with pytest.raises(BookingRefused, match="needs your OK"):
        await board.edit(owner, ask.id, now=NOW, title="x")
    with pytest.raises(BookingRefused, match="needs your OK"):
        await board.run_now(owner, ask.id, now=NOW)
    # Its ✕ still takes it back.
    assert await board.remove(owner, ask.id, now=NOW)


async def test_run_now_on_a_repeat_uses_up_the_open_run(
    board: FutureTaskBoard,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    series = await _book(board, owner, sid, every_minutes=DAY, times=3)
    ran = await board.run_now(owner, series.id, now=NOW)
    assert ran is not None and ran.fire_at == NOW
    # It waits in the lane like any due one, and never past the next run's time.
    assert ran.late_until is not None and ran.late_until <= TOMORROW + timedelta(days=1)
    lane = FutureTaskLaneRepo(maker)
    assert [t.id for t in await lane.due(owner, now=NOW)] == [series.id]
    [claimed] = await lane.claim(owner, [series.id], now=NOW)
    assert claimed.repeat_index == 0
    # The run after keeps its own time: the anchor's second slot.
    upcoming = [r for r, _ in (await board.board(owner, now=NOW)).rows if r.fired_at is None]
    assert [(r.repeat_index, r.fire_at) for r in upcoming] == [(1, TOMORROW + timedelta(days=1))]
    # While it runs it can't be edited, run again or taken back.
    with pytest.raises(BookingRefused, match="running"):
        await board.run_now(owner, series.id, now=NOW)
    with pytest.raises(BookingRefused, match="running"):
        await board.remove(owner, series.id, now=NOW)
    await lane.finish(owner, [series.id], now=NOW, outcome="done")


async def test_a_missed_one_off_goes_back_on_the_books_under_the_caps(
    board: FutureTaskBoard,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    task = await _book(board, owner, sid)
    later = TOMORROW + timedelta(hours=7)
    [missed] = await FutureTaskLaneRepo(maker).miss_late(owner, now=later)
    assert missed.id == task.id and missed.outcome == "missed"
    with pytest.raises(BookingRefused, match="new time"):
        await board.edit(owner, task.id, now=later, title="x")
    # Its place went to three others meanwhile, so it can't come back.
    for hours in (1, 2, 3):
        await _book(board, owner, sid, fire_at=later + timedelta(days=hours))
    with pytest.raises(BookingRefused) as full:
        await board.run_now(owner, task.id, now=later)
    assert full.value.limit == "chat"
    found = await board.find(owner, task.id)
    assert found is not None and found[0].outcome == "missed"

    other = await _session(sessions, owner, ("general",))
    gone = await _book(board, owner, other)
    await FutureTaskLaneRepo(maker).miss_late(owner, now=later)
    back = await board.edit(owner, gone.id, now=later, fire_at=later + timedelta(hours=1))
    assert back is not None and back.finished_at is None and back.outcome is None
    assert back.fire_at == later + timedelta(hours=1)


async def test_drop_takes_a_missed_run_off_the_page_and_cancel_ends_a_series(
    board: FutureTaskBoard,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    series = await _book(board, owner, sid, every_minutes=DAY, times=3)
    later = TOMORROW + timedelta(hours=7)
    [missed] = await FutureTaskLaneRepo(maker).miss_late(owner, now=later)
    assert missed.id == series.id
    shown = (await board.board(owner, now=later)).rows
    nxt = [r for r, _ in shown if r.id != missed.id]
    assert [r.repeat_index for r in nxt] == [1]
    # A missed run of a repeat only runs now or drops: its next run is already booked.
    with pytest.raises(BookingRefused, match="already booked"):
        await board.edit(owner, missed.id, now=later, fire_at=later + timedelta(hours=1))
    assert await board.remove(owner, missed.id, now=later)
    assert [r.id for r, _ in (await board.board(owner, now=later)).rows] == [nxt[0].id]
    assert await board.remove(owner, nxt[0].id, now=later)
    assert (await board.board(owner, now=later)).rows == []
    assert not await board.remove(owner, nxt[0].id, now=later)
