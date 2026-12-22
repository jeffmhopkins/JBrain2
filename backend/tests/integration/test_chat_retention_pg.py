"""Migration 0340 against real Postgres: a chat's retention and the owner's Never for past-chat
search (docs/archive/CHAT_PANEL_TABS_PLAN.md W2).

Every chat starts forever, so the sweep touches only a policy the owner set; a Never ends what
the chat was given and the database refuses a new ask, whatever the app does.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.chat_retention import sweep_chat_retention
from jbrain.agent.session import AgentSessionRepo
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.queue import SYSTEM_CTX
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, OWNER) as s:
        await s.execute(text("DELETE FROM app.agent_sessions"))
        pid = (
            await s.execute(
                text(
                    "SELECT id FROM app.principals WHERE kind = 'owner'"
                    " ORDER BY created_at DESC LIMIT 1"
                )
            )
        ).scalar_one()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(
    maker: async_sessionmaker,
    owner: SessionContext,
    *,
    idle_days: int = 0,
    parent: str | None = None,
) -> str:
    repo = AgentSessionRepo(maker)
    made = await repo.create(
        owner,
        domain_scopes=["general"],
        agent="jerv",
        origin=None if parent else "pwa",
        parent_session_id=parent,
        depth=1 if parent else 0,
    )
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_sessions SET last_active_at = now() - make_interval(days => :d)"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"d": idle_days, "id": made.id},
        )
    return made.id


async def _status(maker: async_sessionmaker, owner: SessionContext, sid: str) -> str | None:
    async with scoped_session(maker, owner) as s:
        return (
            await s.execute(
                text("SELECT status FROM app.agent_sessions WHERE id = CAST(:id AS uuid)"),
                {"id": sid},
            )
        ).scalar_one_or_none()


async def test_a_chat_starts_forever_and_is_never_swept(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    sid = await _chat(maker, owner, idle_days=4000)
    info = await AgentSessionRepo(maker).get(owner, sid)
    assert info is not None
    assert (info.retention_days, info.retention_action, info.past_chats_never) == (
        None,
        "archive",
        False,
    )
    assert await sweep_chat_retention(AgentSessionRepo(maker), owner) == (0, 0)
    assert await _status(maker, owner, sid) == "active"


async def _policy(
    maker: async_sessionmaker,
    owner: SessionContext,
    sid: str,
    days: int,
    action: str,
    *,
    set_days_ago: int,
) -> None:
    """Set a policy as the owner would, then age it: `set_retention` restarts the clock now."""
    await AgentSessionRepo(maker).set_retention(owner, sid, days, action)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_sessions SET kept_from = now() - make_interval(days => :d)"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"d": set_days_ago, "id": sid},
        )


async def test_the_sweep_archives_or_deletes_only_what_ran_out(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    old = await _chat(maker, owner, idle_days=31)
    fresh = await _chat(maker, owner, idle_days=29)
    doomed = await _chat(maker, owner, idle_days=8)
    kid = await _chat(maker, owner, idle_days=400, parent=doomed)
    await _policy(maker, owner, old, 30, "archive", set_days_ago=40)
    await _policy(maker, owner, fresh, 30, "archive", set_days_ago=40)
    await _policy(maker, owner, doomed, 7, "delete", set_days_ago=40)
    # A sub agent has no clock of its own, whatever its row says.
    await _policy(maker, owner, kid, 7, "archive", set_days_ago=40)

    forgot: list[str] = []

    async def forget(sid: str) -> None:
        forgot.append(sid)

    # The worker's context, as the lifespan task runs it.
    assert await sweep_chat_retention(repo, SYSTEM_CTX, forget) == (1, 1)
    assert await _status(maker, owner, old) == "archived"
    assert await _status(maker, owner, fresh) == "active"
    assert await _status(maker, owner, doomed) is None
    assert await _status(maker, owner, kid) is None
    assert forgot == [doomed]
    # An archived chat isn't archived again.
    assert await sweep_chat_retention(repo, SYSTEM_CTX, forget) == (0, 0)


async def test_a_chat_kept_after_the_read_is_left_alone(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    sid = await _chat(maker, owner, idle_days=40)
    await _policy(maker, owner, sid, 30, "delete", set_days_ago=40)
    assert await repo.lapsed(SYSTEM_CTX) == [(sid, "delete")]
    # He sends a message between the sweep's read and its act.
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_sessions SET last_active_at = now() WHERE id = CAST(:id AS uuid)"
            ),
            {"id": sid},
        )
    assert await repo.apply_lapsed(SYSTEM_CTX, sid) is None
    assert await _status(maker, owner, sid) == "active"


async def test_a_new_limit_or_an_unarchive_restarts_the_clock(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    # Idle a year: a 7-day limit set now counts from now, not from the last message.
    sid = await _chat(maker, owner, idle_days=365)
    await repo.set_retention(owner, sid, 7, "delete")
    assert await sweep_chat_retention(repo, SYSTEM_CTX) == (0, 0)
    assert await _status(maker, owner, sid) == "active"

    await _policy(maker, owner, sid, 7, "archive", set_days_ago=8)
    assert await sweep_chat_retention(repo, SYSTEM_CTX) == (1, 0)
    # Brought back by hand, it isn't archived again on the next pass.
    await repo.set_status(owner, sid, "active")
    assert await sweep_chat_retention(repo, SYSTEM_CTX) == (0, 0)
    assert await _status(maker, owner, sid) == "active"


async def test_a_reminder_still_to_go_off_holds_its_chat(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    sid = await _chat(maker, owner, idle_days=40)
    await _policy(maker, owner, sid, 30, "delete", set_days_ago=40)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.chat_reminders (id, session_id, domain_code, message, fire_at)"
                " VALUES (gen_random_uuid(), CAST(:sid AS uuid), 'general', 'call the vet',"
                "  now() + interval '60 days')"
            ),
            {"sid": sid},
        )
    assert await repo.lapsed(owner) == []
    async with scoped_session(maker, owner) as s:
        await s.execute(text("UPDATE app.chat_reminders SET canceled_at = now()"))
    assert await repo.lapsed(owner) == [(sid, "delete")]


async def test_the_database_holds_retention_to_the_settings_choices(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    sid = await _chat(maker, owner)
    with pytest.raises(ValueError):
        await AgentSessionRepo(maker).set_retention(owner, sid, 14, "archive")
    for column, value in (("retention_days", 14), ("retention_action", "shred")):
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, owner) as s:
                await s.execute(
                    text(
                        f"UPDATE app.agent_sessions SET {column} = :v WHERE id = CAST(:id AS uuid)"
                    ),
                    {"v": value, "id": sid},
                )


async def test_another_principal_sees_no_chat_to_sweep(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    sid = await _chat(maker, owner, idle_days=40)
    await _policy(maker, owner, sid, 30, "delete", set_days_ago=40)
    stranger = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    assert await AgentSessionRepo(maker).lapsed(stranger) == []
    assert await AgentSessionRepo(maker).lapsed(owner) == [(sid, "delete")]


async def _ask(maker: async_sessionmaker, owner: SessionContext, sid: str, answer: str | None):
    async with scoped_session(maker, owner) as s:
        return (
            await s.execute(
                text(
                    "INSERT INTO app.chat_search_asks (session_id, words, answer, answered_at)"
                    " VALUES (CAST(:sid AS uuid), 'porch', CAST(:a AS text),"
                    "  CASE WHEN CAST(:a AS text) IS NULL THEN NULL ELSE now() END)"
                    " RETURNING id::text"
                ),
                {"sid": sid, "a": answer},
            )
        ).scalar_one()


async def _ended(maker: async_sessionmaker, owner: SessionContext, ask: str) -> bool:
    async with scoped_session(maker, owner) as s:
        return bool(
            (
                await s.execute(
                    text(
                        "SELECT ended_at IS NOT NULL FROM app.chat_search_asks"
                        " WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": ask},
                )
            ).scalar_one()
        )


async def test_never_ends_what_was_given_and_the_database_refuses_a_new_ask(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    sid = await _chat(maker, owner)
    grant = await _ask(maker, owner, sid, "chat")
    once = await _ask(maker, owner, sid, "once")
    waiting = await _ask(maker, owner, sid, None)

    await repo.set_past_chats_never(owner, sid, True)
    info = await repo.get(owner, sid)
    assert info is not None and info.past_chats_never
    assert await _ended(maker, owner, grant)
    assert await _ended(maker, owner, waiting)
    # A one-reply Allow ends too, so a search it set going stops at its next check.
    assert await _ended(maker, owner, once)
    with pytest.raises(DBAPIError):
        await _ask(maker, owner, sid, None)

    await repo.set_past_chats_never(owner, sid, False)
    assert await _ask(maker, owner, sid, None)
