"""Migration 0359 against real Postgres: the phone's alarms and timers sync by version (deletes
included), what the phone reports switches one-offs off and ends timers, the 50-row cap holds,
and the table is the owner's alone."""

import contextlib
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.alarms import signal
from jbrain.alarms.repo import NotForTimers, SqlAlarmRepo, TooMany
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

TOKEN = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
LOGIN = SessionContext(auth_context="login")
NOW = datetime(2026, 12, 22, 23, 0, tzinfo=UTC)


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(maker, OWNER) as s:
        await s.execute(text("UPDATE app.owner_alarms SET deleted_at = now()"))
        await s.commit()
    yield maker
    await engine.dispose()


async def test_changes_sync_by_version_and_carry_deletes(maker: async_sessionmaker) -> None:
    repo = SqlAlarmRepo(maker)
    _, start, _ = await repo.changes(OWNER, 0)
    alarm = await repo.create_alarm(OWNER, minute=390, days=31, zone="America/New_York")
    timer = await repo.create_timer(OWNER, seconds=720, label="Pizza", now=NOW)
    rows, head, newest = await repo.changes(OWNER, start)
    assert [r.id for r in rows] == [alarm.id, timer.id]
    assert head == newest == timer.version > alarm.version > start

    moved = await repo.update(OWNER, alarm.id, minute=420)
    assert moved is not None and moved.version > head and moved.minute == 420
    with pytest.raises(NotForTimers):  # a timer's time is fixed
        await repo.update(OWNER, timer.id, minute=5)
    assert await repo.delete(OWNER, timer.id)
    rows, after, _ = await repo.changes(OWNER, head)
    assert {r.id: r.deleted_at is not None for r in rows} == {alarm.id: False, timer.id: True}
    assert [a.id for a in await repo.live(OWNER)] == [alarm.id]
    assert await repo.changes(OWNER, after) == ([], after, after)
    # A phone starting over gets the live rows only: a delete it never saw is nothing to undo.
    fresh, _, _ = await repo.changes(OWNER, 0)
    assert timer.id not in {r.id for r in fresh}


async def test_what_the_phone_reports(maker: async_sessionmaker) -> None:
    repo = SqlAlarmRepo(maker)
    once = await repo.create_alarm(OWNER, minute=390, zone="America/New_York")
    daily = await repo.create_alarm(OWNER, minute=420, days=127, zone="America/New_York")
    timer = await repo.create_timer(OWNER, seconds=60, now=NOW)
    assert once.ring_at is not None and timer.fire_at is not None
    # A report from before this ring (an old one, sent late) leaves it on.
    early = await repo.record_event(OWNER, once.id, "stopped", once.ring_at - timedelta(hours=1))
    assert early is not None and early.enabled
    stopped = await repo.record_event(OWNER, once.id, "stopped", once.ring_at)
    assert stopped is not None and not stopped.enabled and stopped.last_event == "stopped"
    kept = await repo.record_event(OWNER, daily.id, "missed", NOW)
    assert kept is not None and kept.enabled
    done = await repo.record_event(OWNER, timer.id, "stopped", timer.fire_at)
    assert done is not None and done.deleted_at is not None
    assert await repo.record_event(OWNER, timer.id, "stopped", NOW) is None


async def test_a_long_finished_timer_goes_and_frees_its_place(maker: async_sessionmaker) -> None:
    repo = SqlAlarmRepo(maker)
    old = await repo.create_timer(OWNER, seconds=60, now=datetime.now(UTC) - timedelta(hours=2))
    await repo.create_timer(OWNER, seconds=60)
    assert old.id not in {a.id for a in await repo.live(OWNER)}


async def test_switching_on_a_one_off_whose_moment_passed_renews_it(
    maker: async_sessionmaker,
) -> None:
    repo = SqlAlarmRepo(maker)
    then = datetime.now(UTC) - timedelta(days=2)
    once = await repo.create_alarm(OWNER, minute=390, zone="America/New_York", now=then)
    assert once.ring_at is not None and once.ring_at < datetime.now(UTC)
    on = await repo.update(OWNER, once.id, enabled=True)
    assert on is not None and on.ring_at is not None and on.ring_at > datetime.now(UTC)


async def test_get_by_prefix(maker: async_sessionmaker) -> None:
    repo = SqlAlarmRepo(maker)
    alarm = await repo.create_alarm(OWNER, minute=1, zone="America/New_York")
    got = await repo.get(OWNER, alarm.id[:8])
    assert got is not None and got.id == alarm.id
    assert await repo.get(OWNER, "zz") is None
    assert await repo.get(OWNER, str(uuid.uuid4())) is None


async def test_at_most_fifty(maker: async_sessionmaker) -> None:
    repo = SqlAlarmRepo(maker)
    for i in range(50):
        await repo.create_alarm(OWNER, minute=i, zone="America/New_York")
    with pytest.raises(TooMany):
        await repo.create_alarm(OWNER, minute=99, zone="America/New_York")


@pytest.mark.parametrize("ctx", [UNSCOPED, TOKEN, LOGIN], ids=["unscoped", "capability", "login"])
async def test_only_the_owner(maker: async_sessionmaker, ctx: SessionContext) -> None:
    repo = SqlAlarmRepo(maker)
    await repo.create_alarm(OWNER, minute=1, zone="America/New_York")
    async with scoped_session(maker, ctx) as s:
        n = (await s.execute(text("SELECT count(*) FROM app.owner_alarms"))).scalar_one()
    assert n == 0
    with pytest.raises((DBAPIError, ProgrammingError)):
        async with scoped_session(maker, ctx) as s:
            await s.execute(text("INSERT INTO app.owner_alarms (kind, minute) VALUES ('alarm', 1)"))
            await s.commit()
    # An UPDATE either sees no rows or is refused outright; either way the alarm is unchanged.
    with contextlib.suppress(DBAPIError, ProgrammingError):
        async with scoped_session(maker, ctx) as s:
            await s.execute(text("UPDATE app.owner_alarms SET label = 'x', enabled = false"))
            await s.commit()
    [kept] = await repo.live(OWNER)
    assert kept.label == "" and kept.enabled


async def test_every_write_signals_the_phone_and_a_miss_does_not(maker: async_sessionmaker) -> None:
    pings: list[int] = []
    unwatch = signal.watch(lambda: pings.append(1))
    try:
        repo = SqlAlarmRepo(maker)
        alarm = await repo.create_alarm(OWNER, minute=390, zone="America/New_York")
        await repo.update(OWNER, alarm.id, label="Gym")
        await repo.record_event(OWNER, alarm.id, "rang", NOW)
        await repo.delete(OWNER, alarm.id)
        assert len(pings) == 4
        assert await repo.update(OWNER, alarm.id, label="gone") is None
        assert len(pings) == 4
    finally:
        unwatch()


async def _chat(maker: async_sessionmaker) -> str:
    """A chat for a timer to belong to (the FK), under the owner `rotate_owner_key` makes."""
    await service.rotate_owner_key(SqlAuthRepo(maker))
    sid = str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "INSERT INTO app.agent_sessions (id, principal_id, agent, domain_scopes)"
                " SELECT :id, id, 'jerv', '{}' FROM app.principals WHERE kind = 'owner' LIMIT 1"
            ),
            {"id": sid},
        )
        await s.commit()
    return sid


async def test_each_chats_waiting_timers_for_its_chip(maker: async_sessionmaker) -> None:
    repo = SqlAlarmRepo(maker)
    chat, other = await _chat(maker), await _chat(maker)
    now = datetime.now(UTC)
    soon = await repo.create_timer(OWNER, seconds=120, session_id=chat, now=now)
    await repo.create_timer(OWNER, seconds=600, session_id=chat, now=now)
    await repo.create_alarm(OWNER, minute=390, zone="America/New_York", session_id=other)
    # Neither a repeating alarm, one rung already, nor one set outside a chat holds a chip up.
    await repo.create_alarm(OWNER, minute=420, days=127, zone="America/New_York", session_id=chat)
    await repo.create_timer(OWNER, seconds=60, session_id=chat, now=now - timedelta(minutes=5))
    await repo.create_timer(OWNER, seconds=60, now=now)
    got = await repo.chat_summary(OWNER, now)
    assert set(got) == {chat, other}
    assert got[chat] == (2, soon.fire_at)
    assert got[other][0] == 1
    off = await repo.update(OWNER, soon.id, enabled=False)
    assert off is not None and (await repo.chat_summary(OWNER, now))[chat][0] == 1
    assert await repo.chat_summary(UNSCOPED, now) == {}
