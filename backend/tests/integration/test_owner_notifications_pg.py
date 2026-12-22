"""Migration 0358 against real Postgres: the notification outbox stores, replays and prunes,
each phone's cursor only moves forward, and both tables are the owner's alone."""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.notify import Notification
from jbrain.notify.outbox import REPLAY_MAX, SqlOwnerOutbox
from jbrain.notify.replies import read_turn_end
from jbrain.owner_tunnel.devices import SqlOwnerDeviceRepo
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

TOKEN = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
LOGIN = SessionContext(auth_context="login")


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def outbox(maker: async_sessionmaker) -> AsyncIterator[SqlOwnerOutbox]:
    async def owner_id() -> str:
        return str(OWNER.principal_id)

    box = SqlOwnerOutbox(maker, owner_id)
    async with scoped_session(maker, OWNER) as s:
        await s.execute(text("DELETE FROM app.owner_notifications"))
        await s.commit()
    yield box


async def _real_owner(maker: async_sessionmaker) -> SessionContext:
    """An owner principal that exists, for tests that make chats (which name their owner)."""
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as s:
        pid = (await s.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _phone(maker: async_sessionmaker) -> str:
    device = await SqlOwnerDeviceRepo(maker).create("Pixel", uuid.uuid4().hex * 2, b"pk")
    return device.id


async def test_stored_events_replay_in_order_with_their_routing(
    outbox: SqlOwnerOutbox,
) -> None:
    a = await outbox.append(Notification(kind="task_run", title="one", body="b"))
    b = await outbox.append(
        Notification(kind="reply", title="two", body="x" * 5000, ref="r", private=True)
    )
    assert 0 < a.seq < b.seq and a.id and b.id
    got = await outbox.since(0)
    assert [n.title for n in got] == ["one", "two"]
    assert got[1].channel == "replies" and got[1].private
    assert len(got[1].body.encode()) <= 4000  # clipped to the column's bound
    assert [n.title for n in await outbox.since(a.seq)] == ["two"]


async def test_a_far_behind_phone_gets_the_newest(outbox: SqlOwnerOutbox) -> None:
    for i in range(REPLAY_MAX + 5):
        await outbox.append(Notification(kind="task_run", title=str(i), body=""))
    got = await outbox.since(0)
    assert len(got) == REPLAY_MAX
    assert got[-1].title == str(REPLAY_MAX + 4)
    assert [n.seq for n in got] == sorted(n.seq for n in got)


async def test_a_cursor_only_moves_forward_and_never_past_the_newest(
    maker: async_sessionmaker, outbox: SqlOwnerOutbox
) -> None:
    phone = await _phone(maker)
    assert await outbox.cursor(phone) == 0  # the outbox is empty, so its head is 0
    first = await outbox.append(Notification(kind="task_run", title="1", body=""))
    second = await outbox.append(Notification(kind="task_run", title="2", body=""))
    assert await outbox.ack(phone, second.seq) == second.seq
    assert await outbox.ack(phone, first.seq) == second.seq  # a stale ack can't rewind it
    assert await outbox.ack(phone, second.seq + 1000) == second.seq
    assert await outbox.cursor(phone) == second.seq


async def test_prune_drops_only_the_old(maker: async_sessionmaker, outbox: SqlOwnerOutbox) -> None:
    # The app has no UPDATE on the table, so the old row is written old.
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "INSERT INTO app.owner_notifications (kind, channel, title, body, created_at)"
                " VALUES ('task_run', 'results', 'old', '', now() - interval '8 days')"
            )
        )
        await s.commit()
    await outbox.append(Notification(kind="task_run", title="new", body=""))
    assert await outbox.prune() == 1
    assert [n.title for n in await outbox.since(0)] == ["new"]


@pytest.mark.parametrize("ctx", [UNSCOPED, TOKEN, LOGIN], ids=["unscoped", "capability", "login"])
async def test_only_the_owner_reads_either_table(
    maker: async_sessionmaker, outbox: SqlOwnerOutbox, ctx: SessionContext
) -> None:
    phone = await _phone(maker)
    note = await outbox.append(Notification(kind="task_run", title="secret", body=""))
    await outbox.ack(phone, note.seq)
    async with scoped_session(maker, ctx) as s:
        for table in ("owner_notifications", "owner_notify_cursors"):
            n = (await s.execute(text(f"SELECT count(*) FROM app.{table}"))).scalar_one()
            assert n == 0, table


@pytest.mark.parametrize("ctx", [UNSCOPED, TOKEN, LOGIN], ids=["unscoped", "capability", "login"])
async def test_no_one_else_writes_either_table(
    maker: async_sessionmaker, ctx: SessionContext
) -> None:
    phone = await _phone(maker)
    with pytest.raises((DBAPIError, ProgrammingError)):
        async with scoped_session(maker, ctx) as s:
            await s.execute(
                text(
                    "INSERT INTO app.owner_notifications (kind, channel, title, body)"
                    " VALUES ('task_run', 'results', 'forged', '')"
                )
            )
            await s.commit()
    with pytest.raises((DBAPIError, ProgrammingError)):
        async with scoped_session(maker, ctx) as s:
            await s.execute(
                text(
                    "INSERT INTO app.owner_notify_cursors (device_id, acked_seq)"
                    " VALUES (CAST(:d AS uuid), 99)"
                ),
                {"d": phone},
            )
            await s.commit()


async def test_a_new_phone_starts_at_the_newest_not_a_week_back(
    maker: async_sessionmaker, outbox: SqlOwnerOutbox
) -> None:
    notes = [
        await outbox.append(Notification(kind="task_run", title=str(i), body="")) for i in range(3)
    ]
    last = notes[-1]
    phone = await _phone(maker)
    assert await outbox.cursor(phone) == last.seq
    assert await outbox.since(await outbox.cursor(phone)) == []


async def test_a_firewalled_chats_words_are_never_stored(maker: async_sessionmaker) -> None:
    owner = await _real_owner(maker)
    sessions = AgentSessionRepo(maker)
    health = await sessions.create(owner, domain_scopes=["general", "health"], title="Labs")
    plain = await sessions.create(owner, domain_scopes=["general"], title="Vet")
    helper = await sessions.create(
        owner, domain_scopes=["general"], parent_session_id=health.id, depth=1
    )

    async def owner_id() -> str:
        return str(owner.principal_id)

    box = SqlOwnerOutbox(maker, owner_id)
    walled = await box.append(
        Notification(kind="reply", title="Labs", body="A1c 5.4", ref=health.id)
    )
    under = await box.append(Notification(kind="reply", title="h", body="A1c 5.4", ref=helper.id))
    gone = await box.append(
        Notification(kind="reminder", title="r", body="take it", ref=str(uuid.uuid4()))
    )
    fine = await box.append(Notification(kind="reply", title="Vet", body="Tuesday", ref=plain.id))
    for note in (walled, under, gone):
        assert note.private  # the live phone keeps it off the lock screen
    assert (fine.private, fine.body) == (False, "Tuesday")
    async with scoped_session(maker, owner) as s:
        bodies = (
            (
                await s.execute(
                    text("SELECT body FROM app.owner_notifications WHERE seq = ANY(:seqs)"),
                    {"seqs": [walled.seq, under.seq, gone.seq]},
                )
            )
            .scalars()
            .all()
        )
    assert bodies == ["", "", ""]


async def test_read_turn_end_sees_the_newest_answer_and_who_wrote(
    maker: async_sessionmaker,
) -> None:
    owner = await _real_owner(maker)
    info = await AgentSessionRepo(maker).create(owner, domain_scopes=["general"], title="ask")
    assert (await read_turn_end(maker, owner, info.id)).owner_wrote is False  # type: ignore[union-attr]
    run_id = await AgentRunLog(maker).start(owner, session_id=info.id, prompt_version="v1")
    await AgentTranscript(maker).record_exchange(
        owner,
        session_id=info.id,
        run_id=run_id,
        user_text="when?",
        assistant_text="Tuesday.",
        tools=[],
    )
    end = await read_turn_end(maker, owner, info.id)
    assert end is not None
    assert (end.owner_wrote, end.answer, end.title) == (True, "Tuesday.", "ask")
    assert end.answered_at is not None
    assert await read_turn_end(maker, owner, str(uuid.uuid4())) is None
    assert await read_turn_end(maker, UNSCOPED, info.id) is None  # RLS: not the owner's view
