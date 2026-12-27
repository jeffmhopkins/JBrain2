"""Today's "usual by now" on GET /api/food/day against real Postgres (FOOD_TRACKER_PLAN.md,
"Today, direction A"): the last 7 complete days' eaten to this hour, their burn scaled to it,
and the 7 nights and resting rates before the day. Pinned to a fixed `now` 90 days back, a
span no other test writes (and inside the year a meal time may reach back)."""

import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.food.repo import FoodRepo
from tests.conftest import docker_available
from tests.integration.test_food_api_pg import ANSWER, _client, _run_estimates
from tests.integration.test_food_api_pg import maker as maker  # noqa: F401
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

DAY = datetime.now(UTC).date() - timedelta(days=90)
NOW = datetime(DAY.year, DAY.month, DAY.day, 12, 0, tzinfo=UTC)


def _at(day: date, hour: int, minute: int = 0) -> str:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC).isoformat()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    async with scoped_session(maker, OWNER) as s:
        pid = (
            await s.execute(
                text(
                    "SELECT id FROM app.principals WHERE kind = 'owner'"
                    " ORDER BY created_at DESC LIMIT 1"
                )
            )
        ).scalar_one()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def test_the_day_carries_the_owners_own_week_at_this_hour(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        d1, d2 = DAY - timedelta(days=1), DAY - timedelta(days=2)
        made = []
        # Two eggs (ANSWER counts 180 kcal) at 8:00 on two days, and one at 18:00 on d1.
        for when in (_at(d1, 8), _at(d1, 18), _at(d2, 8)):
            out = client.post(
                "/api/food/meals",
                data={"client_id": f"m-{uuid.uuid4()}", "note": "two eggs", "eaten_at": when},
            )
            assert out.status_code == 201, out.text
            made.append(out.json()["id"])
        await _run_estimates(maker, tmp_path, ANSWER)
        for mid in made:
            assert client.post(f"/api/food/meals/{mid}/approve").status_code == 200
        kcal = client.get(f"/api/food/meals/{made[0]}").json()["kcal"]

        burned = [{"date": d1.isoformat(), "kcal": 3000}, {"date": d2.isoformat(), "kcal": 2400}]
        assert client.put("/api/food/burned", json={"days": burned}).status_code == 200
        hearts = [{"date": d1.isoformat(), "resting": 60}, {"date": d2.isoformat(), "resting": 64}]
        assert client.put("/api/food/heart", json={"days": hearts}).status_code == 200

        repo = FoodRepo(maker)
        owner = await _owner(maker)
        live = await repo.day(owner, DAY, 0, now=NOW)
        assert live.typical_at == "12:00"
        assert live.typical_eaten is not None
        # By noon each day had its 8:00 eggs only.
        assert (live.typical_eaten.avg, live.typical_eaten.days) == (kcal, 2)
        assert live.typical_burned is not None
        assert (live.typical_burned.lo, live.typical_burned.hi) == (1200.0, 1500.0)
        assert live.typical_burned.scaled is True
        assert live.resting_avg7 == 62.0
        assert live.asleep_avg7 is None

        # Looked back at from the next day, the same day compares whole days.
        whole = await repo.day(owner, DAY, 0, now=NOW + timedelta(days=1))
        assert whole.typical_at is None
        assert whole.typical_eaten is not None
        assert (whole.typical_eaten.lo, whole.typical_eaten.hi) == (kcal, 2 * kcal)
        assert whole.typical_burned is not None and whole.typical_burned.scaled is False
        assert whole.typical_burned.avg == 2700.0

        # A day whose week holds nothing has no "usual" at all, never a zero.
        empty = await repo.day(owner, DAY - timedelta(days=150), 0, now=NOW)
        assert empty.typical_eaten is None and empty.typical_burned is None
        # The route carries the fields; the favourite flag rides on every meal.
        got = client.get("/api/food/day", params={"date": d1.isoformat()}).json()
        assert "typical_eaten" in got and got["meals"][0]["favourite"] is False
    finally:
        client.__exit__(None, None, None)
