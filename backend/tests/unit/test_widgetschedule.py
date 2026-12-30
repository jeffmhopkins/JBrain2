"""A widget's standing schedule: what reads as one, its words, and its next run in local time."""

from datetime import UTC, datetime, timedelta

import pytest

from jbrain.agent.widgetschedule import LATE, Schedule, ScheduleError, is_late, parse, stored

NY = "America/New_York"


def test_times_read_in_24_hour_or_am_pm_and_are_kept_sorted_and_once() -> None:
    got = parse({"freq": "daily", "times": ["5:30 pm", "07:00", "7am", "12am"]}, NY)
    assert got.times == ("00:00", "07:00", "17:30")
    assert got.words() == "every day at 12:00 AM and 7:00 AM and 5:30 PM"
    assert parse({"freq": "weekdays", "times": "12pm"}, NY).times == ("12:00",)


@pytest.mark.parametrize("bad", ["7:60", "24:00", "13pm", "noon", "7:00:00", "-1"])
def test_a_time_that_is_not_one_is_refused(bad: str) -> None:
    with pytest.raises(ScheduleError, match="isn't a time"):
        parse({"freq": "daily", "times": [bad]}, NY)


def test_weekly_takes_day_names_or_numbers_and_says_them() -> None:
    got = parse({"freq": "weekly", "times": ["08:00"], "days": ["Thursday", 1, "mon"]}, NY)
    assert got.days == (1, 4) and got.words() == "Mon, Thu at 8:00 AM"
    with pytest.raises(ScheduleError, match="isn't a day"):
        parse({"freq": "weekly", "times": ["08:00"], "days": ["someday"]}, NY)
    with pytest.raises(ScheduleError, match="0 \\(Sunday\\) to 6"):
        parse({"freq": "weekly", "times": ["08:00"], "days": [7]}, NY)
    with pytest.raises(ScheduleError, match="isn't a day"):
        parse({"freq": "weekly", "times": ["08:00"], "days": [True]}, NY)
    # Days are only weekly's: a daily schedule ignores them.
    assert parse({"freq": "daily", "times": ["08:00"], "days": [1]}, NY).days == ()


def test_an_unknown_zone_falls_back_to_utc() -> None:
    assert parse({"freq": "daily", "times": ["07:00"]}, "Mars/Olympus").tz == "UTC"
    assert parse({"freq": "daily", "times": ["07:00"]}, None).tz == "UTC"


def test_the_next_run_is_the_earliest_local_time_after_now() -> None:
    spec = Schedule(freq="weekdays", times=("07:00", "16:30"), tz=NY)
    # Tuesday 2026-12-29, 08:00 New York (13:00 UTC): today's 16:30 is next.
    assert spec.next_after(datetime(2026, 12, 29, 13, 0, tzinfo=UTC)) == datetime(
        2026, 12, 29, 21, 30, tzinfo=UTC
    )
    # Friday after the last slot: Monday's 7:00, skipping the weekend.
    assert spec.next_after(datetime(2027, 1, 1, 22, 0, tzinfo=UTC)) == datetime(
        2027, 1, 4, 12, 0, tzinfo=UTC
    )


def test_seven_stays_seven_across_a_clock_change() -> None:
    spec = Schedule(freq="daily", times=("07:00",), tz=NY)
    before = spec.next_after(datetime(2027, 3, 13, 13, 0, tzinfo=UTC))
    after = spec.next_after(datetime(2027, 3, 14, 13, 0, tzinfo=UTC))
    assert before == datetime(2027, 3, 14, 11, 0, tzinfo=UTC)  # EDT
    assert after == datetime(2027, 3, 15, 11, 0, tzinfo=UTC)


def test_a_stored_schedule_round_trips_and_a_broken_one_is_none() -> None:
    spec = parse({"freq": "weekly", "times": ["08:00"], "days": ["fri"]}, NY)
    assert stored(spec.stored()) == spec
    assert stored(None) is None
    assert stored({"freq": "hourly", "times": ["08:00"]}) is None


def test_a_run_more_than_two_hours_late_is_late() -> None:
    due = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    assert not is_late(due, due + LATE)
    assert is_late(due, due + LATE + timedelta(seconds=1))
