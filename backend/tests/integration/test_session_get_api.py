"""`GET /api/sessions/{id}` against real Postgres: one chat, shaped as the list shows it.

A notification's tap opens its chat from this read rather than the whole list, so it must
carry the same row the list would (persona, counts, preview), refuse a chat that isn't there
(or an id that isn't a uuid) with 404, and stay owner-only.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import SessionContext, scoped_session
from jbrain.main import create_app
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner_ctx(maker: async_sessionmaker[AsyncSession]) -> SessionContext:
    async with scoped_session(maker, OWNER) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def test_one_chat_reads_as_its_list_row(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker[AsyncSession],
) -> None:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=database_url))
    with TestClient(app) as client:
        missing = "00000000-0000-4000-8000-000000000000"
        assert client.get(f"/api/sessions/{missing}").status_code == 401

        assert client.post("/api/auth/session", json={"owner_key": key}).status_code == 204
        sid = client.post("/api/sessions", json={"agent": "curator", "title": "Porch"}).json()["id"]
        client.post("/api/sessions", json={"agent": "jerv", "title": "Other"})
        await AgentTranscript(maker).record_exchange(
            await _owner_ctx(maker),
            session_id=sid,
            run_id=None,
            user_text="Who was at the door?",
            assistant_text="A courier.",
            tools=[],
        )

        one = client.get(f"/api/sessions/{sid}")
        assert one.status_code == 200
        (row,) = [s for s in client.get("/api/sessions").json() if s["id"] == sid]
        assert one.json() == row
        assert row["agent"] == "curator"
        assert row["turn_count"] == 1
        assert row["preview"] == "A courier."

        assert client.get(f"/api/sessions/{missing}").status_code == 404
        assert client.get("/api/sessions/not-a-uuid").status_code == 404
