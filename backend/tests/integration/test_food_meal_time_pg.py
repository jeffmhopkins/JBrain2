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
        yesterday = (datetime.now(UTC) - timedelta(days=1)).date()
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

        ahead = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        future = client.put(f"/api/food/meals/{meal['id']}/time", json={"eaten_at": ahead})
        assert future.status_code == 422
        bad = client.put(f"/api/food/meals/{meal['id']}/time", json={"eaten_at": "soon"})
        assert bad.status_code == 422
        missing = client.put(
            f"/api/food/meals/{uuid.uuid4()}/time", json={"eaten_at": f"{yesterday}T12:00:00"}
        )
        assert missing.status_code == 404
    finally:
        client.__exit__(None, None, None)
