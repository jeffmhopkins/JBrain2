"""Sleep and heart rate from Health Connect (FOOD_TRACKER_PLAN.md F5) against real
Postgres: the PUT /sleep and /heart syncs and their limits, last night and the resting
rate on Today, the Slept and resting series on Trends, the Log's sleep filter, and the
clear-all DELETEs."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from tests.conftest import docker_available
from tests.integration.test_food_api_pg import _client
from tests.integration.test_food_api_pg import maker as maker  # noqa: F401
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

TODAY = datetime.now(UTC).date()
YESTERDAY = TODAY - timedelta(days=1)


def _at(day: date, hour: int, minute: int = 0) -> str:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC).isoformat()


def _night(hc_id: str, night: date, **extra: object) -> dict:
    """23:00 the evening before `night` to 07:00 on it, with 30 awake minutes in stages."""
    eve = night - timedelta(days=1)
    return {
        "id": hc_id,
        "night": night.isoformat(),
        "start": _at(eve, 23),
        "end": _at(night, 7),
        "stages": [
            {"start": _at(eve, 23), "end": _at(night, 1), "stage": "light"},
            {"start": _at(night, 1), "end": _at(night, 3), "stage": "deep"},
            {"start": _at(night, 3), "end": _at(night, 3, 30), "stage": "awake"},
            {"start": _at(night, 3, 30), "end": _at(night, 5), "stage": "rem"},
            {"start": _at(night, 5), "end": _at(night, 7), "stage": "light"},
        ],
        "source": "com.watch.app",
        **extra,
    }


async def test_sleep_sync_shows_on_today_trends_and_the_log_and_clears(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.delete("/api/food/sleep").status_code == 204
        window = {"from": (TODAY - timedelta(days=29)).isoformat(), "to": TODAY.isoformat()}
        nap = {
            "id": "nap",
            "night": TODAY.isoformat(),
            "start": _at(TODAY, 13),
            "end": _at(TODAY, 13, 40),
        }
        body = {"sessions": [_night("n1", TODAY), nap, _night("n0", YESTERDAY)], **window}
        put = client.put("/api/food/sleep", json=body)
        assert put.status_code == 200, put.text
        assert put.json() == {"saved": 3}

        day = client.get("/api/food/day", params={"date": TODAY.isoformat()}).json()
        night = day["sleep"]
        # Light 4h, deep 2h, REM 1h30, plus the 40-minute nap with no stages.
        assert night["asleep_min"] == 450 + 40 and night["awake_min"] == 30
        assert (night["light_min"], night["deep_min"], night["rem_min"]) == (240, 120, 90)
        assert night["sessions"] == 2 and night["source"] == "com.watch.app"
        # The stages bar draws the longest session, not the nap.
        assert len(night["stages"]) == 5
        assert night["start_at"].startswith((TODAY - timedelta(days=1)).isoformat())

        trends = client.get("/api/food/trends", params={"days": 7}).json()
        slept = {d["date"]: d["asleep_min"] for d in trends["days"]}
        assert slept[TODAY.isoformat()] == 490 and slept[YESTERDAY.isoformat()] == 450
        # The night sheet's comparison reads each night's stages from the same rows.
        row = next(d for d in trends["days"] if d["date"] == TODAY.isoformat())
        assert (row["light_min"], row["deep_min"], row["rem_min"], row["awake_min"]) == (
            240,
            120,
            90,
            30,
        )

        log = client.get("/api/food/log", params={"days": 14, "kinds": "sleep"}).json()
        assert [d["date"] for d in log["days"]] == [TODAY.isoformat(), YESTERDAY.isoformat()]
        assert all(d["meals"] == [] and d["weights"] == [] for d in log["days"])

        # The watch rewrote last night and dropped the nap: the window's resend says so.
        rewritten = _night("n1", TODAY, start=_at(TODAY, 0))
        again = client.put("/api/food/sleep", json={"sessions": [rewritten], **window})
        assert again.json() == {"saved": 1}
        day = client.get("/api/food/day", params={"date": TODAY.isoformat()}).json()
        assert day["sleep"]["sessions"] == 1
        # Outside the window nothing is touched: yesterday is gone only because it was in it.
        assert (
            client.get("/api/food/day", params={"date": YESTERDAY.isoformat()}).json()["sleep"]
            is None
        )

        # A sync with no window only adds.
        old = TODAY - timedelta(days=200)
        assert client.put("/api/food/sleep", json={"sessions": [_night("old", old)]}).json() == {
            "saved": 1
        }
        assert client.get("/api/food/day", params={"date": TODAY.isoformat()}).json()["sleep"]

        assert client.delete("/api/food/sleep").status_code == 204
        assert (
            client.get("/api/food/day", params={"date": TODAY.isoformat()}).json()["sleep"] is None
        )
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize(
    "body",
    [
        # Ends before it starts, or runs past a day: a recording left on, not a night.
        {"sessions": [{**_night("x", TODAY), "end": _at(TODAY - timedelta(days=1), 22)}]},
        {"sessions": [{**_night("x", TODAY), "start": _at(TODAY - timedelta(days=2), 6)}]},
        {"sessions": [{**_night("x", TODAY), "id": ""}]},
        # Whitespace alone is no id: a 422, not the table's not-blank CHECK as a 500.
        {"sessions": [{**_night("x", TODAY), "id": "   "}]},
        {"sessions": [{**_night("x", TODAY), "id": "x" * 201}]},
        {
            "sessions": [
                {
                    **_night("x", TODAY),
                    "stages": [{"start": _at(TODAY, 1), "end": _at(TODAY, 2), "stage": "dreaming"}],
                }
            ]
        },
        {"sessions": [{**_night("x", TODAY), "stages": [_night("x", TODAY)["stages"][0]] * 301}]},
        # from and to come together, cover at most 400 days, and hold every night sent.
        {"sessions": [], "from": TODAY.isoformat()},
        {"sessions": [], "from": TODAY.isoformat(), "to": YESTERDAY.isoformat()},
        {"sessions": [], "from": "2024-01-01", "to": TODAY.isoformat()},
        {
            "sessions": [_night("x", TODAY)],
            "from": (TODAY - timedelta(days=5)).isoformat(),
            "to": YESTERDAY.isoformat(),
        },
    ],
)
async def test_a_bad_sleep_sync_is_refused(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    body: dict,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.put("/api/food/sleep", json=body).status_code == 422
    finally:
        client.__exit__(None, None, None)


async def test_too_many_sessions_or_nights_are_refused(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    nights = [_night(f"n{i}", TODAY - timedelta(days=i)) for i in range(401)]
    many = [{**_night(f"s{i}", TODAY), "stages": []} for i in range(2001)]
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.put("/api/food/sleep", json={"sessions": nights}).status_code == 422
        assert client.put("/api/food/sleep", json={"sessions": many}).status_code == 422
        # Under both caps, but past the request's total of stages.
        stages = _night("x", TODAY)["stages"][:1] * 300
        heavy = [{**_night(f"h{i}", TODAY), "stages": stages} for i in range(170)]
        assert client.put("/api/food/sleep", json={"sessions": heavy}).status_code == 422
    finally:
        client.__exit__(None, None, None)


async def test_heart_sync_shows_on_today_trends_and_the_log_and_clears(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.delete("/api/food/heart").status_code == 204
        window = {"from": (TODAY - timedelta(days=13)).isoformat(), "to": TODAY.isoformat()}
        days = [
            {"date": YESTERDAY.isoformat(), "resting": 61.4, "min": 52, "avg": 70.6, "max": 151},
            {"date": TODAY.isoformat(), "resting": 57.5},
        ]
        put = client.put("/api/food/heart", json={"days": days, **window})
        assert put.status_code == 200, put.text
        assert put.json() == {"saved": 2}

        day = client.get("/api/food/day", params={"date": TODAY.isoformat()}).json()
        assert day["resting_bpm"] == 58
        trends = client.get("/api/food/trends", params={"days": 7}).json()
        resting = {d["date"]: d["resting_bpm"] for d in trends["days"]}
        assert resting[YESTERDAY.isoformat()] == 61 and resting[TODAY.isoformat()] == 58
        # The resting rate rides on a day already in the log; it adds no day of its own.
        log = client.get("/api/food/log", params={"days": 14, "kinds": "weight"}).json()
        assert all(d["resting_bpm"] is not None for d in log["days"] if d["weights"])

        # Resending the window without today removes it; a day outside is left alone.
        again = client.put("/api/food/heart", json={"days": days[:1], **window})
        assert again.json() == {"saved": 1}
        day = client.get("/api/food/day", params={"date": TODAY.isoformat()}).json()
        assert day["resting_bpm"] is None

        assert client.delete("/api/food/heart").status_code == 204
        day = client.get("/api/food/day", params={"date": YESTERDAY.isoformat()}).json()
        assert day["resting_bpm"] is None
    finally:
        client.__exit__(None, None, None)


def _ts(day: date, hour: int, minute: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC).timestamp())


async def test_the_night_carries_its_heart_slices_and_a_backfill_keeps_them(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.delete("/api/food/heart").status_code == 204
        assert client.delete("/api/food/sleep").status_code == 204
        sleep = {"sessions": [_night("n1", TODAY)]}
        assert client.put("/api/food/sleep", json=sleep).status_code == 200
        window = {"from": YESTERDAY.isoformat(), "to": TODAY.isoformat()}
        days = [
            # The evening before bed, and two slices in bed, one sent twice.
            {"date": YESTERDAY.isoformat(), "min": 50, "samples": [[_ts(YESTERDAY, 22), 80]]},
            {
                "date": YESTERDAY.isoformat(),
                "min": 50,
                "samples": [
                    [_ts(YESTERDAY, 22), 80],
                    [_ts(YESTERDAY, 23, 30), 62],
                    [_ts(YESTERDAY, 23, 30), 64],
                ],
            },
            {
                "date": TODAY.isoformat(),
                "min": 48,
                "samples": [[_ts(TODAY, 8), 90], [_ts(TODAY, 3), 51]],
            },
        ]
        put = client.put("/api/food/heart", json={"days": days, **window})
        assert put.status_code == 200, put.text

        def line() -> list[tuple[str, int]]:
            day = client.get("/api/food/day", params={"date": TODAY.isoformat()}).json()
            return [(s["at"], s["bpm"]) for s in day["heart_samples"]]

        # Only bed to wake, in time order; the later of a repeated slice wins.
        expected = [
            (datetime.fromtimestamp(_ts(YESTERDAY, 23, 30), UTC).isoformat(), 64),
            (datetime.fromtimestamp(_ts(TODAY, 3), UTC).isoformat(), 51),
        ]
        got = line()
        assert [b for _, b in got] == [b for _, b in expected]
        assert [datetime.fromisoformat(a) for a, _ in got] == [
            datetime.fromisoformat(a) for a, _ in expected
        ]

        # A backfill chunk sends the days' figures with no slices: the line stays.
        bare = [{"date": d["date"], "min": d["min"]} for d in days[1:]]
        assert client.put("/api/food/heart", json={"days": bare, **window}).status_code == 200
        assert [b for _, b in line()] == [64, 51]
        # Slices read and empty do clear it.
        empty = [{**d, "samples": []} for d in bare]
        assert client.put("/api/food/heart", json={"days": empty, **window}).status_code == 200
        assert line() == []

        # No night, no line.
        day = client.get("/api/food/day", params={"date": YESTERDAY.isoformat()}).json()
        assert day["sleep"] is None and day["heart_samples"] == []
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize(
    "body",
    [
        {"days": [{"date": TODAY.isoformat(), "samples": [[_ts(TODAY, 3), 300]]}]},
        {"days": [{"date": TODAY.isoformat(), "samples": [[_ts(TODAY, 3) + 3 * 86400, 60]]}]},
        {"days": [{"date": TODAY.isoformat(), "samples": [[_ts(TODAY, 0), 60]] * 1441}]},
        {"days": [{"date": TODAY.isoformat(), "resting": 19}]},
        {"days": [{"date": TODAY.isoformat(), "max": 251}]},
        {
            "days": [
                {"date": d.isoformat()} for d in (TODAY - timedelta(days=i) for i in range(401))
            ]
        },
        {"days": [], "to": TODAY.isoformat()},
        {
            "days": [{"date": TODAY.isoformat(), "resting": 60}],
            "from": (TODAY - timedelta(days=5)).isoformat(),
            "to": YESTERDAY.isoformat(),
        },
    ],
)
async def test_a_bad_heart_sync_is_refused(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    body: dict,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.put("/api/food/heart", json=body).status_code == 422
    finally:
        client.__exit__(None, None, None)


async def test_the_syncs_need_a_session(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        client.cookies.clear()
        assert client.put("/api/food/sleep", json={"sessions": []}).status_code == 401
        assert client.put("/api/food/heart", json={"days": []}).status_code == 401
        assert client.delete("/api/food/sleep").status_code == 401
        assert client.delete("/api/food/heart").status_code == 401
    finally:
        client.__exit__(None, None, None)


async def test_the_day_heart_line_runs_local_midnight_to_midnight(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert client.delete("/api/food/heart").status_code == 204
        window = {"from": YESTERDAY.isoformat(), "to": TODAY.isoformat()}
        days = [
            # 23:30 UTC yesterday is 18:30 the same evening five hours west.
            {"date": YESTERDAY.isoformat(), "samples": [[_ts(YESTERDAY, 23, 30), 70]]},
            {
                "date": TODAY.isoformat(),
                "resting": 58,
                "min": 50,
                "avg": 72,
                "max": 140,
                "samples": [
                    [_ts(TODAY, 4, 59), 55],
                    [_ts(TODAY, 12), 90],
                    [_ts(TODAY, 1), 52],
                    # 00:30 UTC tomorrow: past a UTC day, inside a western one.
                    [_ts(TODAY + timedelta(days=1), 0, 30), 99],
                ],
            },
        ]
        assert client.put("/api/food/heart", json={"days": days, **window}).status_code == 200

        def line(day: date, offset: int, end: int | None = None) -> dict:
            params: dict[str, object] = {"date": day.isoformat(), "tz_offset_minutes": offset}
            if end is not None:
                params["end_tz_offset_minutes"] = end
            got = client.get("/api/food/heart/day", params=params)
            assert got.status_code == 200, got.text
            return got.json()

        utc = line(TODAY, 0)
        assert (utc["resting_bpm"], utc["min_bpm"], utc["avg_bpm"], utc["max_bpm"]) == (
            58,
            50,
            72,
            140,
        )
        assert [s["bpm"] for s in utc["samples"]] == [52, 55, 90]
        # Five hours west, today began at 05:00 UTC: the night's slices are yesterday's.
        west = line(TODAY, -300)
        assert [s["bpm"] for s in west["samples"]] == [90, 99]
        # A 25-hour day, the clock an hour behind by its end, runs to 01:00 UTC tomorrow.
        assert [s["bpm"] for s in line(TODAY, 0, -60)["samples"]] == [52, 55, 90, 99]
        assert [s["bpm"] for s in line(YESTERDAY, -300)["samples"]] == [70, 52, 55]
        # A day with nothing stored answers empty, not 404.
        empty = line(TODAY - timedelta(days=10), 0)
        assert empty["samples"] == [] and empty["resting_bpm"] is None
    finally:
        client.__exit__(None, None, None)
