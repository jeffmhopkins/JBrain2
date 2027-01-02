"""A widget's standing schedule: what reads as one, its words, and its next run in local time."""

from datetime import UTC, datetime, timedelta

import pytest

from jbrain.agent.widgetschedule import LATE, Schedule, ScheduleError, is_late, parse, stored

NY = "America/New_York"


def test_times_read_in_24_hour_or_am_pm_and_are_kept_sorted_and_once() -> None:
    got = parse({"freq": "daily", "times": ["5:30 pm", "07:00", "7am", "12am"]}, NY)
    assert got.times == ("00:00", "07:00", "17:30")
    assert got.words() == "every day at 12:00 AM, 7:00 AM and 5:30 PM"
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


def test_every_few_hours_expands_from_its_start_and_ends_on_its_day() -> None:
    now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    got = parse(
        {"freq": "hours", "every": 6, "times": ["03:00"], "until": "2027-01-12"}, NY, now=now
    )
    assert got.run_times() == ("03:00", "09:00", "15:00", "21:00")
    assert got.words() == "every 6 hours from 3:00 AM until Tue, Jan 12"
    # Its stored form reads back as the same schedule.
    assert stored(got.stored()) == got
    # 12:00 UTC is 7:00 AM in New York: the next run is 9:00 AM local, 14:00 UTC.
    assert got.next_after(now) == datetime(2027, 1, 2, 14, tzinfo=UTC)
    # The last run is 9 PM local on the 12th; after it there is none.
    last = datetime(2027, 1, 13, 2, tzinfo=UTC)
    assert got.next_after(last - timedelta(minutes=1)) == last
    assert got.next_after(last) is None
    assert got.ended(last + timedelta(hours=1)) and not got.ended(now)


def test_until_ends_a_daily_schedule_too_and_is_in_its_words() -> None:
    now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    got = parse({"freq": "daily", "times": ["07:00"], "until": "2027-01-03"}, NY, now=now)
    assert got.words().endswith("until Sun, Jan 3")
    assert got.next_after(datetime(2027, 1, 3, 13, tzinfo=UTC)) is None


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        ({"freq": "hours", "every": 5, "times": ["03:00"]}, "how many hours apart"),
        ({"freq": "hours", "every": 6, "times": ["03:00", "04:00"]}, "takes one time"),
        ({"freq": "daily", "times": ["07:00"], "until": "Jan 12"}, "YYYY-MM-DD"),
        ({"freq": "daily", "times": ["07:00"], "until": "2027-01-01"}, "already passed"),
        ({"freq": "daily", "times": ["07:00"], "until": "2028-06-01"}, "366 days"),
    ],
)
def test_a_bad_interval_or_end_is_refused(raw: dict[str, object], match: str) -> None:
    with pytest.raises(ScheduleError, match=match):
        parse(raw, NY, now=datetime(2027, 1, 2, 12, tzinfo=UTC))


def test_every_few_hours_starts_at_midnight_when_given_no_time() -> None:
    got = parse({"freq": "hours", "every": 8}, NY)
    assert got.run_times() == ("00:00", "08:00", "16:00")


def test_a_new_schedule_whose_last_slot_already_passed_is_refused() -> None:
    # 23:00 UTC on Jan 2 is 6 PM in New York: a 7 AM daily ending today would never run.
    late = datetime(2027, 1, 2, 23, tzinfo=UTC)
    with pytest.raises(ScheduleError, match="already passed"):
        parse({"freq": "daily", "times": ["07:00"], "until": "2027-01-02"}, NY, now=late)
    # A stored one that has ended still reads back, to say so.
    raw = {"freq": "daily", "times": ["07:00"], "days": [], "tz": NY, "until": "2027-01-02"}
    assert stored(raw) is not None


def test_evenly_spread_daily_times_read_as_their_spacing() -> None:
    four = parse({"freq": "daily", "times": ["03:00", "09:00", "15:00", "21:00"]}, NY)
    assert four.words() == "every 6 hours from 3:00 AM"
    three = parse({"freq": "daily", "times": ["00:30", "08:30", "16:30"]}, NY)
    assert three.words() == "every 8 hours from 12:30 AM"
    # Uneven, or only two, stay listed.
    uneven = parse({"freq": "daily", "times": ["07:00", "12:00", "17:30"]}, NY)
    assert uneven.words() == "every day at 7:00 AM, 12:00 PM and 5:30 PM"
    two = parse({"freq": "daily", "times": ["07:00", "19:00"]}, NY)
    assert two.words() == "every day at 7:00 AM and 7:00 PM"
