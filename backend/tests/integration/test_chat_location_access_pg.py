"""Migration 0404 against real Postgres: a chat's Location switch for Jerv and the card's Just
once (agent/location_pass.py), the health statistics pair's twin on its own columns.

Off for every chat; a Just once is spent by one turn and goes stale after ten minutes; off drops
one still waiting; neither switch moves the other; a background turn reads the chat's switch as
its owner; a helper or a debug chat has no switch.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.locationtools import chat_location_switch
from jbrain.agent.loop import ToolContext
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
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
        pid = (
            await s.execute(
                text(
                    "SELECT id FROM app.principals WHERE kind = 'owner'"
                    " ORDER BY created_at DESC LIMIT 1"
                )
            )
        ).scalar_one()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def test_the_switch_and_a_just_once(maker: async_sessionmaker, owner: SessionContext) -> None:
    repo = AgentSessionRepo(maker)
    sid = (await repo.create(owner, domain_scopes=[], agent="jerv", origin="pwa")).id
    info = await repo.get(owner, sid)
    assert info is not None and info.location_access is False
    assert await repo.claim_location_once(owner, sid) is False

    assert await repo.grant_location_once(owner, sid) is True
    # A health Just once is its own pass: spending it leaves location's waiting.
    assert await repo.claim_health_once(owner, sid) is False
    assert await repo.claim_location_once(owner, sid) is True
    assert await repo.claim_location_once(owner, sid) is False

    assert await repo.grant_location_once(owner, sid)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_sessions SET location_once_at = now() - interval '11 minutes'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": sid},
        )
    assert await repo.claim_location_once(owner, sid) is False

    assert await repo.grant_location_once(owner, sid)
    assert await repo.set_location_access(owner, sid, False)
    assert await repo.claim_location_once(owner, sid) is False

    assert await repo.set_location_access(owner, sid, True)
    info = await repo.get(owner, sid)
    assert info is not None and info.location_access is True and info.health_stats is False
    assert await repo.set_health_stats(owner, sid, True)
    assert await repo.set_location_access(owner, sid, False)
    info = await repo.get(owner, sid)
    assert info is not None and info.location_access is False and info.health_stats is True
    assert await repo.set_location_access(owner, "not-a-chat", True) is False
    assert await repo.grant_location_once(owner, "00000000-0000-4000-8000-000000000000") is False


async def test_a_background_turn_reads_its_chats_switch_as_the_owner(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    read = chat_location_switch(maker)
    sid = (await repo.create(owner, domain_scopes=[], agent="jerv", origin="pwa")).id
    jerv = read_context(owner.principal_id, ())
    ctx = ToolContext(session=jerv, scopes=(), agent_session_id=sid)
    assert await read(ctx) is False
    await repo.set_location_access(owner, sid, True)
    assert await read(ctx) is True
    assert await read(ToolContext(session=jerv, scopes=(), agent_session_id="junk")) is False
    assert await read(ToolContext(session=jerv, scopes=())) is False
    stranger = SessionContext(principal_kind="capability_token", domain_scopes=("location",))
    assert await read(ToolContext(session=stranger, scopes=(), agent_session_id=sid)) is False


async def test_a_helper_or_a_debug_chat_has_no_switch(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    root = (await repo.create(owner, domain_scopes=[], agent="jerv", origin="pwa")).id
    helper = (
        await repo.create(owner, domain_scopes=[], agent="jerv", parent_session_id=root, depth=1)
    ).id
    debug = (await repo.create(owner, domain_scopes=[], agent="jerv", origin="debug")).id
    for sid in (helper, debug):
        assert await repo.set_location_access(owner, sid, True) is False
        assert await repo.grant_location_once(owner, sid) is False
        assert await repo.drop_location_once(owner, sid) is False
        assert await repo.claim_location_once(owner, sid) is False
    assert await repo.grant_location_once(owner, root) is True
    assert await repo.drop_location_once(owner, root) is True
    assert await repo.claim_location_once(owner, root) is False
