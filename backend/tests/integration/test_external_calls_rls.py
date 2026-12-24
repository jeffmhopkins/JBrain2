"""Migration 0381 against real Postgres: `external_calls` is owner-only (CLAUDE.md rule 3), a
call made through httpx lands as a row, the debug route counts it per service and per day,
and the prune keeps two months."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import external_calls
from jbrain.api import debug
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

OWNER = SessionContext(principal_kind="owner")
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
_PRINCIPAL = PrincipalInfo(id="x", kind="capability_token", label="x")


@pytest.fixture
async def wired(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.external_calls"))
    external_calls.configure(maker, source="worker")
    yield maker
    external_calls.reset()
    await engine.dispose()


async def _calls() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(432 if request.url.path == "/extract" else 200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        await client.post("https://api.tavily.com/search?q=private")
        await client.post("https://api.tavily.com/search")
        await client.post("https://api.tavily.com/extract")
        await client.get("https://api.search.brave.com/res/v1/web/search?q=private")
    await external_calls.flush()


async def test_rows_are_owner_only(wired: async_sessionmaker) -> None:
    await _calls()
    async with scoped_session(wired, OWNER) as session:
        count = (await session.execute(text("SELECT count(*) FROM app.external_calls"))).scalar()
    assert count == 4
    async with scoped_session(wired, NON_OWNER) as session:
        seen = (await session.execute(text("SELECT count(*) FROM app.external_calls"))).scalar()
    assert seen == 0
    with pytest.raises(ProgrammingError):
        async with scoped_session(wired, NON_OWNER) as session:
            await session.execute(
                text(
                    "INSERT INTO app.external_calls (service, host, ok)"
                    " VALUES ('tavily', 'api.tavily.com', true)"
                )
            )


async def test_the_debug_route_counts_per_service_and_day(wired: async_sessionmaker) -> None:
    await _calls()
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(session_maker=wired)),
        state=SimpleNamespace(),
    )
    out = await debug.external_calls_read(request, _PRINCIPAL, hours=24, service="", limit=10)
    tavily, brave = out["by_service"]
    assert (tavily["service"], tavily["calls"], tavily["failed"]) == ("tavily", 3, 1)
    assert tavily["outcomes"] == {"200": 2, "432": 1}
    assert (brave["service"], brave["calls"]) == ("brave", 1)
    assert [(d["service"], d["calls"]) for d in out["by_day"]] == [("tavily", 3), ("brave", 1)]
    assert len(out["recent"]) == 4
    assert {r["source"] for r in out["recent"]} == {"worker"}
    assert "private" not in repr(out)

    only = await debug.external_calls_read(request, _PRINCIPAL, hours=24, service="brave", limit=10)
    assert [s["service"] for s in only["by_service"]] == ["brave"]
    assert [r["path"] for r in only["recent"]] == ["/res/v1/web/search"]


async def test_prune_keeps_two_months(wired: async_sessionmaker) -> None:
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        for age in (timedelta(days=1), timedelta(days=61), timedelta(days=63)):
            await session.execute(
                text(
                    "INSERT INTO app.external_calls (at, service, host, ok)"
                    " VALUES (:at, 'tavily', 'api.tavily.com', true)"
                ),
                {"at": now - age},
            )
    assert await external_calls.prune(wired, OWNER, now=now) == 1
    async with scoped_session(wired, OWNER) as session:
        left = (await session.execute(text("SELECT count(*) FROM app.external_calls"))).scalar()
    assert left == 2
