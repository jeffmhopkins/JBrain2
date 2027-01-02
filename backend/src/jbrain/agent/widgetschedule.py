"""A widget's standing schedule (WIDGET_HELPERS_PLAN.md §2, W2): daily, weekdays or weekly at
1 to 4 local times, or every few hours from a start time, so "every weekday at 7:00" or "every 6
hours" runs a widget the way a watch (48 hours at most) never could. Any of them may end on an
`until` day: "every 6 hours until my trip on the 12th" is one schedule, not a run of chat tasks
(owner, 2027-01-02).

The next time comes from `tasks/schedule.py`'s `next_run_after`, once per time, and the earliest
wins. Times are the owner's local wall clock in the zone stored with the schedule, so 7:00 stays
7:00 across a clock change. A run claimed more than `LATE` after its time (the box was down) is
skipped, not run late: a morning card at 3 PM is the wrong card, and stacking missed runs would
run a feed several times at once.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jbrain.tasks.schedule import FREQS, ScheduleSpec, next_run_after

MAX_TIMES: Final = 4
# "Every N hours" divides the day, so its times stay the same wall-clock hours every day.
EVERY_HOURS: Final = (1, 2, 3, 4, 6, 8, 12)
HOURS: Final = "hours"
# How far ahead an end day may be: a trip or a season, not an open-ended "for good".
MAX_UNTIL_DAYS: Final = 366
LATE: Final = timedelta(hours=2)
# Scheduled runs failed in a row before the one push that says so.
FAIL_TELL_AFTER: Final = 3

_DAY_NAMES: Final = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


class ScheduleError(ValueError):
    """A schedule that can't be kept, in words the model can fix it from."""


@dataclass(frozen=True)
class Schedule:
    freq: str
    times: tuple[str, ...]
    days: tuple[int, ...] = ()
    tz: str = "UTC"
    # For `hours`: how many hours apart, from its one time.
    every: int = 0
    # The last local day it runs on, ISO; None runs for good.
    until: str | None = None

    def stored(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "freq": self.freq,
            "times": list(self.times),
            "days": list(self.days),
            "tz": self.tz,
        }
        if self.every:
            out["every"] = self.every
        if self.until:
            out["until"] = self.until
        return out

    def run_times(self) -> tuple[str, ...]:
        """Its wall-clock times each day: an `hours` schedule's start and every step after."""
        if self.freq != HOURS:
            return self.times
        h, m = (int(p) for p in self.times[0].split(":"))
        return tuple(
            sorted(f"{(h + k * self.every) % 24:02d}:{m:02d}" for k in range(24 // self.every))
        )

    def next_after(self, after: datetime) -> datetime | None:
        """The earliest of its times strictly after `after`, in UTC; None past its `until`."""
        freq = "daily" if self.freq == HOURS else self.freq
        found = [
            next_run_after(
                ScheduleSpec(kind="repeat", freq=freq, days=self.days, time=t, tz=self.tz),
                after,
            )
            for t in self.run_times()
        ]
        due = [f for f in found if f is not None]
        first = min(due) if due else None
        if first is not None and self.until is not None:
            zone = ZoneInfo(self.tz)
            if first.astimezone(zone).date() > date.fromisoformat(self.until):
                return None
        return first

    def ended(self, now: datetime) -> bool:
        return self.until is not None and self.next_after(now) is None

    def words(self) -> str:
        """How the owner reads it: "weekdays at 7:00 AM and 5:30 PM", "every 6 hours from
        3:00 AM until Tue, Jan 12"."""
        end = f" until {_day_words(self.until)}" if self.until else ""
        if self.freq == HOURS:
            step = "every hour" if self.every == 1 else f"every {self.every} hours"
            return f"{step} from {_clock(self.times[0])}{end}"
        if self.freq == "daily" and (step := _even_step(self.times)):
            # Three or four times a day spread evenly read as the spacing they are (the owner's
            # card once spelled out four times where jerv had said "every 6 hours").
            return f"every {step} hours from {_clock(self.times[0])}{end}"
        when = _listed([_clock(t) for t in self.times])
        if self.freq == "daily":
            return f"every day at {when}{end}"
        if self.freq == "weekdays":
            return f"weekdays at {when}{end}"
        names = ", ".join(_DAY_NAMES[d].capitalize() for d in self.days)
        return f"{names} at {when}{end}"


def _listed(items: list[str]) -> str:
    """ "7:00 AM", "7:00 AM and 5:30 PM", "7:00 AM, 12:00 PM and 5:30 PM"."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _even_step(times: tuple[str, ...]) -> int:
    """The hours between a day's times when there are 3 or more, evenly spread around the
    clock; 0 otherwise."""
    if len(times) < 3:
        return 0
    minutes = [int(t[:2]) * 60 + int(t[3:]) for t in times]
    gap = 24 * 60 // len(minutes)
    if gap % 60 or 24 * 60 % len(minutes):
        return 0
    steps = [(b - a) % (24 * 60) for a, b in zip(minutes, minutes[1:] + minutes[:1], strict=True)]
    return gap // 60 if all(s == gap for s in steps) else 0


def _day_words(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a}, {d:%b} {d.day}"


def _clock(hhmm: str) -> str:
    h, m = (int(p) for p in hhmm.split(":"))
    suffix = "AM" if h < 12 else "PM"
    return f"{h % 12 or 12}:{m:02d} {suffix}"


def _time(raw: object) -> str:
    text = str(raw).strip().lower().replace(" ", "")
    pm = text.endswith("pm")
    am = text.endswith("am")
    if pm or am:
        text = text[:-2]
    parts = text.split(":")
    try:
        if len(parts) > 2 or not all(p.isdigit() for p in parts):
            raise ValueError
        h = int(parts[0])
        m = int(parts[1]) if len(parts) == 2 else 0
    except ValueError:
        raise ScheduleError(f"{raw!r} isn't a time; give 24-hour HH:MM, like 07:00.") from None
    if am or pm:
        if not 1 <= h <= 12:
            raise ScheduleError(f"{raw!r} isn't a time; give 24-hour HH:MM, like 07:00.")
        h = h % 12 + (12 if pm else 0)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ScheduleError(f"{raw!r} isn't a time; give 24-hour HH:MM, like 07:00.")
    return f"{h:02d}:{m:02d}"


def _day(raw: object) -> int:
    if isinstance(raw, bool):
        raise ScheduleError(f"{raw!r} isn't a day.")
    if isinstance(raw, int):
        if 0 <= raw <= 6:
            return raw
        raise ScheduleError("days are 0 (Sunday) to 6 (Saturday), or names like mon.")
    text = str(raw).strip().lower()[:3]
    if text in _DAY_NAMES:
        return _DAY_NAMES.index(text)
    raise ScheduleError(f"{raw!r} isn't a day; use names like mon, wed, fri.")


def _zone(tz: str | None) -> str:
    if not tz:
        return "UTC"
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return "UTC"
    return tz


def _every(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw not in EVERY_HOURS:
        listed = ", ".join(str(n) for n in EVERY_HOURS)
        raise ScheduleError(f"every is how many hours apart: one of {listed}.")
    return raw


def _until(raw: object, today: date | None) -> str | None:
    if raw in (None, ""):
        return None
    try:
        day = date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        raise ScheduleError(f"{raw!r} isn't a day; give until as YYYY-MM-DD.") from None
    # Only a new schedule is held to today; a stored one reads back even once it ended.
    if today is not None:
        if day < today:
            raise ScheduleError(f"until {day.isoformat()} has already passed.")
        if day > today + timedelta(days=MAX_UNTIL_DAYS):
            raise ScheduleError(f"until is at most {MAX_UNTIL_DAYS} days ahead.")
    return day.isoformat()


def parse(raw: Mapping[str, Any], tz: str | None, *, now: datetime | None = None) -> Schedule:
    """A schedule from a tool call or the app: `freq`, `times` (a list, or one time), for weekly
    `days`, for hours `every` (the one time is its start), and an optional `until` day. The zone
    is the owner's display zone, never the caller's. `now` checks a new `until` against today."""
    freq = str(raw.get("freq") or "").strip().lower()
    if freq not in FREQS and freq != HOURS:
        raise ScheduleError(f"freq must be one of {', '.join(sorted({*FREQS, HOURS}))}.")
    zone = _zone(tz)
    today = now.astimezone(ZoneInfo(zone)).date() if now is not None else None
    until = _until(raw.get("until"), today)
    given = raw.get("times")
    items = given if isinstance(given, list) else [given] if given else []
    times = tuple(sorted({_time(t) for t in items}))
    if freq == HOURS:
        if len(times) > 1:
            raise ScheduleError("every few hours takes one time, the first run's, like 03:00.")
        start = times or ("00:00",)
        return _live(
            Schedule(freq=freq, times=start, tz=zone, every=_every(raw.get("every")), until=until),
            now,
        )
    if not times:
        raise ScheduleError('a schedule needs times, like ["07:00"].')
    if len(times) > MAX_TIMES:
        raise ScheduleError(f"a schedule runs at {MAX_TIMES} times a day at most.")
    days: tuple[int, ...] = ()
    if freq == "weekly":
        raw_days = raw.get("days")
        listed = raw_days if isinstance(raw_days, list) else [raw_days] if raw_days else []
        days = tuple(sorted({_day(d) for d in listed}))
        if not days:
            raise ScheduleError('a weekly schedule needs days, like ["mon", "thu"].')
    return _live(Schedule(freq=freq, times=times, days=days, tz=zone, until=until), now)


def _live(spec: Schedule, now: datetime | None) -> Schedule:
    """A new schedule whose every slot is already behind it would be set and never run."""
    if now is not None and spec.until is not None and spec.next_after(now) is None:
        raise ScheduleError(f"its last run time on {spec.until} has already passed.")
    return spec


def stored(raw: Mapping[str, Any] | None) -> Schedule | None:
    """The row's schedule, or None for none or one that no longer reads (never a crash in the
    lane: a broken row just stops running)."""
    if not raw:
        return None
    try:
        return parse(raw, str(raw.get("tz") or "UTC"))
    except ScheduleError:
        return None


def is_late(fire_at: datetime, now: datetime) -> bool:
    return now.astimezone(UTC) - fire_at.astimezone(UTC) > LATE
