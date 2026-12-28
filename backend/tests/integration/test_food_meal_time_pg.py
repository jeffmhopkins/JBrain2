"""Moving a meal to when it was eaten (`PUT /api/food/meals/{id}/time`) against real Postgres:
a picture chosen from the phone carries its taken time, and the review can change it. The
meal's label follows the time; its count stays; a time in the future or an unknown meal is
refused."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from tests.conftest import docker_available
from tests.integration.test_food_api_pg import ANSWER, _client, _run_estimates
from tests.integration.test_food_api_pg import maker as maker  # noqa: F401
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def test_a_meal_moves_to_when_it_was_eaten(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        # Two days back, not one: dinner at 19:30 UTC-5 lands at 00:30 UTC the next day, which
        # in the first half hour after midnight UTC is still in the future and is refused.
        yesterday = (datetime.now(UTC) - timedelta(days=2)).date()
        made = client.post(
            "/api/food/meals",
            data={
                "client_id": f"m-{uuid.uuid4()}",
                "note": "two eggs",
                # Its taken time, read off the picture: 8:10 on the phone's clock (UTC-5).
                "eaten_at": f"{yesterday}T08:10:00",
                "tz_offset_minutes": "-300",
            },
        )
        assert made.status_code == 201, made.text
        meal = made.json()
        assert meal["meal_label"] == "breakfast"
        assert meal["eaten_at"].startswith(f"{yesterday}T13:10")
        await _run_estimates(maker, tmp_path, ANSWER)
        logged = client.post(f"/api/food/meals/{meal['id']}/approve").json()

        out = client.put(
            f"/api/food/meals/{meal['id']}/time",
            json={"eaten_at": f"{yesterday}T19:30:00", "tz_offset_minutes": -300},
        )
        assert out.status_code == 200, out.text
        got = out.json()
        assert got["meal_label"] == "dinner"
        assert got["eaten_at"].startswith(f"{yesterday + timedelta(days=1)}T00:30")
        assert got["kcal"] == logged["kcal"] and got["approved_at"] == logged["approved_at"]
        assert client.get(f"/api/food/meals/{meal['id']}").json()["meal_label"] == "dinner"

        def put(mid: str, eaten_at: str, **extra: object) -> int:
            body = {"eaten_at": eaten_at, "tz_offset_minutes": -300, **extra}
            return client.put(f"/api/food/meals/{mid}/time", json=body).status_code

        ahead = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        assert put(meal["id"], ahead) == 422
        assert put(meal["id"], "soon") == 422
        # Off the calendar once shifted by its offset, before 2000, or over a year back.
        assert put(meal["id"], "0001-01-01T00:00:00", tz_offset_minutes=60) == 422
        assert put(meal["id"], "9999-12-31T23:59:00", tz_offset_minutes=-60) == 422
        assert put(meal["id"], "1999-12-31T12:00:00+00:00") == 422
        long_ago = (datetime.now(UTC) - timedelta(days=400)).isoformat()
        assert put(meal["id"], long_ago) == 422
        # The offset is required: a bare time on a guessed offset moves the meal by hours.
        no_tz = client.put(
            f"/api/food/meals/{meal['id']}/time", json={"eaten_at": f"{yesterday}T12:00:00"}
        )
        assert no_tz.status_code == 422
        assert put(str(uuid.uuid4()), f"{yesterday}T12:00:00") == 404
        # A capture's time is held to the same bounds.
        made_old = client.post(
            "/api/food/meals",
            data={"client_id": f"m-{uuid.uuid4()}", "note": "eggs", "eaten_at": long_ago},
        )
        assert made_old.status_code == 422
    finally:
        client.__exit__(None, None, None)
