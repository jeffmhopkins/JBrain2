"""The meal estimate's live reasoning over real Postgres (FOOD_TRACKER_PLAN.md F8b): the worker's
NOTIFY reaches the api's LISTEN, the sheet's stream starts from the stored account and carries
the new slices with their offsets, ends when the estimate does, and is refused for a meal the
caller cannot read."""

import asyncio
import json
import threading
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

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

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import scoped_session
from jbrain.food import live
from jbrain.food.repo import FoodRepo
from jbrain.main import create_app
from tests.conftest import docker_available
from tests.integration.test_analysis_rls import GENERAL_ONLY, HEALTH_ONLY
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


@pytest.fixture
def maker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def _estimating_meal(maker: async_sessionmaker[AsyncSession], analysis: str = "") -> str:
    note, meal = str(uuid.uuid4()), str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "INSERT INTO app.notes (id, client_id, domain_code, destination, body)"
                " VALUES (:id, :cid, 'general', 'Food', 'Meal photo')"
            ),
            {"id": note, "cid": str(uuid.uuid4())},
        )
        await s.execute(
            text(
                "INSERT INTO app.food_meals (id, source_note_id, eaten_at, meal_label, status,"
                " analysis) VALUES (:id, :nid, now(), 'lunch', 'estimating', :a)"
            ),
            {"id": meal, "nid": note, "a": analysis},
        )
    return meal


async def test_a_published_slice_reaches_its_meal_s_subscriber_only(
    engine: AsyncEngine, maker: async_sessionmaker[AsyncSession]
) -> None:
    hub = live.LiveHub(engine)
    mine, other = hub.subscribe("meal-a"), hub.subscribe("meal-b")
    try:
        assert await hub.ready()
        pub = live.LivePublisher(maker, OWNER, "meal-a", 1)
        pub.push(0, "Two eggs ")
        pub.push(9, "é" * 5000)
        await pub.flush(force=True)
        got: list[live.Slice] = []
        while sum(len(p.text) for p in got) < 9 + 5000:
            got.append(await asyncio.wait_for(mine.get(), timeout=5))
        assert "".join(p.text for p in got) == "Two eggs " + "é" * 5000
        assert got[0].offset == 0 and len(got) > 1
        assert other.empty()
    finally:
        await hub.close()


async def test_the_live_state_is_read_under_the_callers_scope(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    meal = await _estimating_meal(maker, "Looks like soup.")
    repo = FoodRepo(maker)
    state = await repo.live_state(OWNER, meal)
    assert state is not None and state.status == "estimating" and state.analysis
    assert await repo.live_state(GENERAL_ONLY, meal) is not None
    # A context that cannot see the meal's domain cannot subscribe to it.
    assert await repo.live_state(HEALTH_ONLY, meal) is None
    assert await repo.live_state(OWNER, str(uuid.uuid4())) is None
    assert await repo.live_state(OWNER, "not-a-uuid") is None


def _finish_later(url: str, meal: str, run: int) -> threading.Thread:
    """The worker's side, from another thread and connection: two slices, then the estimate
    ends."""

    async def go() -> None:
        eng = create_async_engine(url, poolclass=NullPool)
        try:
            mk = async_sessionmaker(eng, expire_on_commit=False)
            await asyncio.sleep(1.0)
            pub = live.LivePublisher(mk, OWNER, meal, run)
            pub.push(16, " Rice too.")
            await pub.flush(force=True)
            pub.push(26, " Done.")
            await pub.flush(force=True)
            await asyncio.sleep(0.5)
            async with scoped_session(mk, OWNER) as s:
                await s.execute(
                    text("UPDATE app.food_meals SET status = 'ready' WHERE id = :m"), {"m": meal}
                )
        finally:
            await eng.dispose()

    thread = threading.Thread(target=lambda: asyncio.run(go()))
    thread.start()
    return thread


async def test_the_sheet_s_stream_runs_from_snapshot_to_end(
    maker: async_sessionmaker[AsyncSession],
    database_url: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    meal = await _estimating_meal(maker, "Looks like soup.")
    state = await FoodRepo(maker).live_state(OWNER, meal)
    assert state is not None
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code == 204
        assert client.get(f"/api/food/meals/{uuid.uuid4()}/live").status_code == 404
        worker = _finish_later(database_url, meal, state.run)
        events: list[dict[str, object]] = []
        started = time.monotonic()
        with client.stream("GET", f"/api/food/meals/{meal}/live") as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            for line in resp.iter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))
                    if events[-1]["type"] == "end":
                        break
                assert time.monotonic() - started < 30
        worker.join(timeout=10)
    assert events[0] == {"type": "snapshot", "run": state.run, "text": "Looks like soup."}
    deltas = [e for e in events if e["type"] == "delta"]
    assert [(e["offset"], e["text"]) for e in deltas] == [(16, " Rice too."), (26, " Done.")]
    assert events[-1] == {"type": "end"}


async def test_a_finished_meal_streams_its_snapshot_and_ends(
    maker: async_sessionmaker[AsyncSession],
    database_url: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    meal = await _estimating_meal(maker, "All counted.")
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.food_meals SET status = 'ready' WHERE id = :m"), {"m": meal}
        )
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        with client.stream("GET", f"/api/food/meals/{meal}/live") as resp:
            events = [json.loads(x[6:]) for x in resp.iter_lines() if x.startswith("data: ")]
    assert [e["type"] for e in events] == ["snapshot", "end"]
    assert events[0]["text"] == "All counted."
