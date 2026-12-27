"""Calories burned from Health Connect (FOOD_TRACKER_PLAN.md F3) against real Postgres:
the PUT /burned sync and its limits, burned_kcal on Today and Trends, the clear-all
DELETE, the domain firewall on `app.energy_burned` (migrations 0393 and 0395, which moved
it to `general`; CLAUDE.md rule 3), and the line read_food_log gives the model: to Jerv's
unscoped turn, and not to a chat narrowed to health."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.foodtools import READ_FOOD_LOG, build_food_handlers
from jbrain.agent.health_pass import HealthStatsPass
from jbrain.agent.loop import ToolContext
from jbrain.agent.session import read_context
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import SessionContext, scoped_session
from jbrain.food.repo import FoodRepo
from jbrain.main import create_app
from tests.conftest import docker_available
from tests.integration.test_analysis_rls import GENERAL_ONLY, HEALTH_ONLY
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    # One row per day across the whole database: start and end each test with none, so
    # neither this file nor the other food tests read another's days.
    await FoodRepo(sm).clear_burned(OWNER)
    yield sm
    await FoodRepo(sm).clear_burned(OWNER)
    await engine.dispose()


async def _client(url: str, maker: async_sessionmaker, tmp_path: Path) -> TestClient:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=url, blob_dir=str(tmp_path)))
    client = TestClient(app)
    client.__enter__()
    login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
    assert login.status_code == 204
    return client


async def test_sync_shows_on_today_and_trends_and_clears(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        today = datetime.now(UTC).date()
        yesterday = today - timedelta(days=1)
        put = client.put(
            "/api/food/burned",
            json={
                "days": [
                    {"date": yesterday.isoformat(), "kcal": 2480.44},
                    {"date": today.isoformat(), "kcal": 900},
                    # A repeat of a day in one sync: the later figure wins.
                    {"date": today.isoformat(), "kcal": 1210},
                ]
            },
        )
        assert put.status_code == 200, put.text
        assert put.json() == {"saved": 2}
        day = client.get(f"/api/food/day?date={yesterday}").json()
        assert day["burned_kcal"] == 2480.4
        assert client.get(f"/api/food/day?date={today}").json()["burned_kcal"] == 1210
        empty = client.get(f"/api/food/day?date={today - timedelta(days=5)}").json()
        assert empty["burned_kcal"] is None

        # Today's running total grows; the next sync replaces it.
        again = client.put(
            "/api/food/burned", json={"days": [{"date": today.isoformat(), "kcal": 1650}]}
        )
        assert again.json() == {"saved": 1}
        trends = client.get("/api/food/trends?days=7").json()
        burned = {d["date"]: d["burned_kcal"] for d in trends["days"]}
        assert burned[today.isoformat()] == 1650
        assert burned[yesterday.isoformat()] == 2480.4
        assert burned[(today - timedelta(days=3)).isoformat()] is None

        assert client.put("/api/food/burned", json={"days": []}).json() == {"saved": 0}
        assert client.delete("/api/food/burned").status_code == 204
        assert client.get(f"/api/food/day?date={today}").json()["burned_kcal"] is None
        # Clearing nothing is still a clear.
        assert client.delete("/api/food/burned").status_code == 204
    finally:
        client.__exit__(None, None, None)


async def test_a_windowed_sync_drops_days_the_phone_no_longer_reports(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        days = {f"2026-12-{d}": 2000 + d for d in (20, 21, 22, 23)}
        first = client.put(
            "/api/food/burned",
            json={"days": [{"date": k, "kcal": v} for k, v in days.items()]},
        )
        assert first.json() == {"saved": 4}
        # The watch's record for the 21st was deleted; the 23rd lies outside this window.
        again = client.put(
            "/api/food/burned",
            json={
                "from": "2026-12-20",
                "to": "2026-12-22",
                "days": [
                    {"date": "2026-12-20", "kcal": 2100},
                    {"date": "2026-12-22", "kcal": 2022},
                ],
            },
        )
        assert again.status_code == 200, again.text
        assert again.json() == {"saved": 2}
        left = await FoodRepo(maker).burned_between(OWNER, date(2026, 12, 1), date(2026, 12, 31))
        assert left == {
            date(2026, 12, 20): 2100.0,
            date(2026, 12, 22): 2022.0,
            date(2026, 12, 23): 2023.0,
        }
        # An empty sync over a window says the phone holds nothing there.
        empty = client.put(
            "/api/food/burned", json={"from": "2026-12-22", "to": "2026-12-23", "days": []}
        )
        assert empty.json() == {"saved": 0}
        left = await FoodRepo(maker).burned_between(OWNER, date(2026, 12, 1), date(2026, 12, 31))
        assert left == {date(2026, 12, 20): 2100.0}
        # Without a window the sync only adds: the PWA's backfill of old days relies on it, since
        # a day Health Connect has since aged out is still a day the watch counted.
        old = {"days": [{"date": "2026-11-02", "kcal": 1900}]}
        added = client.put("/api/food/burned", json=old)
        assert added.json() == {"saved": 1}
        assert client.put("/api/food/burned", json={"days": []}).json() == {"saved": 0}
        left = await FoodRepo(maker).burned_between(OWNER, date(2026, 11, 1), date(2026, 12, 31))
        assert left == {date(2026, 11, 2): 1900.0, date(2026, 12, 20): 2100.0}
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize(
    "body",
    [
        {"from": "2026-12-20", "days": []},
        {"to": "2026-12-20", "days": []},
        {"from": "2026-12-22", "to": "2026-12-20", "days": []},
        {"from": "2025-01-01", "to": "2026-12-20", "days": []},
        {"from": "2026-12-20", "to": "2026-12-21", "days": [{"date": "2026-12-25", "kcal": 1}]},
    ],
)
async def test_a_bad_window_is_refused_and_deletes_nothing(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
    body: dict[str, object],
) -> None:
    await FoodRepo(maker).save_burned(OWNER, [(date(2026, 12, 20), 2000.0)])
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.put("/api/food/burned", json=body).status_code == 422
        left = await FoodRepo(maker).burned_between(OWNER, date(2026, 12, 1), date(2026, 12, 31))
        assert left == {date(2026, 12, 20): 2000.0}
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize(
    "days",
    [
        [{"date": "2026-12-20", "kcal": 20001}],
        [{"date": "2026-12-20", "kcal": -1}],
        [{"date": "not a day", "kcal": 100}],
        [{"kcal": 100}],
        [
            {"date": (date(2026, 1, 1) + timedelta(days=i)).isoformat(), "kcal": 1}
            for i in range(401)
        ],
    ],
)
async def test_sync_refuses_nonsense(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
    days: list[dict[str, object]],
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.put("/api/food/burned", json={"days": days}).status_code == 422
        async with scoped_session(maker, OWNER) as s:
            count = (await s.execute(text("SELECT count(*) FROM app.energy_burned"))).scalar_one()
        assert count == 0
    finally:
        client.__exit__(None, None, None)


async def test_the_owner_alone_may_sync(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as anonymous:
        body = {"days": [{"date": "2026-12-20", "kcal": 100}]}
        assert anonymous.put("/api/food/burned", json=body).status_code == 401
        assert anonymous.delete("/api/food/burned").status_code == 401


async def _seed(maker: async_sessionmaker) -> str:
    async with scoped_session(maker, OWNER) as s:
        return str(
            (
                await s.execute(
                    text(
                        "INSERT INTO app.energy_burned (day, kcal) VALUES ('2026-12-20', 2400)"
                        " RETURNING id"
                    )
                )
            ).scalar_one()
        )


async def _visible(maker: async_sessionmaker, ctx: SessionContext) -> int:
    async with scoped_session(maker, ctx) as s:
        return (await s.execute(text("SELECT count(*) FROM app.energy_burned"))).scalar_one()


async def test_energy_burned_holds_to_its_domain(maker: async_sessionmaker) -> None:
    row = await _seed(maker)
    assert await _visible(maker, OWNER) == 1
    assert await _visible(maker, GENERAL_ONLY) == 1
    assert await _visible(maker, HEALTH_ONLY) == 0
    assert await _visible(maker, UNSCOPED) == 0
    async with scoped_session(maker, HEALTH_ONLY) as s:
        changed = await s.execute(
            text("UPDATE app.energy_burned SET kcal = 0 WHERE id = :id"), {"id": row}
        )
        gone = await s.execute(text("DELETE FROM app.energy_burned"))
        assert changed.rowcount == 0  # type: ignore[attr-defined]
        assert gone.rowcount == 0  # type: ignore[attr-defined]
    # The repo's clear, under a scope without general, clears nothing.
    assert await FoodRepo(maker).clear_burned(HEALTH_ONLY) == 0
    assert await _visible(maker, OWNER) == 1


@pytest.mark.parametrize(
    ("ctx", "statement"),
    [
        (
            HEALTH_ONLY,
            "INSERT INTO app.energy_burned (day, kcal, domain_code)"
            " VALUES ('2026-12-21', 100, 'general')",
        ),
        (GENERAL_ONLY, "UPDATE app.energy_burned SET domain_code = 'health'"),
    ],
)
async def test_with_check_blocks_a_write_across_the_firewall(
    maker: async_sessionmaker, ctx: SessionContext, statement: str
) -> None:
    await _seed(maker)
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, ctx) as s:
            await s.execute(text(statement))


async def test_a_health_only_sync_cannot_write(maker: async_sessionmaker) -> None:
    with pytest.raises(ProgrammingError):
        await FoodRepo(maker).save_burned(HEALTH_ONLY, [(date(2026, 12, 20), 100.0)])


async def test_read_food_log_gives_burned_to_jerv_and_not_to_a_health_chat(
    maker: async_sessionmaker,
) -> None:
    today = datetime.now(UTC).date()
    await FoodRepo(maker).save_burned(OWNER, [(today - timedelta(days=1), 2480.0)])
    handlers = build_food_handlers(maker)
    window = {"from": (today - timedelta(days=2)).isoformat(), "to": today.isoformat()}
    jerv = ToolContext(
        session=read_context(OWNER.principal_id, ()),
        scopes=(),
        persona_tools=JERV_TOOLS,
        health_stats=HealthStatsPass(allowed=True),
    )
    log = await handlers[READ_FOOD_LOG](window, jerv)
    assert "burned 2480 kcal" in log and "Average burned 2480 kcal/day" in log
    health = ToolContext(
        session=read_context(OWNER.principal_id, ("health",)),
        scopes=("health",),
        health_stats=HealthStatsPass(allowed=True),
    )
    assert "burned" not in await handlers[READ_FOOD_LOG](window, health)
