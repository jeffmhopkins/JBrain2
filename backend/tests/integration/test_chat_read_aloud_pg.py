"""Migration 0441 against real Postgres: a chat's Read answers aloud switch.

On for a new chat; the owner's own chat flips it; a helper or a debug chat has no switch; a
stranger can't flip the owner's chat.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.session import AgentSessionRepo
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


async def test_a_new_chat_reads_aloud_and_its_switch_is_its_own(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    sid = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="pwa")).id
    other = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="pwa")).id
    info = await repo.get(owner, sid)
    assert info is not None and info.read_aloud is True
    assert await repo.set_read_aloud(owner, sid, False) is True
    off, untouched = await repo.get(owner, sid), await repo.get(owner, other)
    assert off is not None and off.read_aloud is False
    assert untouched is not None and untouched.read_aloud is True
    stranger = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    assert await repo.set_read_aloud(stranger, sid, True) is False
    still = await repo.get(owner, sid)
    assert still is not None and still.read_aloud is False


async def test_a_helper_or_a_debug_chat_has_no_switch(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    root = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="pwa")).id
    helper = (
        await repo.create(
            owner, domain_scopes=["general"], agent="jerv", parent_session_id=root, depth=1
        )
    ).id
    debug = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="debug")).id
    for sid in (helper, debug):
        assert await repo.set_read_aloud(owner, sid, False) is False
