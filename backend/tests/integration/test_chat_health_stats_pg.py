"""Migration 0401 against real Postgres: a chat's Health statistics switch and the card's Just
once (docs/plans/FOOD_TRACKER_PLAN.md, "Health statistics per chat").

Off for every chat; a Just once is spent by one turn and goes stale after ten minutes; turning
the switch off drops one still waiting; a background turn reads the chat's switch as its owner;
a helper or a debug chat has no switch.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.foodtools import _chat_switch
from jbrain.agent.health_pass import HealthStatsPass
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
    sid = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="pwa")).id
    info = await repo.get(owner, sid)
    # Research reads none of the owner's statistics until he says so (owner, 2026-12-28).
    assert info is not None and info.health_stats is False and info.food_log is False
    assert await repo.claim_health_once(owner, sid) is False

    assert await repo.grant_health_once(owner, sid) is True
    assert await repo.claim_health_once(owner, sid) is True
    assert await repo.claim_health_once(owner, sid) is False  # spent by the one turn

    # One nobody claimed within ten minutes is cleared unused.
    assert await repo.grant_health_once(owner, sid)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_sessions SET health_once_at = now() - interval '11 minutes'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": sid},
        )
    assert await repo.claim_health_once(owner, sid) is False
    assert await repo.claim_health_once(owner, sid) is False

    # Off drops a Just once still waiting.
    assert await repo.grant_health_once(owner, sid)
    assert await repo.set_health_stats(owner, sid, False)
    assert await repo.claim_health_once(owner, sid) is False

    assert await repo.set_health_stats(owner, sid, True)
    info = await repo.get(owner, sid)
    assert info is not None and info.health_stats is True
    assert await repo.set_health_stats(owner, "not-a-chat", True) is False
    assert await repo.grant_health_once(owner, "00000000-0000-4000-8000-000000000000") is False


async def test_a_background_turn_reads_its_chats_switch_as_the_owner(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    sid = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="pwa")).id
    jerv = read_context(owner.principal_id, ())
    ctx = ToolContext(session=jerv, scopes=(), agent_session_id=sid)
    # A Research chat starts with the Food log off too (owner, 2026-12-28).
    assert await _chat_switch(maker, ctx) == HealthStatsPass(allowed=False, food=False)
    await repo.set_food_log(owner, sid, True)
    assert await _chat_switch(maker, ctx) == HealthStatsPass(allowed=False, food=True)
    await repo.set_health_stats(owner, sid, True)
    assert (await _chat_switch(maker, ctx)).allowed is True
    await repo.set_food_log(owner, sid, False)
    assert await _chat_switch(maker, ctx) == HealthStatsPass(allowed=True, food=False)
    # Anyone but the owner reads no chat's switch.
    stranger = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    off = await _chat_switch(maker, ToolContext(session=stranger, scopes=(), agent_session_id=sid))
    assert off == HealthStatsPass(allowed=False)


async def test_a_helper_or_a_debug_chat_has_no_switch(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    """A helper asks through its parent and a debug chat's turns are the token holder's, so
    neither can be switched on or handed a Just once, nor have one dropped."""
    repo = AgentSessionRepo(maker)
    root = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="pwa")).id
    helper = (
        await repo.create(
            owner, domain_scopes=["general"], agent="jerv", parent_session_id=root, depth=1
        )
    ).id
    debug = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="debug")).id
    jerv = read_context(owner.principal_id, ())
    for sid in (helper, debug):
        # The food log's column starts on for these rows too, but with no switch to turn it
        # off, neither reads by it.
        info = await repo.get(owner, sid)
        assert info is not None and info.food_log is False
        ctx = ToolContext(session=jerv, scopes=(), agent_session_id=sid)
        assert await _chat_switch(maker, ctx) == HealthStatsPass(allowed=False)
        assert await repo.set_food_log(owner, sid, False) is False
        assert await repo.set_health_stats(owner, sid, True) is False
        assert await repo.grant_health_once(owner, sid) is False
        assert await repo.drop_health_once(owner, sid) is False
        assert await repo.claim_health_once(owner, sid) is False
        info = await repo.get(owner, sid)
        assert info is not None and info.health_stats is False
    assert await repo.grant_health_once(owner, root) is True
    assert await repo.drop_health_once(owner, root) is True
    assert await repo.claim_health_once(owner, root) is False  # dropped, so nothing to spend


async def test_a_brain_chat_starts_with_health_on_and_research_with_none(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    """Brain holds the owner's records, so it reads his statistics too until he turns them off;
    Research has the web and reads none of them, the food log included (owner, 2026-12-28).
    Another persona keeps the columns' defaults."""
    repo = AgentSessionRepo(maker)
    brain = await repo.create(owner, domain_scopes=["general", "health"], agent="curator")
    research = await repo.create(owner, domain_scopes=[], agent="jerv", origin="pwa")
    other = await repo.create(owner, domain_scopes=[], agent="teacher", origin="pwa")
    assert (brain.health_stats, brain.food_log) == (True, True)
    assert (research.health_stats, research.food_log) == (False, False)
    assert (other.health_stats, other.food_log) == (False, True)
    # The switch still turns Brain's off, and its turns then read none.
    await repo.set_health_stats(owner, brain.id, False)
    info = await repo.get(owner, brain.id)
    assert info is not None and info.health_stats is False
