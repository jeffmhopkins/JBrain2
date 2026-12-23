"""The usage ledger against real Postgres: a call's cached prompt tokens are stored beside its
input and output (migration 0377) and come back summed in every bucket of the AI usage card,
clamped so an engine that misreports can never show more cached than it read."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.llm import LlmUsage
from jbrain.usage import USAGE_CTX, SqlUsageRecorder, usage_summary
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


async def test_cached_tokens_round_trip_into_every_bucket(maker: async_sessionmaker) -> None:
    recorder = SqlUsageRecorder(maker)
    call = {"provider": "local", "model": "cache-test"}
    await recorder.record(task="cache.test.a", usage=LlmUsage(1_000, 10, cached_tokens=900), **call)
    await recorder.record(task="cache.test.a", usage=LlmUsage(500, 5, cached_tokens=9_999), **call)
    await recorder.record(task="cache.test.b", usage=LlmUsage(200, 2), **call)

    summary = await usage_summary(maker, USAGE_CTX, {})

    # Other tests share this database: their rows only ever add to the totals, and the
    # tasks above are this test's own, so their by-task figures are exact.
    by_task = {t["task"]: t for t in summary["by_task"]}
    assert by_task["cache.test.a"]["cached_tokens"] == 900 + 500
    assert by_task["cache.test.a"]["input_tokens"] == 1_500
    assert by_task["cache.test.b"]["cached_tokens"] == 0
    for bucket in ("today", "month", "all_time"):
        assert summary[bucket]["cached_tokens"] >= 1_400
        assert summary[bucket]["cached_tokens"] <= summary[bucket]["input_tokens"]
