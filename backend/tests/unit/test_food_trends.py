"""The tracker's series arithmetic: daily totals on the owner's clock, one unit for a
mixed weigh-in history, and the rolling 7-day mean (FOOD_TRACKER_PLAN.md §5 /trends)."""

from datetime import UTC, date, datetime

import pytest

from jbrain.food.repo import FoodRepo
from jbrain.food.trends import (
    StageMinutes,
    daily_totals,
    day_start,
    in_one_unit,
    local_day,
    rolling_average,
    span,
)
from jbrain.food.views import MealOut, WeightOut


def _meal(at: datetime, kcal: float, status: str = "ready") -> MealOut:
    return MealOut(
        id="m",
        note_id="n",
        eaten_at=at,
        meal_label="lunch",
        note_text=None,
        status=status,  # type: ignore[arg-type]
        photo_attachment_id=None,
        kcal=kcal,
        protein_g=10.0,
        carbs_g=20.0,
        fat_g=5.0,
        items=[],
    )


def _weight(at: datetime, value: float, unit: str = "lb") -> WeightOut:
    return WeightOut(id="w", note_id="n", measured_at=at, value=value, unit=unit)  # type: ignore[arg-type]


def test_day_bounds_follow_the_owners_clock() -> None:
    assert day_start(date(2026, 12, 20), -360) == datetime(2026, 12, 20, 6, tzinfo=UTC)
    assert local_day(datetime(2026, 12, 21, 3, tzinfo=UTC), -360) == date(2026, 12, 20)
    assert span(date(2026, 12, 30), date(2027, 1, 2))[-1] == date(2027, 1, 2)


def test_daily_totals_count_only_finished_estimates() -> None:
    rows = daily_totals(
        [
            _meal(datetime(2026, 12, 20, 14, tzinfo=UTC), 500),
            _meal(datetime(2026, 12, 21, 3, tzinfo=UTC), 300),  # still the 20th at UTC-6
            _meal(datetime(2026, 12, 21, 18, tzinfo=UTC), 900, status="estimating"),
        ],
        date(2026, 12, 20),
        date(2026, 12, 22),
        -360,
    )
    assert [(r.date.day, r.kcal, r.meals, r.protein_g) for r in rows] == [
        (20, 800.0, 2, 20.0),
        (21, None, 1, None),
        (22, None, 0, None),
    ]


def test_daily_totals_carry_each_nights_stage_minutes() -> None:
    night = StageMinutes(deep_min=90, light_min=240, rem_min=80, awake_min=25)
    rows = daily_totals(
        [], date(2026, 12, 20), date(2026, 12, 21), 0, stages={date(2026, 12, 21): night}
    )
    first, second = rows
    assert (first.deep_min, first.light_min, first.rem_min, first.awake_min) == (None,) * 4
    assert (second.deep_min, second.light_min, second.rem_min, second.awake_min) == (
        90,
        240,
        80,
        25,
    )


def test_mixed_units_read_in_the_newest_unit() -> None:
    unit, rows = in_one_unit(
        [
            _weight(datetime(2026, 12, 2, tzinfo=UTC), 80.0, "kg"),
            _weight(datetime(2026, 12, 1, tzinfo=UTC), 180.0, "lb"),
        ]
    )
    assert unit == "kg"
    assert [(r.measured_at.day, r.value, r.unit) for r in rows] == [
        (1, 81.6, "kg"),
        (2, 80.0, "kg"),
    ]
    assert in_one_unit([]) == ("lb", [])


def test_rolling_average_uses_the_trailing_seven_days() -> None:
    weights = [
        _weight(datetime(2026, 12, 1, 12, tzinfo=UTC), 180.0),
        _weight(datetime(2026, 12, 5, 12, tzinfo=UTC), 178.0),
        _weight(datetime(2026, 12, 9, 12, tzinfo=UTC), 176.0),
    ]
    points = rolling_average(weights, date(2026, 12, 4), date(2026, 12, 18), 0)
    by_day = {p.date.day: p.value for p in points}
    # The 4th's window reaches back to the 1st, before the span starts.
    assert by_day[4] == 180.0
    assert by_day[5] == 179.0
    assert by_day[7] == 179.0
    assert by_day[8] == 178.0  # the 1st has left the window
    assert by_day[9] == 177.0
    assert by_day[15] == 176.0
    assert 16 not in by_day  # an empty window draws nothing


async def test_trends_draw_no_average_when_the_span_has_no_weigh_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A weigh-in from just before the span feeds the first windows, but alone it would
    draw an average line over a span with no point of its own."""
    before = WeightOut(
        id="w", note_id="n", measured_at=datetime(2026, 12, 18, 7, tzinfo=UTC), value=80, unit="kg"
    )
    repo = FoodRepo(None)  # type: ignore[arg-type]

    async def no_meals(*_a: object) -> list[MealOut]:
        return []

    async def weights(*_a: object) -> list[WeightOut]:
        return [before]

    monkeypatch.setattr(repo, "meals_between", no_meals)

    async def burned(*_a: object) -> dict[date, float]:
        return {date(2026, 12, 25): 2400.0}

    async def nothing(*_a: object) -> dict[date, object]:
        return {}

    monkeypatch.setattr(repo, "weights_between", weights)
    monkeypatch.setattr(repo, "burned_between", burned)
    monkeypatch.setattr(repo, "nights_between", nothing)
    monkeypatch.setattr(repo, "heart_between", nothing)
    out = await repo.trends(None, date(2026, 12, 26), 7, 0)  # type: ignore[arg-type]
    assert out.weights == [] and out.weight_avg7 == [] and out.unit == "kg"
    assert [d.burned_kcal for d in out.days][-2:] == [2400.0, None]
