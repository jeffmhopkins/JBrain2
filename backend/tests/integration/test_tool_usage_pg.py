"""Tool usage against real Postgres: calls are counted per persona from the run log, a tool
the persona was offered but never called is listed with zero calls, and the read sees only
what an owner may see (runs are owner-only, CLAUDE.md rule 3)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.tool_usage import tool_usage
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_agent_runlog_rls import _owner
from tests.integration.test_rls import APP_PASSWORD, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _turn(
    log: AgentRunLog,
    owner: SessionContext,
    session_id: str,
    offered: list[str] | None,
    calls: list[tuple[str, bool]],
) -> None:
    run_id = await log.start(owner, session_id=session_id, prompt_version="v1")
    await log.stamp(owner, run_id, {"persona": "x", "tools": offered})
    for idx, (name, ok) in enumerate(calls):
        await log.step(owner, run_id, idx=idx, kind="tool", name=name, ok=ok, cost_tokens=0)
    await log.step(
        owner, run_id, idx=len(calls), kind="model", name="converse", ok=True, cost_tokens=5
    )


async def test_usage_counts_calls_and_lists_offered_tools_never_called(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    sessions = AgentSessionRepo(maker)
    log = AgentRunLog(maker)
    jerv = await sessions.create(owner, domain_scopes=["general"], agent="jerv")
    curator = await sessions.create(owner, domain_scopes=["general"], agent="curator")

    offered = ["web_search", "weather", "hurricane"]
    await _turn(log, owner, jerv.id, offered, [("web_search", True), ("web_search", False)])
    await _turn(log, owner, jerv.id, offered, [("weather", True)])
    await _turn(log, owner, curator.id, None, [("search", True)])

    async with scoped_session(maker, owner) as session:
        turns, rows = await tool_usage(session, days=30)

    assert {(t.persona, t.turns) for t in turns} == {("jerv", 2), ("curator", 1)}
    by_key = {(r.persona, r.tool): r for r in rows}
    web = by_key[("jerv", "web_search")]
    assert (web.calls, web.failed, web.sessions, web.offered_turns) == (2, 1, 1, 2)
    assert web.last_at is not None
    assert by_key[("jerv", "weather")].calls == 1
    never = by_key[("jerv", "hurricane")]
    assert (never.calls, never.offered_turns, never.last_at) == (0, 2, None)
    # The knowledge agent has no fixed list, so "offered" is unknown rather than zero.
    assert by_key[("curator", "search")].offered_turns is None
    # Most-called first within a persona.
    jerv_rows = [r.tool for r in rows if r.persona == "jerv"]
    assert jerv_rows[0] == "web_search"

    async with scoped_session(maker, owner) as session:
        _turns, only_curator = await tool_usage(session, days=30, persona="curator")
    assert {r.tool for r in only_curator} == {"search"}

    # Owner-only: a non-owner principal reads no usage at all.
    token = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    async with scoped_session(maker, token) as session:
        assert await tool_usage(session, days=30) == ([], [])
