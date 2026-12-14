"""The render hold against real Postgres: the music route sets it as the owner, and residency,
the warm keeper and the worker read it as the system (`queue.SYSTEM_CTX`), so the two contexts
must meet in `app.settings`. A lapsed record reads as no hold."""

import time
from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import queue
from jbrain.settings_store import RENDER_HOLD_NAME, SqlSettingsStore
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401
from tests.integration.test_settings_deny_jmolt_rls import _owner_pid

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def test_the_owner_sets_it_and_the_system_sees_it(maker: async_sessionmaker) -> None:
    from jbrain.db.session import SessionContext

    owner = SessionContext(principal_id=await _owner_pid(maker), principal_kind="owner")
    store = SqlSettingsStore(maker)
    await store.set_render_hold(owner, time.time() + 600)
    assert await store.box_hold_names(queue.SYSTEM_CTX) == {RENDER_HOLD_NAME}
    assert await store.load_hold_names(queue.SYSTEM_CTX) == {RENDER_HOLD_NAME}
    await store.set_render_hold(owner, time.time() - 1)
    assert await store.box_hold_names(queue.SYSTEM_CTX) == frozenset()
    await store.set_render_hold(owner, None)
    assert await store.load_hold_names(queue.SYSTEM_CTX) == frozenset()
