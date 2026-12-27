"""GET /api/food/trends and the agent's tracker tools against real Postgres: the series a
PWA chart draws, and that the tools read the owner's `general` statistics from any owner
turn with no scopes of its own — Jerv's, a spoken one, a task run's — while a chat
narrowed away from `general` and every health row stay out of reach (FOOD_TRACKER_PLAN.md
§5-6, wave F5)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import model_calls
from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.foodtools import (
    READ_FOOD_LOG,
    READ_HEART_RATE,
    READ_SLEEP,
    READ_WEIGHT,
    build_food_handlers,
)
from jbrain.agent.health_pass import HealthStatsPass
from jbrain.agent.loop import AgentLoop, ToolContext, ToolOutput
from jbrain.agent.session import read_context
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import scoped_session
from jbrain.llm import (
    FakeLlmClient,
    LlmRouter,
    LlmTurn,
    LlmUsage,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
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
                    " VALUES (:id, :cid, 'general', :body)"
                ),
                {"id": note, "cid": str(uuid.uuid4()), "body": name},
            )
            meal = (
                await s.execute(
                    text(
                        "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label,"
                        " status, kcal, protein_g, carbs_g, fat_g, approved_at)"
                        " VALUES (:n, :at, 'lunch', :st, :k, 10, 20, 5, now()) RETURNING id"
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
                    " VALUES (:id, :cid, 'general', 'Weight')"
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
        night = (now - timedelta(days=1)).date()
        await s.execute(
            text(
                "INSERT INTO app.sleep_sessions (hc_id, night, start_at, end_at, asleep_min,"
                " awake_min, light_min, deep_min, rem_min, stages)"
                " VALUES ('s1', :night, :a, :b, 450, 30, 250, 100, 100, '[]')"
                " ON CONFLICT DO NOTHING"
            ),
            {"night": night, "a": now - timedelta(hours=20), "b": now - timedelta(hours=12)},
        )
        await s.execute(
            text(
                "INSERT INTO app.heart_daily (day, resting_bpm, min_bpm, avg_bpm, max_bpm)"
                " VALUES (:d, 58, 50, 70, 150) ON CONFLICT DO NOTHING"
            ),
            {"d": now.date()},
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
    assert set(days[0]) == {
        "date",
        "kcal",
        "meals",
        "protein_g",
        "carbs_g",
        "fat_g",
        "burned_kcal",
        "asleep_min",
        "deep_min",
        "light_min",
        "rem_min",
        "awake_min",
        "resting_bpm",
    }
    by_date = {d["date"]: d for d in days}
    two_ago = by_date[(now - timedelta(days=2)).date().isoformat()]
    assert two_ago["kcal"] == 1000.0 and two_ago["meals"] == 2 and two_ago["protein_g"] == 20.0
    yesterday = by_date[(now - timedelta(days=1)).date().isoformat()]
    assert yesterday["kcal"] is None and yesterday["meals"] == 1
    assert by_date[now.date().isoformat()]["kcal"] == 500.0
    # Each series is filed under the date the box was sent: the night, and the day.
    assert yesterday["asleep_min"] == 450 and two_ago["asleep_min"] is None
    assert by_date[now.date().isoformat()]["resting_bpm"] == 58
    # Everything in the newest weigh-in's unit; the 9-day-old one feeds no listed row.
    assert body["unit"] == "kg"
    assert [round(w["value"], 1) for w in body["weights"]] == [83.0, 82.6]
    assert all(w["unit"] == "kg" for w in body["weights"])
    averages = {a["date"]: a["value"] for a in body["weight_avg7"]}
    # The span's first day still sees the 9-day-old weigh-in in its window.
    assert averages[days[0]["date"]] == 83.5
    assert averages[now.date().isoformat()] == 82.8


async def test_tracker_tools_read_general_for_any_owner_turn(maker: async_sessionmaker) -> None:
    now = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    await _seed(maker, now)
    await _health_rows(maker, now)
    handlers = build_food_handlers(maker)
    window = {"from": (now - timedelta(days=6)).date().isoformat(), "to": now.date().isoformat()}

    # Jerv's, a spoken turn's and a task run's session: the owner with no scopes.
    jerv = ToolContext(
        session=read_context(OWNER.principal_id, ()),
        scopes=(),
        persona_tools=JERV_TOOLS,
        health_stats=HealthStatsPass(allowed=True),
    )
    log = await handlers[READ_FOOD_LOG](window, jerv)
    assert "oatmeal" in log and "salad" in log and "estimate pending" in log
    assert "health-lasagna" not in log
    assert "82.6 kg" in await handlers[READ_WEIGHT](window, jerv)
    words = await handlers[READ_SLEEP](window, jerv)
    assert isinstance(words, ToolOutput) and "7h 30m" in words
    assert words.view is None  # no card unless Jerv asks for one
    carded = await handlers[READ_SLEEP]({**window, "card": True}, jerv)
    assert isinstance(carded, ToolOutput) and carded.view is not None
    assert carded.view.view == "bar_chart"
    assert "58 bpm" in await handlers[READ_HEART_RATE](window, jerv)
    # The widening lives in the handlers: the turn's own session still reads nothing.
    async with scoped_session(maker, jerv.session) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.food_meals"))).scalar_one() == 0

    general = ToolContext(
        session=read_context(OWNER.principal_id, ("general",)),
        scopes=("general",),
        health_stats=HealthStatsPass(allowed=True),
    )
    assert "oatmeal" in await handlers[READ_FOOD_LOG](window, general)

    # A chat narrowed to health reads as itself, never widened: none of the statistics.
    health = ToolContext(
        session=read_context(OWNER.principal_id, ("health",)),
        scopes=("health",),
        health_stats=HealthStatsPass(allowed=True),
    )
    assert "oatmeal" not in await handlers[READ_FOOD_LOG](window, health)
    assert "No weigh-ins" in await handlers[READ_WEIGHT](window, health)
    assert "No sleep" in await handlers[READ_SLEEP](window, health)


TOOLS_DIR = Path(__file__).parents[2] / "src" / "jbrain" / "agent" / "tools"


async def _health_rows(maker: async_sessionmaker, now: datetime) -> None:
    """A meal row the owner keeps in health: no unscoped owner turn may reach it."""
    async with scoped_session(maker, OWNER) as s:
        note = str(uuid.uuid4())
        await s.execute(
            text(
                "INSERT INTO app.notes (id, client_id, domain_code, body)"
                " VALUES (:id, :cid, 'health', 'health-lasagna')"
            ),
            {"id": note, "cid": str(uuid.uuid4())},
        )
        await s.execute(
            text(
                "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label, status,"
                " kcal, domain_code, approved_at)"
                " VALUES (:n, :at, 'lunch', 'estimating', 0, 'health', now())"
            ),
            {"n": note, "at": now - timedelta(hours=1)},
        )


async def _loop_reads(
    maker: async_sessionmaker,
    window: dict[str, str],
    tools_allow: frozenset[str] | None,
    *,
    tool: str = READ_FOOD_LOG,
    spoken: bool = False,
    allowed: bool = True,
) -> str:
    """One fake-model turn that calls a tracker tool, through the real loop and sidecar, on
    the empty-scope owner session a non-KB persona's turn runs under. Returns what the tool
    handed the model."""
    fake = FakeLlmClient(
        turns=[
            LlmTurn("", (ToolCall("c1", tool, window),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
        ]
    )
    router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
    handlers = build_food_handlers(maker)
    registry = ToolRegistry(
        [
            RegisteredTool(toolfile=load_tool(TOOLS_DIR / f"{name}.tool"), handler=handler)
            for name, handler in handlers.items()
        ]
    )
    loop = AgentLoop(router, registry)
    loop.speak_aloud(spoken)
    loop.allow_health_stats(HealthStatsPass(allowed=allowed, can_ask=not spoken))
    # The router logs each call through a process-wide writer; point it at this loop's engine.
    model_calls.configure(maker, source="test")
    try:
        await loop.run(
            session=read_context(OWNER.principal_id, ()),
            scopes=(),
            conversation=[UserMessage(text="how have I been eating?")],
            tools_allow=tools_allow,
        )
    finally:
        model_calls.reset()
    sent = fake.converse_calls[1]["messages"][-1]
    assert isinstance(sent, ToolResultMessage)
    return sent.results[0].content


async def test_through_the_loop_every_owner_turn_reads_the_statistics_and_no_health(
    maker: async_sessionmaker,
) -> None:
    now = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    await _seed(maker, now)
    await _health_rows(maker, now)
    window = {"from": (now - timedelta(days=6)).date().isoformat(), "to": now.date().isoformat()}

    jerv = await _loop_reads(maker, window, JERV_TOOLS)
    assert "oatmeal" in jerv and "salad" in jerv
    assert "health-lasagna" not in jerv
    # A task run offers its tools as an allowlist of names; an unrestricted turn has none.
    curator = await _loop_reads(maker, window, None)
    assert "oatmeal" in curator and "health-lasagna" not in curator

    # The desk panel speaks the answer: it is the real one now, not a refusal.
    spoken = await _loop_reads(maker, window, JERV_TOOLS, spoken=True)
    assert "oatmeal" in spoken and "health-lasagna" not in spoken
    assert "7h 30m" in await _loop_reads(maker, window, JERV_TOOLS, tool=READ_SLEEP, spoken=True)
    assert "58 bpm" in await _loop_reads(maker, window, JERV_TOOLS, tool=READ_HEART_RATE)
    # The chat's Health statistics switch off, aloud: nobody can tap a card, so it says why.
    off = await _loop_reads(maker, window, JERV_TOOLS, spoken=True, allowed=False)
    assert "oatmeal" not in off and "Health statistics" in off
