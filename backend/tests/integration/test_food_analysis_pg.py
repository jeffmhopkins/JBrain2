"""How a meal was worked out, against real Postgres (migration 0401; FOOD_TRACKER_PLAN.md
F8b): the running account lands on the meal and stays, a line keeps the table row it was
based on, a rename drops that basis, and a new estimate starts the account over."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.db.session import scoped_session
from jbrain.food import analyze as an
from jbrain.food.logic import ItemDraft
from jbrain.food.repo import FoodRepo
from tests.integration.test_food_api_pg import _client, _run_estimates, maker  # noqa: F401
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.unit.test_food_analyze import EGGS, _item, _Library, _turn

pytestmark = [pytest.mark.integration]


async def test_the_account_and_the_basis_land_on_the_meal(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = client.post(
            "/api/food/meals",
            data={"client_id": f"m-{uuid.uuid4()}", "note": "two scrambled eggs and Cramer"},
        ).json()
        turns = [
            _turn((an.LOOKUP, {"query": "scrambled eggs"}), reasoning="Cramer means creamer."),
            _turn(
                (
                    an.SUBMIT,
                    {
                        "items": [
                            _item("scrambled eggs", 180, "USDA 171287"),
                            _item("coffee creamer", 35, None),
                        ]
                    },
                )
            ),
        ]
        await _run_estimates(maker, tmp_path, "unused", turns=turns, library=_Library([EGGS]))
        got = client.get(f"/api/food/meals/{meal['id']}").json()
        assert got["status"] == "ready"
        assert "Cramer means creamer." in got["analysis"]
        assert "› Looked up “scrambled eggs”" in got["analysis"]
        eggs, creamer = got["items"]
        assert (eggs["ref_source"], eggs["ref_name"]) == ("usda", EGGS.name)
        assert creamer["ref_source"] is None and creamer["ref_name"] is None

        # A new grams figure is still the same food; another name is not.
        kept = client.patch(f"/api/food/items/{eggs['id']}", json={"grams": 150}).json()
        assert kept["items"][0]["ref_source"] == "usda"
        moved = client.patch(f"/api/food/items/{eggs['id']}", json={"name": "omelette"}).json()
        assert moved["items"][0]["ref_source"] is None
        async with scoped_session(maker, OWNER) as s:
            row = (
                await s.execute(
                    text("SELECT ref_id, ref_name FROM app.food_items WHERE id = :i"),
                    {"i": eggs["id"]},
                )
            ).one()
            # The account's cap and a basis that is whole or absent hold in the table too.
            for sql in (
                "UPDATE app.food_meals SET analysis = repeat('x', 40001) WHERE id = :m",
                "UPDATE app.food_items SET ref_source = 'usda' WHERE meal_id = :m",
                "UPDATE app.food_items SET ref_source = 'web', ref_id = '1', ref_name = 'x'"
                " WHERE meal_id = :m",
            ):
                with pytest.raises(IntegrityError):
                    async with s.begin_nested():
                        await s.execute(text(sql), {"m": meal["id"]})
        assert tuple(row) == (None, None)
    finally:
        client.__exit__(None, None, None)


async def test_a_failed_estimate_keeps_its_account_until_the_next_one(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = client.post(
            "/api/food/meals", data={"client_id": f"m-{uuid.uuid4()}", "note": "a bar"}
        ).json()
        # The loop hands nothing in and the single call rambles: the meal fails, and says how.
        await _run_estimates(
            maker, tmp_path, "rambling", turns=[_turn(text="hmm")], library=_Library([])
        )
        failed = client.get(f"/api/food/meals/{meal['id']}").json()
        assert failed["status"] == "failed" and "one pass instead" in failed["analysis"]
        again = client.post(f"/api/food/meals/{meal['id']}/estimate")
        assert again.status_code in (200, 202), again.text
        assert client.get(f"/api/food/meals/{meal['id']}").json()["analysis"] == ""
    finally:
        client.__exit__(None, None, None)


async def test_an_earlier_run_cannot_write_into_a_new_one(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    """Try again on a meal still estimating starts another run; the first job's late
    account and lines land nowhere, and day lists leave the account out."""
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = client.post(
            "/api/food/meals", data={"client_id": f"m-{uuid.uuid4()}", "note": "toast"}
        ).json()
        repo = FoodRepo(maker)
        first = await repo.estimate_input(OWNER, meal["id"])
        assert first is not None and first.run is not None
        assert await repo.set_analysis(OWNER, meal["id"], "first run", first.run)
        assert client.post(f"/api/food/meals/{meal['id']}/estimate").status_code in (200, 202)
        assert not await repo.set_analysis(OWNER, meal["id"], "late words", first.run)
        line = ItemDraft("toast", 30, 80, 3, 15, 1, "model")
        assert await repo.apply_estimate(OWNER, meal["id"], [line], "m", run=first.run) is None
        second = await repo.estimate_input(OWNER, meal["id"])
        assert second is not None and second.run == first.run + 1
        assert await repo.set_analysis(OWNER, meal["id"], "second\x00 run", second.run)
        got = client.get(f"/api/food/meals/{meal['id']}").json()
        assert got["status"] == "estimating" and got["analysis"] == "second run"
        day = client.get("/api/food/day", params={"date": got["eaten_at"][:10]}).json()
        listed = [m for m in day["needs_review"] if m["id"] == meal["id"]]
        assert len(listed) == 1 and listed[0]["analysis"] is None
    finally:
        client.__exit__(None, None, None)
