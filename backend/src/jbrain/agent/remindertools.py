"""Timers and reminders from a chat: jerv's `reminder` tool and the repo behind it.

`wait` pauses a turn for seconds; a reminder outlives it. jerv stores the words to show, the
time, and a `prompt` for itself (`chat_reminders`, migration 0329). When it comes due the
owner's phone is notified at once, and jerv gets a new turn in the chat on that prompt as soon
as no turn is running there (`agent/reminder_turns.py`, owner 2026-12-19).

A reminder's own turn may set another (a retry in ten minutes is a real use), but each one
counts as a step down a chain (`depth`), and the chain ends at `MAX_DEPTH`, so no reminder
loop runs unattended forever.

A reminder can also repeat (owner 2026-12-21: "a repeat timer like if I want one every hour",
with limits): `every_minutes` apart, `times` in all. Each occurrence is its own row in one
series. The one after an occurrence opens when that one is announced or its turn claimed,
whichever comes first (`next_occurrence`), so a held turn does not silence the rest. Only the
owner's own /chat turn may start a series (`owner_turn`), the cadence is 15 minutes to a day,
a series holds at most 24 and ends within 30 days, and a chat runs at most 3. Those bound a
series on their own, so its turns don't count against the daily cap on one-offs.
"""

from __future__ import annotations

import contextvars
import math
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.tool_artifacts import artifact_domain, artifact_scopes
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import ChatReminder

# A reminder further out than this is a calendar entry, which is not this tool's job.
MAX_AHEAD: Final = timedelta(days=30)
# A chat setting more than this many at once is a loop, not a person's errands.
MAX_PENDING_PER_CHAT: Final = 20
MAX_MESSAGE_CHARS: Final = 300
MAX_PROMPT_CHARS: Final = 2000
# Reminder turns one chat may run in a day. The depth below bounds a chain only within turns
# the reminder runner starts, and a plan step or a resumed job starts again from 0, so this is
# the bound that holds however the chain is passed along.
MAX_TURNS_PER_DAY: Final = 24
# A reminder set by the owner's own turn is depth 0; one its turn sets is 1, and so on. Three
# hops covers "try again in ten minutes" a few times without letting it run all night.
MAX_DEPTH: Final = 3
NOTIFY_KIND: Final = "reminder"
# A repeat is a cadence, not a loop: a quarter hour is the tightest one a person keeps, a day
# the widest this tool means, and a series ends after 24 (an hourly day, or 24 days of a
# daily one, still inside MAX_AHEAD). An ask that doesn't fit is told so, never chained from
# the last run (owner 2026-12-21: "keep it as is"), since that would lift every bound here.
MIN_EVERY_MINUTES: Final = 15
MAX_EVERY_MINUTES: Final = 24 * 60
MAX_REPEATS: Final = 24
MAX_SERIES_PER_CHAT: Final = 3
# Work booked more than a day out belongs to a future task (FUTURE_TASKS_PLAN.md), where the
# box-wide budget and the Tasks page see it; past this a reminder's prompt is one line at most,
# so the strip stays a strip of timers.
LONG_PROMPT_AFTER: Final = timedelta(days=1)
MAX_LINE_CHARS: Final = 200

# The depth of the reminder whose turn is running, read by the tool when that turn sets
# another. The turn's task copies the context it was started in, so the value reaches every
# tool call of that turn and no other.
reminder_depth: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "reminder_depth", default=None
)


# Set only by the owner's interactive /chat turn. Every other turn (a reminder's, a plan step,
# a scheduled task, a resumed job) runs unattended, and an unattended turn that read a hostile
# page must not be able to start a series of more unattended turns. Default False, so a new
# runner is unattended until it says otherwise.
owner_turn: contextvars.ContextVar[bool] = contextvars.ContextVar("owner_turn", default=False)


class TooManySeries(Exception):
    """The chat already runs `MAX_SERIES_PER_CHAT` repeating reminders."""


@dataclass(frozen=True)
class Reminder:
    id: str
    session_id: str
    message: str
    fire_at: datetime
    prompt: str = ""
    depth: int = 0
    created_at: datetime | None = None
    notified_at: datetime | None = None
    fired_at: datetime | None = None
    canceled_at: datetime | None = None
    series_id: str | None = None
    every_minutes: int | None = None
    repeat_count: int | None = None
    repeat_index: int = 0
    repeat_anchor: datetime | None = None
    kind: str = "reminder"
    title: str | None = None
    set_by: str = "turn"
    proposed_at: datetime | None = None
    approved_at: datetime | None = None
    late_until: datetime | None = None
    attempts: int = 0
    last_error: str | None = None
    finished_at: datetime | None = None
    run_id: str | None = None
    outcome: str | None = None
    notify_done: bool = True

    @property
    def awaiting_approval(self) -> bool:
        """An asks-first future task the owner has not answered: never claimed."""
        return self.proposed_at is not None and self.approved_at is None

    @property
    def repeats(self) -> bool:
        return self.series_id is not None and bool(self.every_minutes) and bool(self.repeat_count)


def next_occurrence(r: Reminder, now: datetime) -> tuple[int, datetime] | None:
    """The occurrence after `r` that is still to come at `now`, as (index, time), or None when
    the series ends. Counted from the anchor, so a snoozed occurrence keeps the cadence, and one
    whose turn ran late skips the slots that already passed rather than firing them in a row."""
    if not r.repeats or r.repeat_anchor is None:
        return None
    every = timedelta(minutes=r.every_minutes or 0)
    passed = math.floor((now - r.repeat_anchor) / every) + 1
    index = max(r.repeat_index + 1, passed)
    if index >= (r.repeat_count or 0):
        return None
    return index, r.repeat_anchor + every * index


def _info(row: ChatReminder) -> Reminder:
    return Reminder(
        id=str(row.id),
        session_id=str(row.session_id),
        message=row.message,
        fire_at=row.fire_at,
        prompt=row.prompt,
        depth=row.depth,
        created_at=row.created_at,
        notified_at=row.notified_at,
        fired_at=row.fired_at,
        canceled_at=row.canceled_at,
        series_id=str(row.series_id) if row.series_id else None,
        every_minutes=row.repeat_every_minutes,
        repeat_count=row.repeat_count,
        repeat_index=row.repeat_index,
        repeat_anchor=row.repeat_anchor,
        kind=row.kind,
        title=row.title,
        set_by=row.set_by,
        proposed_at=row.proposed_at,
        approved_at=row.approved_at,
        late_until=row.late_until,
        attempts=row.attempts,
        last_error=row.last_error,
        finished_at=row.finished_at,
        run_id=str(row.run_id) if row.run_id else None,
        outcome=row.outcome,
        notify_done=row.notify_done,
    )


def _open() -> tuple:
    return (ChatReminder.fired_at.is_(None), ChatReminder.canceled_at.is_(None))


# A future task shares the table (`kind = 'task'`, migration 0358), and every path here was
# built for pings: one that saw a task would ping it at its due time, or claim an unapproved
# proposal as a turn. So each reminder read and write names its kind.
REMINDER: Final = "reminder"


def _kind(kind: str = REMINDER) -> tuple:
    return (ChatReminder.kind == kind,)


async def _open_series(session: AsyncSession, session_id: str, kind: str = REMINDER) -> int:
    count = await session.scalar(
        select(func.count(func.distinct(ChatReminder.series_id))).where(
            ChatReminder.session_id == uuid.UUID(session_id),
            ChatReminder.series_id.is_not(None),
            *_kind(kind),
            *_open(),
        )
    )
    return int(count or 0)


async def _open_next(session: AsyncSession, row: ChatReminder, now: datetime) -> None:
    """Open the occurrence after `row` unless another of its series is open and not yet
    announced. The announcement and the turn both call this; an announced one waiting on a
    held turn does not count, so a long night hold keeps pinging the phone on the cadence."""
    if row.series_id is None:
        return
    nxt = next_occurrence(_info(row), now)
    if nxt is None:
        return
    other = await session.scalar(
        select(func.count())
        .select_from(ChatReminder)
        .where(
            ChatReminder.series_id == row.series_id,
            ChatReminder.id != row.id,
            ChatReminder.notified_at.is_(None),
            # A future task's missed run is finished, though it never started.
            ChatReminder.finished_at.is_(None),
            *_open(),
        )
    )
    if other:
        return
    index, fire_at = nxt
    # A future task's run keeps the series' late window, which never reaches the next run.
    late_until = None
    if row.late_until is not None:
        late_until = fire_at + (row.late_until - row.fire_at)
    await session.execute(
        insert(ChatReminder)
        .values(
            id=uuid.uuid4(),
            session_id=row.session_id,
            domain_code=row.domain_code,
            message=row.message,
            prompt=row.prompt,
            depth=row.depth,
            fire_at=fire_at,
            series_id=row.series_id,
            repeat_every_minutes=row.repeat_every_minutes,
            repeat_count=row.repeat_count,
            repeat_index=index,
            repeat_anchor=row.repeat_anchor,
            # A series is approved as a whole, so its later runs carry the answer.
            kind=row.kind,
            title=row.title,
            set_by=row.set_by,
            proposed_at=row.proposed_at,
            approved_at=row.approved_at,
            late_until=late_until,
            notify_done=row.notify_done,
        )
        .on_conflict_do_nothing(
            index_elements=["series_id", "repeat_index"],
            index_where=ChatReminder.series_id.is_not(None),
        )
    )


class ReminderRepo:
    """A chat's reminders, read and written on RLS-scoped sessions."""

    def __init__(self, maker: async_sessionmaker[AsyncSession], sessions: AgentSessionRepo):
        self._maker = maker
        self._sessions = sessions

    async def session_context(
        self, ctx: SessionContext, session_id: str
    ) -> tuple[SessionContext, str] | None:
        """(narrowed context, stamped domain) for this chat's reminders, or None when the chat
        is not visible to `ctx` — the artifact-label rule, so jerv's empty-scoped chats keep
        'general' reminders and a scoped chat's text stays in its domain."""
        info = await self._sessions.get(ctx, session_id)
        if info is None:
            return None
        narrowed = read_context(ctx.principal_id, artifact_scopes(info.domain_scopes))
        return narrowed, artifact_domain(info.domain_scopes)

    async def create(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        domain_code: str,
        message: str,
        fire_at: datetime,
        prompt: str = "",
        depth: int = 0,
        every_minutes: int | None = None,
        times: int | None = None,
    ) -> Reminder:
        """One reminder, or with `every_minutes` and `times` the first of a series. A series is
        counted against `MAX_SERIES_PER_CHAT` under a per-chat lock in the same transaction,
        so two calls in one round can't both slip past; TooManySeries when the chat is full."""
        row_id = uuid.uuid4()
        series = {}
        if every_minutes and times:
            series = {
                "series_id": row_id,
                "repeat_every_minutes": every_minutes,
                "repeat_count": times,
                "repeat_anchor": fire_at,
            }
        async with scoped_session(self._maker, ctx) as session:
            if series:
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": f"reminder-series:{session_id}"},
                )
                if await _open_series(session, session_id) >= MAX_SERIES_PER_CHAT:
                    raise TooManySeries
            row = ChatReminder(
                id=row_id,
                session_id=uuid.UUID(session_id),
                domain_code=domain_code,
                message=message,
                prompt=prompt,
                depth=depth,
                fire_at=fire_at,
                **series,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return _info(row)

    async def pending(
        self, ctx: SessionContext, session_id: str, *, kind: str = REMINDER
    ) -> list[Reminder]:
        """This chat's reminders whose turn has not run, soonest first (including ones already
        notified that wait for the chat to be free). `kind="task"` reads its future tasks."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(ChatReminder)
                        .where(
                            ChatReminder.session_id == uuid.UUID(session_id),
                            *_kind(kind),
                            *_open(),
                        )
                        .order_by(ChatReminder.fire_at)
                    )
                )
                .scalars()
                .all()
            )
        return [_info(r) for r in rows]

    async def summary(self, ctx: SessionContext) -> dict[str, tuple[int, datetime]]:
        """Each chat with reminders whose turn has not run → (how many, the soonest), for the
        Chats list's timer chip. One grouped read, counts and times only: the words stay
        behind the chat's own strip."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(
                        ChatReminder.session_id,
                        func.count(),
                        func.min(ChatReminder.fire_at),
                    )
                    .where(*_kind(), *_open())
                    .group_by(ChatReminder.session_id)
                )
            ).all()
        return {str(sid): (int(n), at) for sid, n, at in rows}

    async def cancel(self, ctx: SessionContext, session_id: str, reminder_id: str) -> bool:
        """Take back a reminder of this chat whose turn has not run; False when there is none
        by that id (already run, already canceled, another chat's, or out of scope). An
        occurrence of a series takes every open one of it along, which ends the series."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    update(ChatReminder)
                    .where(
                        ChatReminder.id == uuid.UUID(reminder_id),
                        ChatReminder.session_id == uuid.UUID(session_id),
                        *_kind(),
                        *_open(),
                    )
                    .values(canceled_at=func.now())
                    .returning(ChatReminder.series_id)
                )
            ).first()
            if row is None:
                return False
            if row.series_id is not None:
                await session.execute(
                    update(ChatReminder)
                    .where(ChatReminder.series_id == row.series_id, *_open())
                    .values(canceled_at=func.now())
                )
            return True

    async def cancel_series(self, ctx: SessionContext, session_id: str, series_id: str) -> bool:
        """End a series of this chat: every open occurrence of it is taken back. By series
        rather than by row, so a turn that opened the next one meanwhile can't outrun it."""
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                update(ChatReminder)
                .where(
                    ChatReminder.series_id == uuid.UUID(series_id),
                    ChatReminder.session_id == uuid.UUID(session_id),
                    *_kind(),
                    *_open(),
                )
                .values(canceled_at=func.now())
                .returning(ChatReminder.id)
            )
            return bool(result.all())

    async def snooze(
        self, ctx: SessionContext, session_id: str, reminder_id: str, *, minutes: int, now: datetime
    ) -> Reminder | None:
        """Push a pending reminder of this chat `minutes` past the later of its time and now.
        One that already pinged the phone pings again at the new time. None when there is none
        by that id; ValueError past `MAX_AHEAD`."""
        return await self._move(
            ctx,
            session_id,
            reminder_id,
            lambda cur: max(cur, now) + timedelta(minutes=minutes),
            now=now,
        )

    async def reschedule(
        self,
        ctx: SessionContext,
        session_id: str,
        reminder_id: str,
        *,
        fire_at: datetime,
        now: datetime,
    ) -> Reminder | None:
        """Set a pending reminder of this chat to go off at `fire_at`, the strip's edit sheet.
        None when there is none by that id; ValueError for a time not after now or past
        `MAX_AHEAD`."""
        if fire_at <= now:
            raise ValueError("pick a time later than now")
        return await self._move(
            ctx, session_id, reminder_id, lambda _cur: fire_at, now=now, move_series=True
        )

    async def _move(
        self,
        ctx: SessionContext,
        session_id: str,
        reminder_id: str,
        to: Callable[[datetime], datetime],
        *,
        now: datetime,
        move_series: bool = False,
    ) -> Reminder | None:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    select(ChatReminder)
                    .where(
                        ChatReminder.id == uuid.UUID(reminder_id),
                        ChatReminder.session_id == uuid.UUID(session_id),
                        *_kind(),
                        *_open(),
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            fire_at = to(row.fire_at)
            if fire_at - now > MAX_AHEAD:
                raise ValueError("a reminder can be at most 30 days ahead")
            row.fire_at = fire_at
            # Setting a series' first one to a new time moves the series, or a first one put
            # off to tomorrow would skip every slot before it. Only while it is the series'
            # one open row, so no opened occurrence is left on the old cadence; a snooze
            # leaves the cadence alone.
            if move_series and row.series_id is not None and row.repeat_index == 0:
                siblings = await session.scalar(
                    select(func.count())
                    .select_from(ChatReminder)
                    .where(
                        ChatReminder.series_id == row.series_id,
                        ChatReminder.id != row.id,
                        *_open(),
                    )
                )
                if not siblings:
                    row.repeat_anchor = fire_at
            # A moved reminder pings the phone again at its new time.
            row.notified_at = None
            await session.flush()
            return _info(row)

    async def claim_notify(self, ctx: SessionContext, *, now: datetime) -> list[Reminder]:
        """Stamp every due, unannounced reminder as notified and return them. The stamp and the
        read are one statement, so an overlapping tick announces none of them twice."""
        async with scoped_session(self._maker, ctx) as session:
            due = (
                select(ChatReminder.id)
                .where(
                    ChatReminder.notified_at.is_(None),
                    ChatReminder.fire_at <= now,
                    *_kind(),
                    *_open(),
                )
                .with_for_update(skip_locked=True)
                .scalar_subquery()
            )
            rows = (
                (
                    await session.execute(
                        update(ChatReminder)
                        .where(ChatReminder.id.in_(due))
                        .values(notified_at=now)
                        .returning(ChatReminder)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                if row.series_id is not None:
                    # A newer announcement supersedes an older one still waiting on a held
                    # turn, so a long hold leaves one waiting turn per series, not a pile.
                    await session.execute(
                        update(ChatReminder)
                        .where(
                            ChatReminder.series_id == row.series_id,
                            ChatReminder.repeat_index < row.repeat_index,
                            *_open(),
                        )
                        .values(canceled_at=now)
                    )
                await _open_next(session, row, now)
        return sorted((_info(r) for r in rows), key=lambda r: r.fire_at)

    async def due_turns(self, ctx: SessionContext, *, now: datetime) -> list[Reminder]:
        """Due reminders whose turn has not run, oldest first."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(ChatReminder)
                        .where(ChatReminder.fire_at <= now, *_kind(), *_open())
                        .order_by(ChatReminder.fire_at)
                    )
                )
                .scalars()
                .all()
            )
        return [_info(r) for r in rows]

    async def turns_since(self, ctx: SessionContext, session_id: str, since: datetime) -> int:
        """How many one-off reminder turns this chat has started since `since`. A series'
        turns are left out: its own limits bound them, and an hourly day must not lock the
        owner out of a plain timer."""
        async with scoped_session(self._maker, ctx) as session:
            count = await session.scalar(
                select(func.count())
                .select_from(ChatReminder)
                .where(
                    ChatReminder.session_id == uuid.UUID(session_id),
                    ChatReminder.fired_at >= since,
                    ChatReminder.series_id.is_(None),
                    *_kind(),
                )
            )
        return int(count or 0)

    async def open_series(self, ctx: SessionContext, session_id: str) -> int:
        """How many repeating reminders this chat has running."""
        async with scoped_session(self._maker, ctx) as session:
            return await _open_series(session, session_id)

    async def release_turn(self, ctx: SessionContext, reminder_id: str) -> None:
        """Hand a claimed turn back, for a turn that could not start: the next tick tries it
        again instead of the reminder being lost."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(ChatReminder)
                .where(ChatReminder.id == uuid.UUID(reminder_id), *_kind())
                .values(fired_at=None)
            )

    async def claim_turn(self, ctx: SessionContext, reminder_id: str, *, now: datetime) -> bool:
        """Stamp one reminder's turn as started; False when another tick, a cancel, or a snooze
        that moved it past `now` won. A series' next occurrence is opened in the same
        transaction, so the series neither stalls nor doubles: a turn handed back and claimed
        again finds its next one already there."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    update(ChatReminder)
                    .where(
                        ChatReminder.id == uuid.UUID(reminder_id),
                        ChatReminder.fire_at <= now,
                        *_kind(),
                        *_open(),
                    )
                    .values(fired_at=now)
                    .returning(ChatReminder)
                )
            ).scalar_one_or_none()
            if row is None:
                return False
            if row.series_id is not None:
                # A held turn whose next occurrence is due too is stale: it is taken back so
                # the newer one runs instead of the two back to back.
                newer = await session.scalar(
                    select(func.count())
                    .select_from(ChatReminder)
                    .where(
                        ChatReminder.series_id == row.series_id,
                        ChatReminder.repeat_index > row.repeat_index,
                        ChatReminder.fire_at <= now,
                        *_open(),
                    )
                )
                if newer:
                    await session.execute(
                        update(ChatReminder)
                        .where(ChatReminder.id == row.id)
                        .values(fired_at=None, canceled_at=now)
                    )
                    return False
            await _open_next(session, row, now)
            return True


def zone_for(name: str | None) -> ZoneInfo:
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo("UTC")


_CLOCK = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?\s*$", re.IGNORECASE)


def clock_time(raw: str) -> time | None:
    """ "17:30", "5:30pm" or "7am" as a time of day; None for anything else or no such time."""
    m = _CLOCK.match(raw)
    if m is None:
        return None
    hour, minute, meridiem = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem.lower().startswith("p") else 0)
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def _parse_at(raw: str, zone: ZoneInfo, now: datetime) -> datetime | None:
    """A wall-clock time ("17:30", "5:30pm", "7am") is the next one in the owner's zone, so
    "at 7" set in the evening means tomorrow morning; anything else must be an ISO date-time,
    read in the owner's zone when it names none."""
    if _CLOCK.match(raw):
        at = clock_time(raw)
        if at is None:
            return None
        local_now = now.astimezone(zone)
        candidate = datetime.combine(local_now.date(), at, tzinfo=zone)
        if candidate <= local_now:
            candidate += timedelta(days=1)
        return candidate.astimezone(UTC)
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(UTC)


def _when_from(arguments: dict, zone: ZoneInfo, now: datetime) -> datetime | str:
    minutes = arguments.get("in_minutes")
    at = str(arguments.get("at") or "").strip()
    if minutes is not None and at:
        return "Give in_minutes or at, not both."
    if minutes is not None:
        if isinstance(minutes, bool):
            return f"in_minutes must be a number, not {minutes!r}."
        try:
            value = float(minutes)
        except (TypeError, ValueError):
            return f"in_minutes must be a number, not {minutes!r}."
        if not value > 0:
            return "in_minutes must be more than zero. For a pause inside this turn, use wait."
        if value > MAX_AHEAD.total_seconds() / 60:
            return "A reminder can be at most 30 days ahead."
        return now + timedelta(minutes=value)
    if at:
        when = _parse_at(at, zone, now)
        if when is None:
            return (
                f"Couldn't read {at!r} as a time. Use a clock time like '17:30' or '5:30pm',"
                " or an ISO date-time like '2026-12-24T09:00'."
            )
        if when <= now:
            return f"{at!r} has already passed."
        if when - now > MAX_AHEAD:
            return "A reminder can be at most 30 days ahead."
        return when
    return "Say when: in_minutes (e.g. 20) or at (e.g. '17:30' or '2026-12-24T09:00')."


def _local(when: datetime, zone: ZoneInfo, now: datetime) -> str:
    local = when.astimezone(zone)
    if local.date() == now.astimezone(zone).date():
        return f"{local:%H:%M}"
    return f"{local:%a %-d %b, %H:%M}"


def _until(when: datetime, now: datetime) -> str:
    seconds = max(0, int((when - now).total_seconds()))
    if seconds < 90:
        return f"in {seconds} s"
    minutes = round(seconds / 60)
    if minutes < 120:
        return f"in {minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours < 48:
        return f"in {hours} h {rest} min" if rest else f"in {hours} h"
    return f"in {round(hours / 24)} days"


def every_words(minutes: int) -> str:
    """ "every 15 min", "every 1 h 30 min", "every day"."""
    if minutes == 24 * 60:
        return "every day"
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"every {rest} min"
    return f"every {hours} h {rest} min" if rest else f"every {hours} h"


def _repeat_from(arguments: dict) -> tuple[int, int] | None | str:
    """(every_minutes, times) for a repeating set, None for a one-off, or why not."""
    every, times = arguments.get("every_minutes"), arguments.get("times")
    if every is None and times is None:
        return None
    if every is None or times is None:
        return "A repeating reminder needs both every_minutes and times."
    if isinstance(every, bool) or isinstance(times, bool):
        return "every_minutes and times must be whole numbers."
    try:
        every_f, times_f = float(every), float(times)
    except (TypeError, ValueError):
        return "every_minutes and times must be whole numbers."
    if not (every_f.is_integer() and times_f.is_integer()):
        return "every_minutes and times must be whole numbers."
    e, t = int(every_f), int(times_f)
    if not MIN_EVERY_MINUTES <= e <= MAX_EVERY_MINUTES:
        return (
            f"every_minutes must be {MIN_EVERY_MINUTES} to {MAX_EVERY_MINUTES} (15 minutes to"
            " a day)."
        )
    if not 2 <= t <= MAX_REPEATS:
        return (
            f"times must be 2 to {MAX_REPEATS}; for one, leave both out. For a longer ask, set"
            f" {MAX_REPEATS} and tell the owner when the last one runs; don't promise to set it"
            " later, since a reminder's own turn can't start a repeat."
        )
    return e, t


def repeat_words(r: Reminder) -> str:
    """ "every 1 h, 3 of 8" for an occurrence of a series; empty for a one-off."""
    if not r.repeats:
        return ""
    return f"{every_words(r.every_minutes or 0)}, {r.repeat_index + 1} of {r.repeat_count}"


async def _chat_of(repo: ReminderRepo, ctx: ToolContext) -> tuple[SessionContext, str, str] | str:
    if not ctx.agent_session_id:
        return "A reminder belongs to a chat, and this run has none."
    resolved = await repo.session_context(ctx.session, ctx.agent_session_id)
    if resolved is None:
        return "This chat's reminders can't be reached from here."
    scoped, domain = resolved
    return scoped, domain, ctx.agent_session_id


async def set_reminder(
    repo: ReminderRepo, arguments: dict, ctx: ToolContext, *, now: datetime | None = None
) -> Reminder | str:
    """The `reminder` tool's set, every guard and limit of it, for any caller that sets one
    in a turn's chat: the tool itself, and jerv light's reply fields (agent/reply_fields.py),
    which must not be a way around a single one. The made reminder, or why not, in words the
    model can act on."""
    zone = zone_for(ctx.timezone)
    now = now or datetime.now(UTC)
    chat = await _chat_of(repo, ctx)
    if isinstance(chat, str):
        return chat
    scoped, domain, session_id = chat
    message = " ".join(str(arguments.get("message") or "").split())
    if not message:
        return "set needs the message to show when it goes off."
    if len(message) > MAX_MESSAGE_CHARS:
        return f"Keep the message under {MAX_MESSAGE_CHARS} characters; it is a notification."
    prompt = str(arguments.get("prompt") or "").strip()
    if len(prompt) > MAX_PROMPT_CHARS:
        return f"Keep the prompt under {MAX_PROMPT_CHARS} characters."
    repeat = _repeat_from(arguments)
    if isinstance(repeat, str):
        return repeat
    parent = reminder_depth.get()
    if repeat is not None:
        every, times = repeat
        if parent is not None or not owner_turn.get():
            return (
                "Only the owner's own turn can start a repeating reminder. Set a one-off,"
                " or tell the owner and let them ask for the repeat; don't promise to set it"
                " again yourself."
            )
        if arguments.get("in_minutes") is None and not str(arguments.get("at") or "").strip():
            arguments = {**arguments, "in_minutes": every}
    when = _when_from(arguments, zone, now)
    if isinstance(when, str):
        return when
    if when - now > LONG_PROMPT_AFTER and (len(prompt) > MAX_LINE_CHARS or "\n" in prompt):
        return (
            "That prompt is work, and it is more than a day out: book it with future_task"
            " instead (it runs in this chat and tells the owner when it is done). A"
            f" reminder past a day takes a prompt of one line, under {MAX_LINE_CHARS}"
            " characters."
        )
    if repeat is not None:
        every, times = repeat
        last = when + timedelta(minutes=every * (times - 1))
        if last - now > MAX_AHEAD:
            return (
                f"The last one would be {_local(last, zone, now)}, past 30 days ahead."
                " Use fewer times or a shorter gap, and tell the owner where it will stop;"
                " don't promise to set it again later."
            )
        if await repo.open_series(scoped, session_id) >= MAX_SERIES_PER_CHAT:
            return (
                f"This chat already has {MAX_SERIES_PER_CHAT} repeating reminders. Cancel"
                " one first (action list shows them)."
            )
    depth = 0 if parent is None else parent + 1
    if depth > MAX_DEPTH:
        return (
            f"This turn is already {MAX_DEPTH + 1} reminders down a chain, so it can't set"
            " another. Tell the owner where things stand instead."
        )
    if await repo.turns_since(scoped, session_id, now - timedelta(days=1)) >= (MAX_TURNS_PER_DAY):
        return (
            f"This chat has run {MAX_TURNS_PER_DAY} reminder turns in the last day, so it"
            " can't set another until tomorrow. Tell the owner where things stand."
        )
    pending = await repo.pending(scoped, session_id)
    if repeat is None and (twin := _same_reminder(pending, message, prompt, when)):
        # Seen live: an hourly launch-day chain set a second 12:00 and 13:00 reminder beside
        # the ones it had already set, and each pair ran two identical turns (tool-use review,
        # 2026-12-21). The same words at the same minute is never two different reminders.
        # The first sentence is also what jerv light's reply tells the owner (reply_fields.py).
        return (
            f"The same reminder is already set for {_local(twin.fire_at, zone, now)}, so this"
            f" one was not set. Its id is {(twin.series_id or twin.id)[:8]}: leave it be, or"
            " cancel that id first and set the new one."
        )
    if len(pending) >= MAX_PENDING_PER_CHAT:
        return (
            f"This chat already has {MAX_PENDING_PER_CHAT} reminders waiting. Cancel one"
            " first (action list shows them)."
        )
    try:
        return await repo.create(
            scoped,
            session_id,
            domain_code=domain,
            message=message,
            fire_at=when,
            prompt=prompt,
            depth=depth,
            every_minutes=repeat[0] if repeat else None,
            times=repeat[1] if repeat else None,
        )
    except TooManySeries:
        return (
            f"This chat already has {MAX_SERIES_PER_CHAT} repeating reminders. Cancel"
            " one first (action list shows them)."
        )


# Two fire times this close are the same minute on the owner's clock.
_SAME_MINUTE = timedelta(seconds=60)


def _same_reminder(
    pending: list[Reminder], message: str, prompt: str, when: datetime
) -> Reminder | None:
    """A one-off that would fire beside a waiting one with the same words and the same
    follow-up work. A new series is never a twin: its repeats are new."""
    words = message.casefold()
    return next(
        (
            r
            for r in pending
            if abs(r.fire_at - when) < _SAME_MINUTE
            and " ".join(r.message.split()).casefold() == words
            and r.prompt.strip() == prompt
        ),
        None,
    )


def build_reminder_handlers(repo: ReminderRepo) -> dict[str, ToolHandler]:
    async def reminder_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        action = str(arguments.get("action") or "set").strip().lower()
        zone = zone_for(ctx.timezone)
        now = datetime.now(UTC)
        chat = await _chat_of(repo, ctx)
        if isinstance(chat, str):
            return chat
        scoped, domain, session_id = chat

        if action == "list":
            pending = await repo.pending(scoped, session_id)
            if not pending:
                return ToolOutput("No reminders are set in this chat.", result_brief="none set")
            lines = [
                f"- {(r.series_id or r.id)[:8]}: {_local(r.fire_at, zone, now)}"
                f" ({_until(r.fire_at, now)}):"
                f" {r.message}" + (f" (repeats {repeat_words(r)})" if r.repeats else "")
                for r in pending
            ]
            return ToolOutput(
                "Pending reminders in this chat:\n" + "\n".join(lines),
                result_brief=f"{len(pending)} set",
            )

        if action == "cancel":
            ref = str(arguments.get("id") or "").strip().lower()
            if not ref:
                return "cancel needs the reminder's id, from action list."
            # A series answers to its first id, the one its set result named, whichever of its
            # occurrences is open now.
            seen: dict[str, Reminder] = {}
            for r in await repo.pending(scoped, session_id):
                if r.id.startswith(ref) or (r.series_id or "").startswith(ref):
                    seen.setdefault(r.series_id or r.id, r)
            matches = list(seen.values())
            if len(matches) != 1:
                return (
                    f"No pending reminder {ref!r} in this chat."
                    if not matches
                    else f"{ref!r} matches more than one reminder; give more of the id."
                )
            target = matches[0]
            if target.series_id is not None:
                canceled = await repo.cancel_series(scoped, session_id, target.series_id)
            else:
                canceled = await repo.cancel(scoped, session_id, target.id)
            if not canceled:
                return f"Reminder {ref!r} already went off or was canceled."
            if target.repeats:
                return ToolOutput(
                    f"Stopped the repeating reminder ({every_words(target.every_minutes or 0)}):"
                    f" {target.message}. No more of it will go off.",
                    result_brief="repeat stopped",
                )
            return ToolOutput(
                f"Canceled the {_local(target.fire_at, zone, now)} reminder: {target.message}",
                result_brief="canceled",
            )

        if action != "set":
            return f"action must be set, list or cancel, not {action!r}."
        made = await set_reminder(repo, arguments, ctx, now=now)
        if isinstance(made, str):
            return made
        when, message, prompt = made.fire_at, made.message, made.prompt
        repeat = (made.every_minutes or 0, made.repeat_count or 0) if made.repeats else None
        at = _local(when, zone, now)
        then = (
            "you get a new turn in this chat with your prompt, as soon as no other turn is"
            " running here"
            if prompt
            else "you get a new turn in this chat to tell the owner it went off"
        )
        if repeat is not None:
            every, times = repeat
            last = _local(when + timedelta(minutes=every * (times - 1)), zone, now)
            return ToolOutput(
                f"Repeating reminder {made.id[:8]} set: first at {at} ({_until(when, now)}),"
                f" then {every_words(every)}, {times} in all (the last at {last}). Each time the"
                f" owner's phone shows {message!r} and {then}. The next one is scheduled on its"
                " own, so don't set another for it; cancel this id to stop the series.",
                result_brief=f"{every_words(every)} ×{times}, from {at}",
            )
        return ToolOutput(
            f"Reminder {made.id[:8]} set for {at} ({_until(when, now)}). Then the owner's phone"
            f" shows {message!r} (tapping it opens this chat), and {then}.",
            result_brief=f"{at}, {_until(when, now)}",
        )

    return {"reminder": reminder_tool}
