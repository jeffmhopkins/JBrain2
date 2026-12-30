"""A widget's standing schedule (WIDGET_HELPERS_PLAN.md §2, W2): daily, weekdays or weekly at
1 to 4 local times, so "every weekday at 7:00" runs a widget the way a watch (48 hours at most)
never could.

The next time comes from `tasks/schedule.py`'s `next_run_after`, once per time, and the earliest
wins. Times are the owner's local wall clock in the zone stored with the schedule, so 7:00 stays
7:00 across a clock change. A run claimed more than `LATE` after its time (the box was down) is
skipped, not run late: a morning card at 3 PM is the wrong card, and stacking missed runs would
run a feed several times at once.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jbrain.tasks.schedule import FREQS, ScheduleSpec, next_run_after

MAX_TIMES: Final = 4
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

    def stored(self) -> dict[str, Any]:
        return {
            "freq": self.freq,
            "times": list(self.times),
            "days": list(self.days),
            "tz": self.tz,
        }

    def next_after(self, after: datetime) -> datetime | None:
        """The earliest of its times strictly after `after`, in UTC."""
        found = [
            next_run_after(
                ScheduleSpec(kind="repeat", freq=self.freq, days=self.days, time=t, tz=self.tz),
                after,
            )
            for t in self.times
        ]
        due = [f for f in found if f is not None]
        return min(due) if due else None

    def words(self) -> str:
        """How the owner reads it: "weekdays at 7:00 AM and 5:30 PM"."""
        when = " and ".join(_clock(t) for t in self.times)
        if self.freq == "daily":
            return f"every day at {when}"
        if self.freq == "weekdays":
            return f"weekdays at {when}"
        names = ", ".join(_DAY_NAMES[d].capitalize() for d in self.days)
        return f"{names} at {when}"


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


def parse(raw: Mapping[str, Any], tz: str | None) -> Schedule:
    """A schedule from a tool call or the app: `freq`, `times` (a list, or one time), and for
    weekly, `days`. The zone is the owner's display zone, never the caller's."""
    freq = str(raw.get("freq") or "").strip().lower()
    if freq not in FREQS:
        raise ScheduleError(f"freq must be one of {', '.join(sorted(FREQS))}.")
    given = raw.get("times")
    items = given if isinstance(given, list) else [given] if given else []
    times = tuple(sorted({_time(t) for t in items}))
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
    return Schedule(freq=freq, times=times, days=days, tz=_zone(tz))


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
