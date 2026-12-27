"""The tracker's series over a span of local days: daily calorie totals and weigh-ins
with a rolling 7-day mean. Pure, so the arithmetic is tested without a database; the
callers (GET /api/food/trends and the agent's read tools) fetch the rows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import TypedDict

from jbrain.food.logic import to_unit
from jbrain.food.views import AveragePointOut, MealOut, TrendDayOut, WeightOut

DEFAULT_UNIT = "lb"
AVERAGE_DAYS = 7


class StageMinutes(TypedDict):
    """A night's minutes per stage, as a trend day carries them."""

    deep_min: int
    light_min: int
    rem_min: int
    awake_min: int


def day_start(day: date, tz_offset_minutes: int) -> datetime:
    """The UTC instant the owner's local `day` begins."""
    return datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(minutes=tz_offset_minutes)


def local_day(at: datetime, tz_offset_minutes: int) -> date:
    return (at.astimezone(UTC) + timedelta(minutes=tz_offset_minutes)).date()


def span(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def daily_totals(
    meals: Sequence[MealOut],
    first: date,
    last: date,
    tz_offset_minutes: int,
    burned: Mapping[date, float] | None = None,
    asleep: Mapping[date, int] | None = None,
    resting: Mapping[date, int] | None = None,
    stages: Mapping[date, StageMinutes] | None = None,
) -> list[TrendDayOut]:
    """One row per local day. Only a finished estimate counts toward the sums: a meal
    still estimating, or whose estimate failed, has calories nobody knows yet. `burned`
    is Health Connect's total per day, already keyed by the phone's local day."""
    burned = burned or {}
    asleep = asleep or {}
    resting = resting or {}
    stages = stages or {}
    logged: dict[date, int] = {}
    sums: dict[date, list[float]] = {}
    for meal in meals:
        day = local_day(meal.eaten_at, tz_offset_minutes)
        logged[day] = logged.get(day, 0) + 1
        if meal.status != "ready":
            continue
        acc = sums.setdefault(day, [0.0, 0.0, 0.0, 0.0])
        for i, v in enumerate((meal.kcal, meal.protein_g, meal.carbs_g, meal.fat_g)):
            acc[i] += v
    rows = []
    for day in span(first, last):
        acc = sums.get(day)
        kcal, protein, carbs, fat = (round(v, 1) for v in acc) if acc else (None,) * 4
        night = stages.get(day)
        rows.append(
            TrendDayOut(
                date=day,
                kcal=kcal,
                meals=logged.get(day, 0),
                protein_g=protein,
                carbs_g=carbs,
                fat_g=fat,
                burned_kcal=burned.get(day),
                asleep_min=asleep.get(day),
                resting_bpm=resting.get(day),
                deep_min=night["deep_min"] if night else None,
                light_min=night["light_min"] if night else None,
                rem_min=night["rem_min"] if night else None,
                awake_min=night["awake_min"] if night else None,
            )
        )
    return rows


def in_one_unit(weights: Sequence[WeightOut]) -> tuple[str, list[WeightOut]]:
    """Every weigh-in in the newest one's unit — the unit the owner weighs in now — so a
    switch from lb to kg does not draw a cliff."""
    if not weights:
        return DEFAULT_UNIT, []
    newest = max(weights, key=lambda w: w.measured_at)
    unit = newest.unit
    return unit, [
        w.model_copy(update={"value": round(to_unit(w.value, w.unit, unit), 1), "unit": unit})
        for w in sorted(weights, key=lambda w: w.measured_at)
    ]


def rolling_average(
    weights: Sequence[WeightOut], first: date, last: date, tz_offset_minutes: int
) -> list[AveragePointOut]:
    """The mean of the weigh-ins in the 7 local days ending each day, for every day whose
    window holds one. `weights` must share a unit and may start before `first`, so the
    first days' windows are full."""
    by_day: dict[date, list[float]] = {}
    for w in weights:
        by_day.setdefault(local_day(w.measured_at, tz_offset_minutes), []).append(w.value)
    points = []
    for day in span(first, last):
        window = [
            v for back in range(AVERAGE_DAYS) for v in by_day.get(day - timedelta(days=back), [])
        ]
        if window:
            points.append(AveragePointOut(date=day, value=round(sum(window) / len(window), 1)))
    return points
