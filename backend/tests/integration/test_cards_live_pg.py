"""A card scan's thinking streamed live over real Postgres (REAL_STREAMING_PLAN.md S4): the
worker's NOTIFY reaches the api's LISTEN, the stack's stream replays what the hub heard of each
step and carries the new slices, ends when the scan does, and hears no other stack."""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import live_hub as live
from jbrain.api import cards as cards_api
from jbrain.cards import live as cards_live
from jbrain.cards.repo import CardStackRepo
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:  # noqa: F811
    eng = create_async_engine(database_url, poolclass=NullPool)
    yield eng
    await eng.dispose()


async def _next(events: AsyncGenerator[bytes], seconds: float) -> Any:
    while True:
        frame = await asyncio.wait_for(anext(events), seconds)
        if frame.startswith(b"data: "):
            return json.loads(frame[6:])


async def test_a_scan_s_thinking_streams_step_by_step_and_ends_with_the_scan(
    engine: AsyncEngine,
) -> None:
    maker = async_sessionmaker(engine, expire_on_commit=False)
    repo = CardStackRepo(maker)
    stack = await repo.create(OWNER, title="t", source_kind="photos", source_sha256s=["a" * 64])
    other = await repo.create(OWNER, title="o", source_kind="photos", source_sha256s=["a" * 64])
    # A new stack starts scanning.
    assert stack.status == other.status == "scanning"
    hub = live.LiveHub(engine)
    hub.start()
    try:
        assert await hub.ready()
        stale = cards_live.StepFeed(maker, OWNER, stack.id, "an-earlier-scan", 4)
        stale.push(0, "the last scan's step 0")
        await stale.flush(0, force=True)
        early = cards_live.StepFeed(maker, OWNER, stack.id, stack.scan_id, 5)
        early.push(0, "Holo ")
        await early.flush(0, force=True)
        under = cards_live.prefix(stack.id, stack.scan_id)
        assert await _until(lambda: bool(hub.recent_under(under)))
        events = cards_api._live_events(hub, repo, OWNER, stack.id, stack.scan_id)
        replay = await _next(events, 10)
        assert replay == {"type": "delta", "step": 0, "run": 5, "offset": 0, "text": "Holo "}
        noise = cards_live.StepFeed(maker, OWNER, other.id, other.scan_id, 5)
        noise.push(0, "not this stack")
        await noise.flush(0, force=True)
        early.push(0, "rare")
        early.push(1, "🔥 next")
        await early.flush(0, force=True)
        await early.flush(1, force=True)
        assert await _next(events, 10) == {
            "type": "delta",
            "step": 0,
            "run": 5,
            "offset": 5,
            "text": "rare",
        }
        assert await _next(events, 10) == {
            "type": "delta",
            "step": 1,
            "run": 5,
            "offset": 0,
            "text": "🔥 next",
        }
        await repo.fail_scan(OWNER, stack.id, "done for the test")
        assert await _next(events, 10) == {"type": "end"}
        await events.aclose()
    finally:
        await hub.close()


async def _until(check: Any, seconds: float = 10.0) -> bool:
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while loop.time() < end:
        if check():
            return True
        await asyncio.sleep(0.05)
    return False
