"""The bot's goals against real Postgres (docs/plans/MINECRAFT_BOT_PLAN.md §B2): a goal's
session is admitted by the agent CHECK (migration 0422), its runs are counted for the daily
cap and read back from the shared run log under the owner's RLS, and nobody else sees them.
No table of its own, so this is the RLS proof for the reads."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.agents import MINECRAFT_BOT_AGENT
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.minecraft import botbrain
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


def _brain(maker: async_sessionmaker, owner: SessionContext) -> botbrain.BotBrain:
    async def pid() -> str:
        return owner.principal_id

    executor: Any = SimpleNamespace()
    return botbrain.BotBrain(
        maker,
        SimpleNamespace(),
        sessions=AgentSessionRepo(maker),
        runlog=AgentRunLog(maker),
        transcript=AgentTranscript(maker),
        executor=executor,
        owner_principal_id=pid,
    )


async def test_goal_runs_are_counted_listed_and_owner_only(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sessions, runlog = AgentSessionRepo(maker), AgentRunLog(maker)
    brain = _brain(maker, owner)
    before = await brain.goals_today(owner)
    bot = await sessions.create(
        owner, domain_scopes=[], title="Bot goal: get wood", agent=MINECRAFT_BOT_AGENT
    )
    run_id = await runlog.start(owner, session_id=bot.id, prompt_version="agent-minecraft-bot-v1")
    await runlog.step(owner, run_id, idx=0, kind="model", name="converse", ok=True, cost_tokens=9)
    await runlog.step(owner, run_id, idx=1, kind="tool", name="bot_collect", ok=True, cost_tokens=0)
    await runlog.finish(
        owner, run_id, status="done", stop_reason="end_turn", step_count=2, cost_tokens=9
    )
    await AgentTranscript(maker).record_exchange(
        owner,
        session_id=bot.id,
        run_id=run_id,
        user_text="get wood",
        assistant_text="Got it.",
        tools=[],
    )
    # An old goal, and a chat's run, don't count toward the cap.
    old = await runlog.start(owner, session_id=bot.id, prompt_version="agent-minecraft-bot-v1")
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.runs SET started_at = :t WHERE id = CAST(:id AS uuid)"),
            {"t": datetime.now(UTC) - timedelta(hours=30), "id": old},
        )
    chat = await sessions.create(owner, domain_scopes=["general"], title="chat")
    await runlog.start(owner, session_id=chat.id, prompt_version="agent-system-v1")
    assert await brain.goals_today(owner) == before + 1

    listed = await brain.runs(limit=50)
    assert run_id in [r["id"] for r in listed] and old in [r["id"] for r in listed]
    assert all(r["goal"] == "get wood" for r in listed if r["id"] in (run_id, old))
    got = await brain.run(run_id)
    assert got is not None and got["stop_reason"] == "end_turn" and got["steps"] == 2
    assert [s["name"] for s in got["run_steps"]] == ["converse", "bot_collect"]
    assert [t["content"] for t in got["transcript"]] == ["get wood", "Got it."]
    chat_run = await brain.runs(limit=50)
    assert all(r["session_id"] == bot.id for r in chat_run)

    # Owner-only: a token principal reads none of it through the same queries.
    token = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    async with scoped_session(maker, token) as s:
        n = (
            await s.execute(
                text(f"SELECT count(*) FROM ({botbrain._RUNS_SQL}) AS g"),
                {"agent": MINECRAFT_BOT_AGENT},
            )
        ).scalar()
    assert n == 0
