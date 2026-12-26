"""RLS isolation for the food tracker's four tables (migration 0389, CLAUDE.md rule 3).

Each row is health data in its own right: a general-only or unscoped session sees none
of them, and the WITH CHECK half refuses a general-only session writing one.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, scoped_session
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
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def seed_tracker(maker: async_sessionmaker) -> dict[str, str]:
    ids = {k: str(uuid.uuid4()) for k in ("meal_note", "weight_note", "meal", "item", "usual")}
    ids["weight"] = str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as s:
        for key, body in (("meal_note", "2 eggs"), ("weight_note", "Weight 183.4 lb")):
            await s.execute(
                text(
                    "INSERT INTO app.notes (id, client_id, domain_code, body)"
                    " VALUES (:id, :cid, 'health', :body)"
                ),
                {"id": ids[key], "cid": str(uuid.uuid4()), "body": body},
            )
        await s.execute(
            text(
                "INSERT INTO app.food_usuals (id, name, grams, kcal) VALUES (:id, :name, 250, 380)"
            ),
            {"id": ids["usual"], "name": f"oats {ids['usual']}"},
        )
        await s.execute(
            text(
                "INSERT INTO app.food_meals (id, source_note_id, eaten_at, meal_label)"
                " VALUES (:id, :nid, now(), 'breakfast')"
            ),
            {"id": ids["meal"], "nid": ids["meal_note"]},
        )
        await s.execute(
            text(
                "INSERT INTO app.food_items (id, meal_id, name, grams, kcal, source, usual_id)"
                " VALUES (:id, :mid, 'eggs', 100, 150, 'model', :uid)"
            ),
            {"id": ids["item"], "mid": ids["meal"], "uid": ids["usual"]},
        )
        await s.execute(
            text(
                "INSERT INTO app.weight_entries (id, source_note_id, measured_at, value, unit)"
                " VALUES (:id, :nid, now(), 183.4, 'lb')"
            ),
            {"id": ids["weight"], "nid": ids["weight_note"]},
        )
    return ids


async def _visible(maker: async_sessionmaker, ctx: SessionContext, table: str, row: str) -> int:
    async with scoped_session(maker, ctx) as s:
        return (
            await s.execute(text(f"SELECT count(*) FROM app.{table} WHERE id = :id"), {"id": row})
        ).scalar_one()


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ("food_meals", "meal"),
        ("food_items", "item"),
        ("food_usuals", "usual"),
        ("weight_entries", "weight"),
    ],
)
async def test_tracker_tables_enforce_the_health_firewall(
    maker: async_sessionmaker, table: str, key: str
) -> None:
    ids = await seed_tracker(maker)
    assert await _visible(maker, HEALTH_ONLY, table, ids[key]) == 1
    assert await _visible(maker, OWNER, table, ids[key]) == 1
    assert await _visible(maker, GENERAL_ONLY, table, ids[key]) == 0
    assert await _visible(maker, UNSCOPED, table, ids[key]) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO app.food_usuals (name, domain_code) VALUES ('sneaky', 'health')",
        "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label, domain_code)"
        " VALUES (:meal_note, now(), 'snack', 'health')",
        "INSERT INTO app.food_items (meal_id, name, source, domain_code)"
        " VALUES (:meal, 'sneaky', 'owner', 'health')",
        "INSERT INTO app.weight_entries (source_note_id, measured_at, value, unit, domain_code)"
        " VALUES (:meal_note, now(), 100, 'kg', 'health')",
    ],
)
async def test_with_check_blocks_a_cross_firewall_write(
    maker: async_sessionmaker, statement: str
) -> None:
    ids = await seed_tracker(maker)
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, GENERAL_ONLY) as s:
            await s.execute(text(statement), {"meal_note": ids["meal_note"], "meal": ids["meal"]})


async def test_general_only_cannot_alter_or_delete_health_rows(
    maker: async_sessionmaker,
) -> None:
    ids = await seed_tracker(maker)
    async with scoped_session(maker, GENERAL_ONLY) as s:
        for table, key in (("food_meals", "meal"), ("weight_entries", "weight")):
            gone = await s.execute(
                text(f"DELETE FROM app.{table} WHERE id = :id"), {"id": ids[key]}
            )
            assert gone.rowcount == 0  # type: ignore[attr-defined]
    assert await _visible(maker, OWNER, "food_meals", ids["meal"]) == 1
