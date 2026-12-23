"""jerv's `alarm` tool (agent/tools/alarm.tool): set, list, move, switch and delete the owner's
phone alarms and timers (docs/archive/OWNER_NOTIFICATIONS_PLAN.md N3).

Unlike a reminder, an alarm belongs to the owner, not to a chat: it shows on the Alarms screen
and rings on the phone from its own clock. The chat that set it is kept so the ring screen can
open it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jbrain.agent.futuretasktools import future_task_run
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.remindertools import owner_turn, reminder_depth
from jbrain.alarms.repo import (
    DAY_NAMES,
    Alarm,
    NotForTimers,
    SqlAlarmRepo,
    TooMany,
    clean_label,
    next_ring,
)
from jbrain.db.session import SessionContext

_DEFAULT_ZONE: Final = "America/New_York"
_TIME = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\s*$", re.IGNORECASE)
_GROUPS: Final = {
    "weekdays": 0b0011111,
    "weekday": 0b0011111,
    "every weekday": 0b0011111,
    "weekends": 0b1100000,
    "weekend": 0b1100000,
    "every day": 0b1111111,
    "everyday": 0b1111111,
    "daily": 0b1111111,
    "once": 0,
    "": 0,
}
# Each day's accepted spellings; a word that only starts like a day ("month") is not one.
_SPELLINGS: Final = {
    name: i
    for i, names in enumerate(
        (
            ("mon", "monday", "mo"),
            ("tue", "tues", "tuesday", "tu"),
            ("wed", "weds", "wednesday", "we"),
            ("thu", "thur", "thurs", "thursday", "th"),
            ("fri", "friday", "fr"),
            ("sat", "saturday", "sa"),
            ("sun", "sunday", "su"),
        )
    )
    for name in names
}
_RANGE = re.compile(r"^([a-z]+)-([a-z]+)$")
_SPAN_WORD = re.compile(r"\s*(?:-|–|\bto\b|\bthru\b|\bthrough\b)\s*")
_SEPARATOR = re.compile(r"\s*(?:,|/|&|\band\b|\s)\s*")


def parse_time(raw: str) -> int | None:
    """Minutes past midnight for "6:30", "6:30am", "18:45", "7pm"; None when it isn't one."""
    m = _TIME.match(raw or "")
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    half = (m.group(3) or "").lower().replace(".", "")
    if minute > 59:
        return None
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "pm" else 0)
    elif hour > 23:
        return None
    return hour * 60 + minute


def parse_days(raw: str) -> int | None:
    """The day mask (bit 0 Monday) for "weekdays", "mon,wed,fri", "mon-fri", "tuesday and
    thursday"; None when any part is unreadable, so a typo is an error, not one day."""
    key = " ".join((raw or "").strip().lower().split())
    key = re.sub(r"^every\s+(?=\w)", "", key) if key not in _GROUPS else key
    if key in _GROUPS:
        return _GROUPS[key]
    mask = 0
    spans = _SPAN_WORD.sub("-", key)
    for part in _SEPARATOR.split(spans):
        if not part:
            continue
        span = _RANGE.match(part)
        if span:
            first, last = _SPELLINGS.get(span.group(1)), _SPELLINGS.get(span.group(2))
            if first is None or last is None:
                return None
            day = first
            while True:
                mask |= 1 << day
                if day == last:
                    break
                day = (day + 1) % 7
            continue
        if part.rstrip("s") in _SPELLINGS:  # "mondays"
            part = part.rstrip("s")
        if part not in _SPELLINGS:
            return None
        mask |= 1 << _SPELLINGS[part]
    return mask


def days_words(mask: int) -> str:
    for words, value in (("every day", 127), ("weekdays", 31), ("weekends", 96)):
        if mask == value:
            return words
    if mask == 0:
        return "once"
    return ", ".join(name.capitalize() for i, name in enumerate(DAY_NAMES) if mask & (1 << i))


def clock(minute: int) -> str:
    hour, mins = divmod(minute, 60)
    return f"{hour % 12 or 12}:{mins:02d} {'am' if hour < 12 else 'pm'}"


def _when(ring: datetime | None, zone: ZoneInfo, now: datetime) -> str:
    if ring is None:
        return "not set to ring"
    local = ring.astimezone(zone)
    days = (local.date() - now.astimezone(zone).date()).days
    day = "today" if days == 0 else "tomorrow" if days == 1 else local.strftime("%A")
    return (
        f"{day} ({local.strftime('%a %b')} {local.day}) at {clock(local.hour * 60 + local.minute)}"
    )


def describe(alarm: Alarm, now: datetime) -> str:
    name = f' "{alarm.label}"' if alarm.label else ""
    state = "" if alarm.enabled else " (off)"
    if alarm.kind == "timer":
        ring = next_ring(alarm, now)
        seconds = int((ring - now).total_seconds()) if ring else 0
        left = (
            "done"
            if ring is None
            else f"{seconds} s left"
            if seconds < 60
            else f"{seconds // 60} min left"
        )
        return f"- {alarm.id[:8]}: timer{name}, {left}{state}"
    assert alarm.minute is not None
    return (
        f"- {alarm.id[:8]}: alarm{name} at {clock(alarm.minute)}, {days_words(alarm.days)}{state}"
    )


_UNTRUSTED_MAX: Final = 3
_TOO_MANY_HERE: Final = (
    "This chat already has 3 alarms and timers waiting; only the owner can set more. Ask them."
)


def _zone_or_none(name: str | None) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def build_alarm_handlers(
    repo: SqlAlarmRepo,
    owner_zone: Callable[[SessionContext], Awaitable[str | None]] | None = None,
) -> dict[str, ToolHandler]:
    async def zone_of(ctx: ToolContext) -> str:
        # A reminder's or a task's turn has no display zone of its own: the owner's setting.
        for name in (ctx.timezone, await owner_zone(ctx.session) if owner_zone else None):
            if _zone_or_none(name) is not None:
                return str(name)
        return _DEFAULT_ZONE

    async def alarm_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        action = str(arguments.get("action") or "").strip().lower()
        owner = ctx.session
        now = datetime.now(UTC)
        label = clean_label(str(arguments.get("label") or ""))
        # A firewalled chat's words stay in it: the alarm rings on the phone, unnamed.
        sensitive = not SENSITIVE_SCOPES.isdisjoint(ctx.scopes or ())
        if sensitive:
            label = ""
        # Only the owner's own turn, before it read anything from outside, may make an alarm
        # repeat or touch one it didn't set: text a turn read (a page, a mail), a reminder's turn
        # or a booked task's must not move the owner's mornings.
        trusted = (
            owner_turn.get()
            and not ctx.read_outside
            and reminder_depth.get() is None
            and not future_task_run.get()
        )

        async def room_left() -> bool:
            # A turn the owner didn't vouch for sets a few, not a night of 3 am alarms.
            if trusted:
                return True
            # Only what will still ring counts: a one-off that rang, or a timer done, waits no more.
            mine = [
                a
                for a in await repo.live(owner)
                if a.session_id == ctx.agent_session_id and next_ring(a, now) is not None
            ]
            return ctx.agent_session_id is not None and len(mine) < _UNTRUSTED_MAX

        if action == "list":
            alarms = await repo.live(owner)
            if not alarms:
                return ToolOutput("No alarms or timers are set.", result_brief="none set")
            return ToolOutput(
                "Alarms and timers:\n" + "\n".join(describe(a, now) for a in alarms),
                result_brief=f"{len(alarms)} set",
            )

        if action == "set":
            minute = parse_time(str(arguments.get("at") or ""))
            if minute is None:
                return 'set needs `at`, a time of day such as "6:30am" or "18:45".'
            days = parse_days(str(arguments.get("days") or ""))
            if days is None:
                return 'days must be "weekdays", "weekends", "every day" or names like "mon-fri".'
            if days and not trusted:
                return "Only the owner can set a repeating alarm; ask them to."
            if not await room_left():
                return _TOO_MANY_HERE
            zone = await zone_of(ctx)
            try:
                made = await repo.create_alarm(
                    owner,
                    minute=minute,
                    days=days,
                    zone=zone,
                    label=label,
                    session_id=ctx.agent_session_id,
                )
            except TooMany:
                return "There are already 50 alarms and timers; delete one first."
            note = (
                " Its label was left off: this chat's subject stays in this chat."
                if sensitive
                else ""
            )
            return ToolOutput(
                f"Set alarm {made.id[:8]} for {clock(minute)}, {days_words(days)}; it next rings"
                f" {_when(next_ring(made, now), ZoneInfo(zone), now)} ({zone}), on the owner's"
                f" phone until it is stopped.{note}",
                result_brief=f"alarm {clock(minute)}",
            )

        if action == "timer":
            raw = arguments.get("minutes")
            try:
                minutes = 0.0 if isinstance(raw, bool) else float(raw or 0)
            except (TypeError, ValueError):
                minutes = 0.0
            # Bounded before the multiply: a huge float overflows to infinity, and round() raises.
            in_range = math.isfinite(minutes) and 0 < minutes <= 1440
            seconds = round(minutes * 60) if in_range else 0
            if not 1 <= seconds <= 86400:
                return "timer needs `minutes`, from a few seconds up to 24 hours."
            if not await room_left():
                return _TOO_MANY_HERE
            try:
                made = await repo.create_timer(
                    owner, seconds=seconds, label=label, session_id=ctx.agent_session_id
                )
            except TooMany:
                return "There are already 50 alarms and timers; delete one first."
            return ToolOutput(
                f"Started timer {made.id[:8]} for {minutes:g} min. It counts down on the owner's"
                " phone and pops up once when done.",
                result_brief=f"timer {minutes:g} min",
            )

        if action not in ("change", "on", "off", "delete"):
            return "action must be set, timer, list, change, on, off or delete."
        target = await repo.get(owner, str(arguments.get("id") or ""))
        if target is None:
            return "No alarm with that id; use action list to see them."
        # Untrusted, only this chat's own one-offs and timers: a repeating alarm is the owner's
        # mornings even when the owner set it in this chat.
        if not trusted and (
            target.session_id is None
            or target.session_id != ctx.agent_session_id
            or (target.kind == "alarm" and target.days)
        ):
            return "Only the owner can change that alarm; ask them to."

        if action == "delete":
            await repo.delete(owner, target.id)
            return ToolOutput(f"Deleted {target.kind} {target.id[:8]}.", result_brief="deleted")
        if action == "on" and not await room_left():
            return _TOO_MANY_HERE
        if action in ("on", "off"):
            await repo.update(owner, target.id, enabled=action == "on")
            return ToolOutput(
                f"Switched {target.kind} {target.id[:8]} {action}.", result_brief=action
            )

        fields: dict[str, Any] = {}
        if arguments.get("at"):
            minute = parse_time(str(arguments["at"]))
            if minute is None:
                return 'at must be a time of day such as "6:30am".'
            fields["minute"] = minute
        if arguments.get("days") is not None and str(arguments["days"]).strip():
            days = parse_days(str(arguments["days"]))
            if days is None:
                return 'days must be "weekdays", "weekends", "every day" or names like "mon-fri".'
            if days and not trusted:
                return "Only the owner can make an alarm repeat; ask them to."
            fields["days"] = days
        if label:
            fields["label"] = label
        if not fields:
            return "change needs at least one of at, days or label."
        if target.kind == "timer" and set(fields) - {"label"}:
            return "A timer's time can't change; delete it and start a new one."
        # Moving an alarm means it should ring; renaming one leaves its switch alone.
        if {"minute", "days"} & set(fields):
            fields["enabled"] = True
        try:
            changed = await repo.update(owner, target.id, **fields)
        except NotForTimers:
            return "A timer's time can't change; delete it and start a new one."
        if changed is None:
            return "That alarm is gone."
        return ToolOutput("Changed it:\n" + describe(changed, now), result_brief="changed")

    return {"alarm": alarm_tool}
