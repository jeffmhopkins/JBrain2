"""Migration 0279 against real Postgres: a drill run opens, its transcript is rewritten beat by
beat, its scorecard lands at the end, a run a restart cut short is closed, only the newest runs
are kept, and the table is owner-only.

The mandatory RLS isolation test for `drill_runs` (CLAUDE.md rule 3).
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, scoped_session
from jbrain.drill import store as store_mod
from jbrain.drill.store import INTERRUPTED, SqlDrillRuns
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SYSTEM_OWNER = SessionContext(principal_kind="owner")


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, SYSTEM_OWNER) as session:
        await session.execute(text("DELETE FROM app.drill_runs"))
    yield made
    await engine.dispose()


async def test_a_run_is_written_beat_by_beat_and_scored(maker: async_sessionmaker) -> None:
    runs = SqlDrillRuns(maker)
    number = await runs.start(OWNER, scenario="ww3", model="local:qwen4")
    fresh = await runs.run(OWNER, number)
    assert fresh is not None
    assert (fresh.status, fresh.beats, fresh.score, fresh.model) == (
        "running",
        [],
        {},
        "local:qwen4",
    )
    beat = {"beat": 0, "answer": "calm\x00 down \ud800", "calls": [{"tool": "web_search"}]}
    await runs.save(OWNER, number, beats=[beat])
    mid = await runs.run(OWNER, number)
    assert mid is not None and mid.status == "running" and mid.score == {}
    # A NUL and a lone surrogate never cost the transcript.
    assert mid.beats == [{"beat": 0, "answer": "calm down ?", "calls": [{"tool": "web_search"}]}]
    await runs.save(OWNER, number, beats=[beat, beat], status="done", score={"lookups": 1})
    done = await runs.run(OWNER, number)
    assert done is not None and done.status == "done" and done.score == {"lookups": 1}
    assert done.beats is not None and len(done.beats) == 2
    # A later save without a score keeps the one it has.
    await runs.save(OWNER, number, beats=[beat], status="done")
    kept = await runs.run(OWNER, number)
    assert kept is not None and kept.score == {"lookups": 1}
    listed = await runs.runs(OWNER)
    assert [r.id for r in listed] == [number] and listed[0].beats is None
    assert await runs.run(OWNER, number + 1000) is None


async def test_a_bad_status_is_refused(maker: async_sessionmaker) -> None:
    runs = SqlDrillRuns(maker)
    number = await runs.start(OWNER, scenario="ww3", model="")
    with pytest.raises(DBAPIError):
        await runs.save(OWNER, number, beats=[], status="exploded")


async def test_a_run_a_restart_cut_short_is_closed(maker: async_sessionmaker) -> None:
    runs = SqlDrillRuns(maker)
    cut = await runs.start(OWNER, scenario="aliens", model="")
    done = await runs.start(OWNER, scenario="ash", model="")
    await runs.save(OWNER, done, beats=[], status="done")
    assert await runs.abandon_running(SYSTEM_OWNER) == 1
    closed = await runs.run(OWNER, cut)
    assert closed is not None and (closed.status, closed.error) == ("failed", INTERRUPTED)
    untouched = await runs.run(OWNER, done)
    assert untouched is not None and untouched.status == "done"


async def test_only_the_newest_runs_are_kept(
    maker: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_mod, "KEEP_RUNS", 3)
    runs = SqlDrillRuns(maker)
    numbers = [await runs.start(OWNER, scenario="ww3", model="") for _ in range(5)]
    assert [r.id for r in await runs.runs(OWNER, limit=50)] == numbers[:1:-1]


async def test_drill_runs_are_owner_only(maker: async_sessionmaker) -> None:
    runs = SqlDrillRuns(maker)
    number = await runs.start(OWNER, scenario="ww3", model="")
    for ctx in NON_OWNERS:
        assert await runs.runs(ctx) == [], ctx
        assert await runs.run(ctx, number) is None, ctx
        # Neither a save nor the restart sweep reaches a row it cannot see.
        await runs.save(ctx, number, beats=[{"x": 1}], status="failed")
        assert await runs.abandon_running(ctx) == 0, ctx
        async with scoped_session(maker, ctx) as session:
            got = await session.execute(text("SELECT count(*) FROM app.drill_runs"))
            assert got.scalar_one() == 0, ctx
    still = await runs.run(OWNER, number)
    assert still is not None and (still.status, still.beats) == ("running", [])


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_a_non_owner_cannot_write_a_run(
    maker: async_sessionmaker, ctx: SessionContext
) -> None:
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(text("INSERT INTO app.drill_runs (scenario) VALUES ('ww3')"))
