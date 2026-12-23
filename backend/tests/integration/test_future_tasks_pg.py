"""Future-task bookings against real Postgres: every cap at its edge, the locks that keep two
bookings from taking the last place, and the ask card's approve and decline.

This module gets its own database, so the box-wide count starts from what these tests booked.
Each test cancels what it booked, so the next one starts with an empty box.
"""

import asyncio
import importlib.util
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.futuretasktools import (
    MAX_OPEN_BOX,
    BookingRefused,
    FutureTaskRepo,
    ProposalExpired,
)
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


@pytest.fixture
def sessions(maker: async_sessionmaker) -> AgentSessionRepo:  # noqa: F811
    return AgentSessionRepo(maker)


@pytest.fixture
def tasks(maker: async_sessionmaker, sessions: AgentSessionRepo) -> FutureTaskRepo:  # noqa: F811
    return FutureTaskRepo(maker, sessions)


@pytest.fixture
async def owner(maker: async_sessionmaker) -> AsyncIterator[SessionContext]:  # noqa: F811
    pid = await _owner_principal(maker)
    yield SessionContext(principal_id=pid, principal_kind="owner")
    # Every test leaves the box empty for the next.
    async with scoped_session(maker, SessionContext(principal_id=pid, principal_kind="owner")) as s:
        await s.execute(
            text(
                "UPDATE app.chat_reminders SET canceled_at = now()"
                " WHERE kind = 'task' AND canceled_at IS NULL"
            )
        )


def _general(owner: SessionContext) -> SessionContext:
    return read_context(owner.principal_id, ("general",))


async def _book(
    tasks: FutureTaskRepo,
    ctx: SessionContext,
    session_id: str,
    *,
    fire_at: datetime = TOMORROW,
    propose: bool = False,
    every_minutes: int | None = None,
    times: int | None = None,
    now: datetime = NOW,
) -> Reminder:
    booked = await tasks.book(
        ctx,
        session_id,
        domain_code="general",
        title="Check the renewal",
        note="search it",
        fire_at=fire_at,
        late_until=fire_at + timedelta(hours=6),
        now=now,
        propose=propose,
        every_minutes=every_minutes,
        times=times,
    )
    return booked.task


async def test_the_lead_and_the_year_at_their_edges(
    tasks: FutureTaskRepo, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    with pytest.raises(BookingRefused, match="15 minutes"):
        await _book(tasks, ctx, sid, fire_at=NOW + timedelta(minutes=14))
    await _book(tasks, ctx, sid, fire_at=NOW + timedelta(minutes=15))
    await _book(tasks, ctx, sid, fire_at=NOW + timedelta(days=365))
    other = await _session(sessions, owner, ("general",))
    with pytest.raises(BookingRefused, match="a year"):
        await _book(tasks, ctx, other, fire_at=NOW + timedelta(days=365, minutes=1))
    # A repeat's last run must be inside the year too.
    last_ok = NOW + timedelta(days=365) - timedelta(days=90 * 4)
    await _book(tasks, ctx, other, fire_at=last_ok, every_minutes=90 * 24 * 60, times=5)
    with pytest.raises(BookingRefused, match="last run"):
        await _book(
            tasks,
            ctx,
            other,
            fire_at=last_ok + timedelta(minutes=1),
            every_minutes=90 * 24 * 60,
            times=5,
        )


async def test_a_chat_holds_three_and_an_ask_takes_a_place(
    tasks: FutureTaskRepo, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    # A series of three runs takes one place.
    await _book(tasks, ctx, sid, every_minutes=60, times=3)
    await _book(tasks, ctx, sid)
    counts = await tasks.counts(ctx, sid, now=NOW)
    assert (counts.chat, counts.chat_asks) == (2, 0)
    await _book(tasks, ctx, sid, propose=True)
    with pytest.raises(BookingRefused, match="already has 3 future tasks"):
        await _book(tasks, ctx, sid)
    # A second ask in a chat is refused even with room.
    roomy = await _session(sessions, owner, ("general",))
    await _book(tasks, ctx, roomy, propose=True)
    with pytest.raises(BookingRefused, match="waiting for the owner's OK"):
        await _book(tasks, ctx, roomy, propose=True)
    # An ask whose time passed unanswered holds no place.
    stale = await _session(sessions, owner, ("general",))
    await _book(tasks, ctx, stale, propose=True, fire_at=NOW + timedelta(hours=2))
    assert (await tasks.counts(ctx, stale, now=NOW + timedelta(hours=3))).chat == 0


async def test_the_fifty_first_on_the_box_is_refused_and_asks_count(
    tasks: FutureTaskRepo, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    ctx = _general(owner)
    # Spread over health and general chats: the general count still sees the health ones.
    health = read_context(owner.principal_id, ("health",))
    booked = 0
    while booked < MAX_OPEN_BOX - 1:
        hsid = await _session(sessions, owner, ("health",))
        for _ in range(min(3, MAX_OPEN_BOX - 1 - booked)):
            await tasks.book(
                health,
                hsid,
                domain_code="health",
                title="Refill",
                note="check it",
                fire_at=TOMORROW,
                late_until=TOMORROW + timedelta(hours=6),
                now=NOW,
                propose=False,
            )
            booked += 1
    last = await _session(sessions, owner, ("general",))
    # The 50th place, taken by an ask.
    await _book(tasks, ctx, last, propose=True)
    assert (await tasks.counts(ctx, last, now=NOW)).box == MAX_OPEN_BOX
    fresh = await _session(sessions, owner, ("general",))
    with pytest.raises(BookingRefused, match="already has 50 future tasks"):
        await _book(tasks, ctx, fresh)


async def test_two_bookings_racing_for_the_last_place_take_it_once(
    tasks: FutureTaskRepo, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    await _book(tasks, ctx, sid)
    await _book(tasks, ctx, sid)
    results = await asyncio.gather(
        _book(tasks, ctx, sid), _book(tasks, ctx, sid), return_exceptions=True
    )
    assert sum(isinstance(r, Reminder) for r in results) == 1
    assert sum(isinstance(r, BookingRefused) for r in results) == 1
    assert len(await tasks.pending(ctx, sid)) == 3


async def test_approving_an_ask(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    ask = await _book(tasks, ctx, sid, propose=True, every_minutes=60, times=3)
    assert ask.awaiting_approval
    # Another chat can't answer it, and nothing answers an id that isn't an ask.
    other = await _session(sessions, owner, ("general",))
    assert await tasks.approve(ctx, other, ask.id, now=NOW) is None
    assert await tasks.approve(ctx, sid, str(uuid.uuid4()), now=NOW) is None
    # Moving a repeat's time past the year is refused, and leaves the ask as it was.
    with pytest.raises(BookingRefused, match="last run"):
        await tasks.approve(ctx, sid, ask.id, now=NOW, fire_at=NOW + timedelta(days=365))
    # Pick another time: the series moves with it, the late window too (capped at the hour
    # to its next run when it was booked).
    at = NOW + timedelta(days=2)
    done = await tasks.approve(ctx, sid, ask.id, now=NOW, fire_at=at)
    assert done is not None and done.approved_at == NOW and not done.awaiting_approval
    assert (done.fire_at, done.repeat_anchor, done.late_until) == (at, at, at + timedelta(hours=1))
    # Approved twice is still approved once.
    again = await tasks.approve(ctx, sid, ask.id, now=NOW + timedelta(minutes=1))
    assert again is not None and again.approved_at == NOW
    # But a new time for it now is refused, and the time it has stays.
    with pytest.raises(BookingRefused, match="already scheduled") as refused:
        await tasks.approve(ctx, sid, ask.id, now=NOW, fire_at=at + timedelta(days=1))
    assert refused.value.limit == "approved"
    [row, *_] = await tasks.pending(ctx, sid)
    assert row.fire_at == at
    assert not await tasks.decline(ctx, sid, ask.id)


async def test_an_ask_past_its_time_is_expired(
    tasks: FutureTaskRepo, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    ask = await _book(tasks, ctx, sid, propose=True, fire_at=NOW + timedelta(hours=2))
    with pytest.raises(ProposalExpired, match="Expired"):
        await tasks.approve(ctx, sid, ask.id, now=NOW + timedelta(hours=2))


async def test_approving_counts_both_caps_again(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    ask = await _book(tasks, ctx, sid, propose=True)
    await _book(tasks, ctx, sid)
    await _book(tasks, ctx, sid)
    # A row that got past booking (the Tasks page edits in F4 write directly) fills the chat.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "INSERT INTO app.chat_reminders (id, session_id, domain_code, kind, title,"
                " message, fire_at) VALUES (gen_random_uuid(), :sid, 'general', 'task', 't',"
                " 't', :at)"
            ),
            {"sid": sid, "at": TOMORROW},
        )
    with pytest.raises(BookingRefused, match="already has 3 future tasks"):
        await tasks.approve(ctx, sid, ask.id, now=NOW)


async def test_declining_an_ask_takes_it_back(
    tasks: FutureTaskRepo, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    ask = await _book(tasks, ctx, sid, propose=True, every_minutes=60, times=2)
    scheduled = await _book(tasks, ctx, sid)
    # Only an ask is declined.
    assert not await tasks.decline(ctx, sid, scheduled.id)
    assert await tasks.decline(ctx, sid, ask.id)
    assert not await tasks.decline(ctx, sid, ask.id)
    assert await tasks.approve(ctx, sid, ask.id, now=NOW) is None
    assert [t.id for t in await tasks.pending(ctx, sid)] == [scheduled.id]
    # Its place is free again.
    assert (await tasks.counts(ctx, sid, now=NOW)).chat == 1


async def test_canceling_a_series_run_ends_it(
    tasks: FutureTaskRepo, sessions: AgentSessionRepo, owner: SessionContext
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    made = await _book(tasks, ctx, sid, every_minutes=60, times=3)
    assert await tasks.cancel(ctx, sid, made.id)
    assert not await tasks.cancel(ctx, sid, made.id)
    assert await tasks.pending(ctx, sid) == []


async def test_approving_refuses_once_the_chat_turned_never(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    ask = await _book(tasks, ctx, sid, propose=True)
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.agent_sessions SET future_tasks_policy = 'never' WHERE id = :sid"),
            {"sid": sid},
        )
    with pytest.raises(BookingRefused, match="turned off in this chat"):
        await tasks.approve(ctx, sid, ask.id, now=NOW)
    [row] = await tasks.pending(ctx, sid)
    assert row.awaiting_approval


async def test_a_never_set_while_approve_waits_on_the_lock_still_refuses(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.agent import futuretasktools

    sid = await _session(sessions, owner, ("general",))
    ctx = _general(owner)
    ask = await _book(tasks, ctx, sid, propose=True)
    real_lock = futuretasktools._lock

    async def lock_then_never(session, session_id):  # type: ignore[no-untyped-def]
        await real_lock(session, session_id)
        # The owner's switch lands, from another connection, while approve holds the lock.
        await sessions.set_future_tasks(owner, sid, policy="never")

    monkeypatch.setattr(futuretasktools, "_lock", lock_then_never)
    with pytest.raises(BookingRefused, match="turned off in this chat"):
        await tasks.approve(ctx, sid, ask.id, now=NOW)
    monkeypatch.undo()
    [row] = await tasks.pending(ctx, sid)
    assert row.awaiting_approval


_MIGRATION = Path(__file__).parents[2] / "migrations" / "versions" / "0358_future_tasks.py"


async def test_the_downgrade_drops_task_rows_before_their_kind(
    tasks: FutureTaskRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    maker: async_sessionmaker,  # noqa: F811
    database_url: str,  # noqa: F811
    _pg_cluster: _Cluster,  # noqa: F811
) -> None:
    """Left behind without its kind, a task row would read as a reminder: pinged, and its note
    run as a reminder's turn."""
    sid = await _session(sessions, owner, ("general",))
    await _book(tasks, _general(owner), sid)
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "INSERT INTO app.chat_reminders (id, session_id, domain_code, message, fire_at)"
                " VALUES (gen_random_uuid(), :sid, 'general', 'a timer', :at)"
            ),
            {"sid": sid, "at": TOMORROW},
        )
    spec = importlib.util.spec_from_file_location("migration_0358_pg", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dbname = database_url.rsplit("/", 1)[-1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            module.downgrade()
            left = conn.execute(
                text("SELECT message FROM app.chat_reminders WHERE session_id = :sid"),
                {"sid": sid},
            )
            assert [r.message for r in left] == ["a timer"]
            # Back up, so the rest of the module runs on the schema it expects.
            module.upgrade()
    finally:
        engine.dispose()
