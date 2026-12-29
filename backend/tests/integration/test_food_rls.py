"""RLS isolation for the tracker's tables (migrations 0390, 0394, 0395; CLAUDE.md rule 3).

Since wave F5 every row is the owner's `general` personal statistics, not a medical
record: a health-only or unscoped session sees none of them, and the WITH CHECK half
refuses a health-only session writing one. The firewall is the same policy either way;
only the domain the rows live in moved.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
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
    ids = {
        k: str(uuid.uuid4())
        for k in (
            "meal_note",
            "weight_note",
            "meal",
            "item",
            "usual",
            "fav",
            "fav_item",
            "weight",
            "sleep",
            "heart",
        )
    }
    # heart_daily holds one row a day; a random day over most of the calendar keeps reseeds
    # apart (30,000 days let two of a run's ~50 seeds collide a few percent of the time).
    day = date(1, 1, 1) + timedelta(days=uuid.UUID(ids["heart"]).int % 3_600_000)
    async with scoped_session(maker, OWNER) as s:
        for key, body in (("meal_note", "2 eggs"), ("weight_note", "Weight 183.4 lb")):
            await s.execute(
                text(
                    "INSERT INTO app.notes (id, client_id, domain_code, body)"
                    " VALUES (:id, :cid, 'general', :body)"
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
        await s.execute(
            text("INSERT INTO app.food_favourites (id, name) VALUES (:id, :name)"),
            {"id": ids["fav"], "name": f"coffee {ids['fav']}"},
        )
        await s.execute(
            text(
                "INSERT INTO app.food_favourite_items (id, favourite_id, name, grams, kcal)"
                " VALUES (:id, :fid, 'coffee', 350, 40)"
            ),
            {"id": ids["fav_item"], "fid": ids["fav"]},
        )
        await s.execute(
            text(
                "INSERT INTO app.sleep_sessions (id, hc_id, night, start_at, end_at, stages)"
                " VALUES (:id, :hc, current_date, now() - interval '8 hours', now(), '[]')"
            ),
            {"id": ids["sleep"], "hc": ids["sleep"]},
        )
        await s.execute(
            text("INSERT INTO app.heart_daily (id, day, resting_bpm) VALUES (:id, :day, 58)"),
            {"id": ids["heart"], "day": day},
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
        ("food_favourites", "fav"),
        ("food_favourite_items", "fav_item"),
        ("sleep_sessions", "sleep"),
        ("heart_daily", "heart"),
    ],
)
async def test_tracker_tables_hold_to_their_domain(
    maker: async_sessionmaker, table: str, key: str
) -> None:
    ids = await seed_tracker(maker)
    assert await _visible(maker, GENERAL_ONLY, table, ids[key]) == 1
    assert await _visible(maker, OWNER, table, ids[key]) == 1
    assert await _visible(maker, HEALTH_ONLY, table, ids[key]) == 0
    assert await _visible(maker, UNSCOPED, table, ids[key]) == 0
    device = SessionContext(principal_id=str(uuid.uuid4()), principal_kind="device_key")
    assert await _visible(maker, device, table, ids[key]) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO app.food_usuals (name, domain_code) VALUES ('sneaky', 'general')",
        "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label, domain_code)"
        " VALUES (:meal_note, now(), 'snack', 'general')",
        "INSERT INTO app.food_items (meal_id, name, source, domain_code)"
        " VALUES (:meal, 'sneaky', 'owner', 'general')",
        "INSERT INTO app.weight_entries (source_note_id, measured_at, value, unit, domain_code)"
        " VALUES (:meal_note, now(), 100, 'kg', 'general')",
        "INSERT INTO app.food_favourites (name, domain_code) VALUES ('sneaky', 'general')",
        "INSERT INTO app.food_favourite_items (favourite_id, name, domain_code)"
        " VALUES (:fav, 'sneaky', 'general')",
        "INSERT INTO app.sleep_sessions (hc_id, night, start_at, end_at, stages, domain_code)"
        " VALUES ('sneaky', current_date, now() - interval '1 hour', now(), '[]', 'general')",
        "INSERT INTO app.heart_daily (day, resting_bpm, domain_code)"
        " VALUES ('1990-01-01', 60, 'general')",
    ],
)
async def test_with_check_blocks_a_cross_firewall_write(
    maker: async_sessionmaker, statement: str
) -> None:
    ids = await seed_tracker(maker)
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, HEALTH_ONLY) as s:
            await s.execute(
                text(statement),
                {"meal_note": ids["meal_note"], "meal": ids["meal"], "fav": ids["fav"]},
            )


async def test_health_only_cannot_alter_or_delete_general_rows(
    maker: async_sessionmaker,
) -> None:
    ids = await seed_tracker(maker)
    async with scoped_session(maker, HEALTH_ONLY) as s:
        for table, key in (("food_meals", "meal"), ("weight_entries", "weight")):
            gone = await s.execute(
                text(f"DELETE FROM app.{table} WHERE id = :id"), {"id": ids[key]}
            )
            assert gone.rowcount == 0  # type: ignore[attr-defined]
    assert await _visible(maker, OWNER, "food_meals", ids["meal"]) == 1


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ("food_meals", "meal"),
        ("food_items", "item"),
        ("food_usuals", "usual"),
        ("weight_entries", "weight"),
        ("food_favourites", "fav"),
        ("food_favourite_items", "fav_item"),
        ("sleep_sessions", "sleep"),
        ("heart_daily", "heart"),
    ],
)
async def test_general_only_cannot_relabel_a_row_out_of_general(
    maker: async_sessionmaker, table: str, key: str
) -> None:
    ids = await seed_tracker(maker)
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, GENERAL_ONLY) as s:
            await s.execute(
                text(f"UPDATE app.{table} SET domain_code = 'health' WHERE id = :id"),
                {"id": ids[key]},
            )


@pytest.mark.parametrize(
    ("table", "key", "assignment"),
    [
        ("food_items", "item", "kcal = 0"),
        ("food_usuals", "usual", "kcal = 0"),
        ("food_meals", "meal", "kcal = 0"),
        ("weight_entries", "weight", "value = 100"),
        ("food_favourites", "fav", "times_used = 9"),
        ("food_favourite_items", "fav_item", "kcal = 0"),
        ("sleep_sessions", "sleep", "asleep_min = 0"),
        ("heart_daily", "heart", "resting_bpm = 99"),
    ],
)
async def test_health_only_update_and_delete_touch_nothing(
    maker: async_sessionmaker, table: str, key: str, assignment: str
) -> None:
    ids = await seed_tracker(maker)
    async with scoped_session(maker, HEALTH_ONLY) as s:
        changed = await s.execute(
            text(f"UPDATE app.{table} SET {assignment} WHERE id = :id"), {"id": ids[key]}
        )
        gone = await s.execute(text(f"DELETE FROM app.{table} WHERE id = :id"), {"id": ids[key]})
        assert changed.rowcount == 0  # type: ignore[attr-defined]
        assert gone.rowcount == 0  # type: ignore[attr-defined]
    assert await _visible(maker, OWNER, table, ids[key]) == 1


async def test_a_health_item_cannot_join_a_general_meal(maker: async_sessionmaker) -> None:
    """The composite (meal_id, domain_code) key holds a line to its meal's domain, so a
    health-scoped writer cannot hang a readable line off a general meal."""
    ids = await seed_tracker(maker)
    with pytest.raises((ProgrammingError, IntegrityError)):
        async with scoped_session(maker, HEALTH_ONLY) as s:
            await s.execute(
                text(
                    "INSERT INTO app.food_items (meal_id, name, source, domain_code)"
                    " VALUES (:meal, 'sneaky', 'owner', 'health')"
                ),
                {"meal": ids["meal"]},
            )
    # Not even the full owner may write a line whose domain differs from its meal's.
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text(
                    "INSERT INTO app.food_items (meal_id, name, source, domain_code)"
                    " VALUES (:meal, 'stray', 'owner', 'health')"
                ),
                {"meal": ids["meal"]},
            )


async def test_moving_a_meal_carries_its_items(maker: async_sessionmaker) -> None:
    ids = await seed_tracker(maker)
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.food_meals SET domain_code = 'health' WHERE id = :id"),
            {"id": ids["meal"]},
        )
    assert await _visible(maker, HEALTH_ONLY, "food_items", ids["item"]) == 1
    assert await _visible(maker, GENERAL_ONLY, "food_items", ids["item"]) == 0


async def test_a_health_line_cannot_join_a_general_favourite(maker: async_sessionmaker) -> None:
    """As a meal's lines: the composite key holds a favorite's line to its domain."""
    ids = await seed_tracker(maker)
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text(
                    "INSERT INTO app.food_favourite_items (favourite_id, name, domain_code)"
                    " VALUES (:fav, 'stray', 'health')"
                ),
                {"fav": ids["fav"]},
            )


async def test_the_day_s_latest_weigh_in_stays_behind_the_firewall(
    maker: async_sessionmaker,
) -> None:
    """The row's last weigh-in on a day without one reads under the caller's own scope."""
    from jbrain.food.repo import FoodRepo

    await seed_tracker(maker)
    later = date.today() + timedelta(days=2)
    repo = FoodRepo(maker)
    owner = await repo.day(OWNER, later, 0)
    assert owner.weight is None and owner.weight_latest is not None
    assert owner.weight_latest.value == 183.4
    for ctx in (HEALTH_ONLY, UNSCOPED):
        assert (await repo.day(ctx, later, 0)).weight_latest is None
