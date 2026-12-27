"""Today's "usual by now" (FOOD_TRACKER_PLAN.md, "Today, direction A"): what the owner's last 7
complete days had eaten and burned by this hour, as a range and its average. Never a goal: the
only yardstick is his own week. Pure, so the arithmetic is tested without a database.

Eaten is exact: every meal has its time, so a past day's total by 11:17 is its meals up to
11:17 on that day's clock. Burned is not: Health Connect sends the box one total a day, so a past
day's burn by now is its whole-day total scaled by the share of the day gone (`scaled`), and the
page says so. Resting energy, most of a day's burn, accrues evenly, which is what makes the
scaling a fair stand-in rather than an invention.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta

from jbrain.food.views import TypicalOut

TYPICAL_DAYS = 7
DAY_MINUTES = 24 * 60


# Known limit, as kcal_avg28 and the trends: every day in the window is read on the viewed day's
# one offset, so across a DST change the week's hours sit an hour off.


def window(day: date) -> tuple[date, date]:
    """The 7 complete local days before `day`, first and last."""
    return day - timedelta(days=TYPICAL_DAYS), day - timedelta(days=1)


def cutoff_minute(day: date, now: datetime, tz_offset_minutes: int) -> int | None:
    """The owner's minute of the day now, when `day` is his today; None for any other day,
    which compares as whole days."""
    local = now + timedelta(minutes=tz_offset_minutes)
    if local.date() != day:
        return None
    return local.hour * 60 + local.minute


def _range(values: list[float], *, scaled: bool = False) -> TypicalOut | None:
    if not values:
        return None
    return TypicalOut(
        avg=round(sum(values) / len(values), 1),
        lo=round(min(values), 1),
        hi=round(max(values), 1),
        days=len(values),
        scaled=scaled,
    )


def typical_eaten(
    meals: Iterable[tuple[datetime, float]],
    day: date,
    tz_offset_minutes: int,
    cutoff: int | None,
) -> TypicalOut | None:
    """From logged meals (time, kcal): each of the window's days that logged anything, summed
    up to `cutoff` on its own clock. A day with nothing logged is unknown, not zero, so it
    stays out, as the 4-week average leaves it out. (Not the remembered foods called usuals.)"""
    first, last = window(day)
    offset = timedelta(minutes=tz_offset_minutes)
    by_day: dict[date, float] = {}
    for eaten_at, kcal in meals:
        local = eaten_at + offset
        if not first <= local.date() <= last:
            continue
        by_day.setdefault(local.date(), 0.0)
        if cutoff is None or local.hour * 60 + local.minute <= cutoff:
            by_day[local.date()] += kcal
    return _range(list(by_day.values()))


def typical_burned(
    burned: Mapping[date, float], day: date, cutoff: int | None
) -> TypicalOut | None:
    """From each window day's whole-day burn: scaled to `cutoff` on a live day (one total a
    day is all Health Connect sends), whole on any other."""
    first, last = window(day)
    share = 1.0 if cutoff is None else cutoff / DAY_MINUTES
    values = [kcal * share for d, kcal in burned.items() if first <= d <= last]
    return _range(values, scaled=cutoff is not None)


def mean(values: Iterable[float | None]) -> float | None:
    """The average of what is there; None for nothing."""
    have = [v for v in values if v is not None]
    return round(sum(have) / len(have), 1) if have else None
