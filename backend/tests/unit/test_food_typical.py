"""Today's "usual by now" arithmetic (food/typical.py): the owner's own last 7 complete days,
eaten exactly to the hour, burned scaled to it, never a goal."""

from datetime import UTC, date, datetime, timedelta

from jbrain.food import typical

DAY = date(2026, 12, 27)
TZ = -300  # the owner's clock, UTC-5


def at(d: int, h: int, m: int) -> datetime:
    """A local time on Dec `d`, as the UTC instant the box stores."""
    return datetime(2026, 12, d, h, m, tzinfo=UTC) + timedelta(hours=5)


def test_the_window_is_the_seven_days_before() -> None:
    assert typical.window(DAY) == (date(2026, 12, 20), date(2026, 12, 26))


def test_the_cutoff_is_the_owners_minute_only_on_his_today() -> None:
    now = at(27, 11, 17)
    assert typical.cutoff_minute(DAY, now, TZ) == 11 * 60 + 17
    assert typical.cutoff_minute(date(2026, 12, 24), now, TZ) is None
    # 2:00 UTC on the 28th is still the 27th at 9 PM on his clock.
    assert typical.cutoff_minute(DAY, datetime(2026, 12, 28, 2, 0, tzinfo=UTC), TZ) == 21 * 60


def test_eaten_counts_each_day_up_to_the_hour_and_leaves_unlogged_days_out() -> None:
    meals = [
        (at(26, 7, 30), 400.0),
        (at(26, 12, 30), 700.0),  # after 11:17: not yet, that day
        (at(25, 11, 17), 300.0),  # on the minute counts
        (at(24, 19, 0), 900.0),  # a day logged only in the evening is a 0 by now
        (at(19, 8, 0), 5000.0),  # outside the window
        (at(27, 8, 0), 80.0),  # today itself
    ]
    got = typical.typical_eaten(meals, DAY, TZ, 11 * 60 + 17)
    assert got is not None
    assert (got.lo, got.hi, got.days, got.scaled) == (0.0, 400.0, 3, False)
    assert got.avg == round(700 / 3, 1)
    whole = typical.typical_eaten(meals, DAY, TZ, None)
    assert whole is not None and (whole.lo, whole.hi, whole.avg) == (300.0, 1100.0, 766.7)
    assert typical.typical_eaten([], DAY, TZ, 600) is None


def test_burned_is_each_days_total_scaled_to_the_hour_and_says_so() -> None:
    burned = {date(2026, 12, 25): 2880.0, date(2026, 12, 26): 3600.0, date(2026, 12, 19): 9.0}
    noon = typical.typical_burned(burned, DAY, 12 * 60)
    assert noon is not None
    assert (noon.lo, noon.hi, noon.avg, noon.days, noon.scaled) == (1440.0, 1800.0, 1620.0, 2, True)
    whole = typical.typical_burned(burned, date(2026, 12, 27), None)
    assert whole is not None and (whole.avg, whole.scaled) == (3240.0, False)
    assert typical.typical_burned({}, DAY, 600) is None


def test_mean_skips_what_is_missing() -> None:
    assert typical.mean([60, None, 70]) == 65.0
    assert typical.mean([None]) is None
