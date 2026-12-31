"""A whole meal's portion scaled at once, against real Postgres (FOOD_TRACKER_PLAN.md F9d):
every line moves by the same factor with no model call, the owner's fixes and the leftovers'
served amounts scale with the rest, it sets back to 1, and it waits for a pass over the lines."""

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from tests.conftest import docker_available
from tests.integration.test_food_adjust_pg import _adjust, _logged, _run_adjusts
from tests.integration.test_food_after_photo_pg import (
    HALF_THE_EGGS,
    _after,
    _new_meal,
    _run_leftovers,
)
from tests.integration.test_food_api_pg import (
    ANSWER,
    _client,
    _run_estimates,
    maker,  # noqa: F401
)
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def test_a_portion_scales_every_line_together_and_sets_back(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        url = f"/api/food/meals/{meal['id']}/portion"
        # Nothing counted yet, so nothing to scale; out of range is refused at the door.
        assert client.put(url, json={"portion": 1.5}).status_code == 409
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.put(url, json={"portion": 5}).status_code == 422
        assert client.put(url, json={"portion": 0.1}).status_code == 422
        # A waiting meal scales too: it is still the owner's to approve.
        eggs_id = client.get(f"/api/food/meals/{meal['id']}").json()["items"][0]["id"]
        client.patch(f"/api/food/items/{eggs_id}", json={"grams": 120})

        up = client.put(url, json={"portion": 1.5}).json()
        assert up["portion"] == 1.5
        eggs, toast = up["items"]
        # The owner's fix scales with the rest and stays theirs.
        assert (eggs["grams"], eggs["kcal"], eggs["source"]) == (180.0, 324.0, "owner")
        assert (toast["grams"], toast["kcal"], toast["protein_g"]) == (60.0, 165.0, 6.0)
        assert up["kcal"] == 489.0

        back = client.put(url, json={"portion": 1}).json()
        assert back["portion"] == 1.0
        assert [(i["grams"], i["kcal"]) for i in back["items"]] == [(120.0, 216.0), (40.0, 110.0)]
        # A line the owner sets after a portion is what they ate: the portion starts at 1.
        client.put(url, json={"portion": 2})
        after_fix = client.patch(f"/api/food/items/{eggs_id}", json={"grams": 150}).json()
        assert after_fix["portion"] == 1.0 and after_fix["items"][0]["grams"] == 150.0
        # A portion that would pass a line's limit is refused, never clamped out of ratio.
        assert client.put(url, json={"portion": 4}).status_code == 200
        client.patch(f"/api/food/items/{eggs_id}", json={"kcal": 1500})
        assert client.put(url, json={"portion": 4}).status_code == 409
        # A retyped description counts it afresh, at 1.
        client.put(url, json={"portion": 2})
        client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "eggs and toast"})
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["portion"] == 1.0
    finally:
        client.__exit__(None, None, None)


async def test_a_portion_scales_what_was_served_and_waits_for_passes(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = await _logged(client, maker, tmp_path)
        url = f"/api/food/meals/{meal['id']}/portion"
        _after(client, meal["id"])
        # The after photo's pass reads the lines: the portion waits for it.
        assert client.put(url, json={"portion": 2}).status_code == 409
        await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        doubled = client.put(url, json={"portion": 2}).json()
        eggs, toast = doubled["items"]
        # Half of twice the eggs: what was served doubles, the share left stays.
        assert (eggs["served_grams"], eggs["left_share"], eggs["kcal"]) == (200.0, 0.5, 180.0)
        assert toast["kcal"] == 220.0 and doubled["kcal"] == 400.0

        # A correction's answer is of the lines as read: the portion waits for it too.
        _adjust(client, meal["id"], "whole wheat toast")
        assert client.put(url, json={"portion": 1}).status_code == 409
        await _run_adjusts(maker, tmp_path, {"items": [], "summary": ""})
        assert client.put(url, json={"portion": 1}).json()["kcal"] == 200.0
    finally:
        client.__exit__(None, None, None)
