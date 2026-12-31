"""Migration 0441 against real Postgres: a chat's Read answers aloud switch.

On for a new chat; the owner's own chat flips it; a helper or a debug chat has no switch; a
stranger can't flip the owner's chat.
"""

from __future__ import annotations

import importlib.util
import json
from collections.abc import AsyncIterator
from pathlib import Path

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


def _migration():  # type: ignore[no-untyped-def]
    path = Path(__file__).parents[2] / "migrations/versions/0441_chat_read_aloud.py"
    spec = importlib.util.spec_from_file_location("m0441", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_every_chat_that_existed_took_the_global_switch(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    sid = (await repo.create(owner, domain_scopes=["general"], agent="jerv", origin="pwa")).id

    async def backfilled(value: object) -> bool:
        async with scoped_session(maker, owner) as s:
            await s.execute(text("UPDATE app.agent_sessions SET read_aloud = true"))
            # The app role may not DELETE settings, so an unset switch is seeded as a stored null,
            # which the backfill reads as off the same way.
            await s.execute(
                text(
                    "INSERT INTO app.settings (key, value)"
                    " VALUES ('brain_read_aloud', CAST(:v AS jsonb))"
                    " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
                ),
                {"v": json.dumps(value)},
            )
            await s.execute(text(_migration().BACKFILL_READ_ALOUD))
        info = await repo.get(owner, sid)
        assert info is not None
        return info.read_aloud

    assert await backfilled(True) is True
    # Off by default, and only an explicit true was ever on.
    assert await backfilled(None) is False
    assert await backfilled(False) is False
    assert await backfilled("yes") is False
