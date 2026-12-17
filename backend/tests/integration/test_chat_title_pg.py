"""The server's chat title lands only on a chat that is still unnamed (agent/chat_title.py).

Pinned against real Postgres because the guarantee is the write itself: the title is written in
the background, a model call after the turn began, so an owner who named the chat meanwhile must
win, and a panel chat's "Desk panel" placeholder must not count as a name.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.session import PANEL_PLACEHOLDER_TITLE, AgentSessionRepo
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
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:  # noqa: F811
    engine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def repo(maker: async_sessionmaker[AsyncSession]) -> AgentSessionRepo:
    return AgentSessionRepo(maker)


@pytest.fixture
async def owner(maker: async_sessionmaker[AsyncSession]) -> SessionContext:
    """A real owner principal: a chat's row carries it as a foreign key."""
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, OWNER) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def test_an_unnamed_chat_takes_the_title_once(
    repo: AgentSessionRepo, owner: SessionContext
) -> None:
    chat = await repo.create(owner, domain_scopes=(), agent="jerv")
    assert await repo.rename_if_unnamed(owner, chat.id, "Roof Quote Comparison")
    assert not await repo.rename_if_unnamed(owner, chat.id, "Something Else")
    got = await repo.get(owner, chat.id)
    assert got is not None and got.title == "Roof Quote Comparison"


async def test_an_owner_named_chat_is_never_overwritten(
    repo: AgentSessionRepo, owner: SessionContext
) -> None:
    chat = await repo.create(owner, domain_scopes=(), agent="jerv")
    await repo.rename(owner, chat.id, "Owner's Own Title")
    assert not await repo.rename_if_unnamed(owner, chat.id, "Roof Quote Comparison")
    got = await repo.get(owner, chat.id)
    assert got is not None and got.title == "Owner's Own Title"


async def test_the_panel_placeholder_is_named_only_on_a_panel_chat(
    repo: AgentSessionRepo, owner: SessionContext
) -> None:
    panel = await repo.create(
        owner, domain_scopes=(), agent="jerv", origin="panel", title=PANEL_PLACEHOLDER_TITLE
    )
    assert await repo.rename_if_unnamed(owner, panel.id, "Shopping List")
    chosen = await repo.create(owner, domain_scopes=(), agent="jerv", title=PANEL_PLACEHOLDER_TITLE)
    assert not await repo.rename_if_unnamed(owner, chosen.id, "Shopping List")
