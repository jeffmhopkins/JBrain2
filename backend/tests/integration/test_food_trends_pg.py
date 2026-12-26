"""GET /api/food/trends and the agent's food and weight tools against real Postgres:
the series a PWA chart draws, and that the tools read health only where the owner
allowed it — Brain through a health chat, jerv through its by-name grant — while a
general-only chat sees nothing (FOOD_TRACKER_PLAN.md §5-6)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.foodtools import READ_FOOD_LOG, READ_WEIGHT, build_food_handlers
from jbrain.agent.loop import ToolContext
from jbrain.agent.session import read_context
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import scoped_session
from jbrain.main import create_app
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _seed(maker: async_sessionmaker, now: datetime) -> None:
    """Three days of meals (one still estimating) and weigh-ins in two units."""
    meals = [
        (now - timedelta(days=2), 600.0, "ready", "oatmeal"),
        (now - timedelta(days=2, hours=-1), 400.0, "ready", "soup"),
        (now - timedelta(days=1), 900.0, "estimating", "pizza"),
        (now, 500.0, "ready", "salad"),
    ]
    weights = [
        (now - timedelta(days=9), 184.0, "lb"),
        (now - timedelta(days=2), 183.0, "lb"),
        (now, 82.6, "kg"),
    ]
    async with scoped_session(maker, OWNER) as s:
        for at, kcal, status, name in meals:
            note = str(uuid.uuid4())
            await s.execute(
                text(
                    "INSERT INTO app.notes (id, client_id, domain_code, body)"
                    " VALUES (:id, :cid, 'health', :body)"
                ),
                {"id": note, "cid": str(uuid.uuid4()), "body": name},
            )
            meal = (
                await s.execute(
                    text(
                        "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label,"
                        " status, kcal, protein_g, carbs_g, fat_g)"
                        " VALUES (:n, :at, 'lunch', :st, :k, 10, 20, 5) RETURNING id"
                    ),
                    {"n": note, "at": at, "st": status, "k": kcal},
                )
            ).scalar_one()
            await s.execute(
                text(
                    "INSERT INTO app.food_items (meal_id, name, grams, kcal, source)"
                    " VALUES (:m, :name, 200, :k, 'model')"
                ),
                {"m": meal, "name": name, "k": kcal},
            )
        for at, value, unit in weights:
            note = str(uuid.uuid4())
            await s.execute(
                text(
                    "INSERT INTO app.notes (id, client_id, domain_code, body)"
                    " VALUES (:id, :cid, 'health', 'Weight')"
                ),
                {"id": note, "cid": str(uuid.uuid4())},
            )
            await s.execute(
                text(
                    "INSERT INTO app.weight_entries (source_note_id, measured_at, value, unit)"
                    " VALUES (:n, :at, :v, :u)"
                ),
                {"n": note, "at": at, "v": value, "u": unit},
            )


async def test_trends_series(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    now = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    await _seed(maker, now)
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        assert client.get("/api/food/trends").status_code == 401
        client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert client.get("/api/food/trends", params={"days": 3}).status_code == 422
        assert client.get("/api/food/trends", params={"days": 401}).status_code == 422
        out = client.get("/api/food/trends", params={"days": 7, "tz_offset_minutes": 0})
        assert out.status_code == 200, out.text
        body = out.json()
    assert set(body) == {"days", "weights", "weight_avg7", "unit"}
    days = body["days"]
    assert len(days) == 7 and days[-1]["date"] == now.date().isoformat()
    assert set(days[0]) == {"date", "kcal", "meals", "protein_g", "carbs_g", "fat_g"}
    by_date = {d["date"]: d for d in days}
    two_ago = by_date[(now - timedelta(days=2)).date().isoformat()]
    assert two_ago["kcal"] == 1000.0 and two_ago["meals"] == 2 and two_ago["protein_g"] == 20.0
    yesterday = by_date[(now - timedelta(days=1)).date().isoformat()]
    assert yesterday["kcal"] is None and yesterday["meals"] == 1
    assert by_date[now.date().isoformat()]["kcal"] == 500.0
    # Everything in the newest weigh-in's unit; the 9-day-old one feeds no listed row.
    assert body["unit"] == "kg"
    assert [round(w["value"], 1) for w in body["weights"]] == [83.0, 82.6]
    assert all(w["unit"] == "kg" for w in body["weights"])
    averages = {a["date"]: a["value"] for a in body["weight_avg7"]}
    # The span's first day still sees the 9-day-old weigh-in in its window.
    assert averages[days[0]["date"]] == 83.5
    assert averages[now.date().isoformat()] == 82.8


async def test_food_tools_read_only_where_the_owner_allowed(maker: async_sessionmaker) -> None:
    now = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    await _seed(maker, now)
    handlers = build_food_handlers(maker)
    window = {"from": (now - timedelta(days=6)).date().isoformat(), "to": now.date().isoformat()}

    jerv = ToolContext(
        session=read_context(OWNER.principal_id, ()), scopes=(), persona_tools=JERV_TOOLS
    )
    log = await handlers[READ_FOOD_LOG](window, jerv)
    assert "oatmeal" in log and "salad" in log and "estimate pending" in log
    weight = await handlers[READ_WEIGHT](window, jerv)
    assert "82.6 kg" in weight
    # The grant lives in the handlers: jerv's own session still reads no health row.
    async with scoped_session(maker, jerv.session) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.food_meals"))).scalar_one() == 0

    brain_health = ToolContext(
        session=read_context(OWNER.principal_id, ("health",)), scopes=("health",)
    )
    assert "oatmeal" in await handlers[READ_FOOD_LOG](window, brain_health)

    for scopes in (("general",), ()):
        brain = ToolContext(session=read_context(OWNER.principal_id, scopes), scopes=scopes)
        assert "No meals are logged" in await handlers[READ_FOOD_LOG](window, brain)
        assert "No weigh-ins" in await handlers[READ_WEIGHT](window, brain)
    # A closed allowlist that does not name the tool is no grant.
    other = ToolContext(
        session=read_context(OWNER.principal_id, ()),
        scopes=(),
        persona_tools=frozenset({"web_search"}),
    )
    assert "No meals are logged" in await handlers[READ_FOOD_LOG](window, other)
