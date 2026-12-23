"""The Tasks page's Upcoming section: every chat's future tasks, read and edited by the owner
(FUTURE_TASKS_PLAN.md §7, wave F4).

The chat's own routes (`api/sessions.py`) read a chat's tasks under that chat's narrowed scope.
This page serves every chat at once, so it reads under the owner's whole context: a health
chat's task shows here with its domain chip, and any narrower context sees none of it. Every
change the owner makes is held to the limits a booking is: a moved time keeps the 15-minute
lead and every run inside the year, a repeat may lose runs but never gain them, and a missed
one put back on the books takes a place under the same locks and caps.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from jbrain.agent.futuretasktools import (
    MAX_NOTE_CHARS,
    MAX_TITLE_CHARS,
    TASK,
    BookingRefused,
    FutureTaskRepo,
    _lock,
    _open_tasks,
    _place,
    check_caps,
    check_when,
)
from jbrain.agent.remindertools import Reminder, _info
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import AgentSession, ChatReminder

# A missed or failed run stays on the page this long with its actions, then drops off; a done
# one shows under *Ran this week* as long.
KEEP_FINISHED: Final = timedelta(days=7)
# *Skip it*: a run that can't start on time is missed, after this much grace for the lane's
# own tick and a short turn ahead of it.
SKIP_GRACE: Final = timedelta(minutes=10)
# Run now's window, so a busy box still gets to it before it counts as missed.
RUN_NOW_WINDOW: Final = timedelta(hours=1)
ENDED: Final = frozenset({"missed", "failed"})


@dataclass(frozen=True)
class Chat:
    id: str
    title: str
    agent: str
    listed: bool
    # The firewall domain the task is stamped with, for the page's domain chip.
    domain: str = "general"


@dataclass(frozen=True)
class Board:
    rows: list[tuple[Reminder, Chat]]
    # Open places on the whole box, a series counting once: the page's *N of 50 set*.
    open: int


def _live(r: Reminder) -> bool:
    return r.fired_at is None and r.canceled_at is None and r.finished_at is None


def _ended(r: Reminder) -> bool:
    """A missed or failed run still offering *Run now*: not dropped, not run again."""
    return r.canceled_at is None and r.finished_at is not None and r.outcome in ENDED


def next_run_at(r: Reminder) -> datetime | None:
    """When the run after `r` is due by its series' cadence, or None after the last."""
    if not r.repeats or r.repeat_anchor is None or r.repeat_index + 1 >= (r.repeat_count or 0):
        return None
    return r.repeat_anchor + timedelta(minutes=(r.every_minutes or 0) * (r.repeat_index + 1))


def last_run_at(r: Reminder) -> datetime | None:
    if not r.repeats or r.repeat_anchor is None:
        return None
    return r.repeat_anchor + timedelta(minutes=(r.every_minutes or 0) * ((r.repeat_count or 1) - 1))


def late_hours(r: Reminder) -> int:
    """The late rule as the sheet shows it: 0 for *Skip it*, else the hours it may run late."""
    if r.late_until is None:
        return 6
    window = r.late_until - r.fire_at
    if window <= SKIP_GRACE:
        return 0
    return max(1, round(window.total_seconds() / 3600))


def _late_until(fire_at: datetime, hours: int, every_minutes: int | None) -> datetime:
    late = fire_at + (SKIP_GRACE if hours == 0 else timedelta(hours=hours))
    if every_minutes:
        # A run's wait never reaches the next run, so runs never stack.
        late = min(late, fire_at + timedelta(minutes=every_minutes))
    return late


class FutureTaskBoard(FutureTaskRepo):
    """The owner's view across chats. Every read and write runs on the caller's own RLS-scoped
    session: the route passes the owner's whole context, so every domain shows, and anything
    narrower sees only its own scope's rows."""

    async def board(self, ctx: SessionContext, *, now: datetime) -> Board:
        """Every task still to run (asks whose time hasn't passed included), every one running,
        and every one that finished in the last week, oldest due first, each with its chat."""
        since = now - KEEP_FINISHED
        expired_ask = and_(
            ChatReminder.proposed_at.is_not(None),
            ChatReminder.approved_at.is_(None),
            ChatReminder.fire_at <= now,
        )
        to_run = and_(
            ChatReminder.fired_at.is_(None),
            ChatReminder.finished_at.is_(None),
            ~expired_ask,
        )
        running = and_(ChatReminder.fired_at.is_not(None), ChatReminder.finished_at.is_(None))
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                select(
                    ChatReminder,
                    AgentSession.title,
                    AgentSession.agent,
                    AgentSession.future_tasks_listed,
                )
                .join(AgentSession, AgentSession.id == ChatReminder.session_id)
                .where(
                    ChatReminder.kind == TASK,
                    ChatReminder.canceled_at.is_(None),
                    or_(to_run, running, ChatReminder.finished_at >= since),
                )
                .order_by(ChatReminder.fire_at, ChatReminder.id)
            )
            rows = [
                (_info(r), Chat(str(r.session_id), title or "", agent, listed, r.domain_code))
                for r, title, agent, listed in result.all()
            ]
            places = await session.scalar(select(_place()).where(*_open_tasks(now)))
        return Board(rows, int(places or 0))

    async def find(self, ctx: SessionContext, task_id: str) -> tuple[Reminder, Chat] | None:
        """One task by its row's id, or a series by its id (its open run, else its latest)."""
        key = uuid.UUID(task_id)
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                select(
                    ChatReminder,
                    AgentSession.title,
                    AgentSession.agent,
                    AgentSession.future_tasks_listed,
                )
                .join(AgentSession, AgentSession.id == ChatReminder.session_id)
                .where(
                    ChatReminder.kind == TASK,
                    or_(ChatReminder.id == key, ChatReminder.series_id == key),
                )
                .order_by(ChatReminder.repeat_index.desc(), ChatReminder.fire_at.desc())
            )
            found = [
                (_info(r), Chat(str(r.session_id), title or "", agent, listed, r.domain_code))
                for r, title, agent, listed in result.all()
            ]
        if not found:
            return None
        exact = [f for f in found if f[0].id == str(key)]
        live = [f for f in found if _live(f[0])]
        return (exact or live or found)[0]

    async def _row(self, session: AsyncSession, task_id: str) -> ChatReminder | None:
        return (
            await session.execute(
                select(ChatReminder)
                .where(ChatReminder.id == uuid.UUID(task_id), ChatReminder.kind == TASK)
                .with_for_update()
            )
        ).scalar_one_or_none()

    async def _reopen(
        self, ctx: SessionContext, session: AsyncSession, row: ChatReminder, now: datetime
    ) -> None:
        """Put a missed or failed run back on the books: it takes a place again, so both caps
        are counted under the chat's and the box's locks, leaving its own booking out."""
        await _lock(session, str(row.session_id))
        counts = await self.counts(
            ctx, str(row.session_id), now=now, exclude=str(row.series_id or row.id)
        )
        check_caps(counts, propose=False)
        row.fired_at = None
        row.finished_at = None
        row.outcome = None
        row.attempts = 0
        row.last_error = None
        row.run_id = None

    async def edit(
        self,
        ctx: SessionContext,
        task_id: str,
        *,
        now: datetime,
        fire_at: datetime | None = None,
        title: str | None = None,
        note: str | None = None,
        late: int | None = None,
        notify_done: bool | None = None,
        repeat_count: int | None = None,
    ) -> Reminder | None:
        """The detail sheet's Save. A moved time is checked again (the lead, and the year for
        the series' last run) and moves the rest of a repeat with it; a missed one-off given a
        time is put back on the books. A repeat may lose runs, never gain them. None when
        there is no such task; BookingRefused when a limit holds."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, task_id)
            if row is None or row.canceled_at is not None:
                return None
            info = _info(row)
            if info.awaiting_approval:
                raise BookingRefused("It still needs your OK. Answer it in its chat.", "asking")
            if row.fired_at is not None and row.finished_at is None:
                raise BookingRefused("It's running now. Change it once it's done.", "running")
            ended = _ended(info)
            if row.finished_at is not None and not ended:
                raise BookingRefused("It already ran.", "ran")
            if ended and (fire_at is None or info.repeats):
                raise BookingRefused(
                    "A missed run of a repeat can only run now or be dropped; its next run is"
                    " already booked."
                    if info.repeats
                    else "Pick a new time for it, or run it now.",
                    "ended",
                )
            if repeat_count is not None:
                if not info.repeats:
                    raise BookingRefused("Only a repeat has runs to shorten.", "runs")
                if repeat_count > (row.repeat_count or 0):
                    raise BookingRefused(
                        "A repeat can only lose runs here. For more, ask jerv for a new one.",
                        "runs",
                    )
                if repeat_count < row.repeat_index + 1:
                    raise BookingRefused("It can't end before the run that's next.", "runs")
            runs = repeat_count if repeat_count is not None else row.repeat_count
            every = row.repeat_every_minutes if info.repeats else None
            hours = late if late is not None else late_hours(info)
            when = fire_at or row.fire_at
            if fire_at is not None:
                left = (runs or 1) - row.repeat_index if info.repeats else None
                check_when(when, now, every_minutes=every, times=left)
            if ended:
                await self._reopen(ctx, session, row, now)
            if fire_at is not None and row.repeat_anchor is not None:
                row.repeat_anchor = row.repeat_anchor + (fire_at - row.fire_at)
            row.fire_at = when
            if fire_at is not None or late is not None:
                row.late_until = _late_until(when, hours, every)
            if repeat_count is not None:
                row.repeat_count = repeat_count
            if title is not None:
                row.title = row.message = title[:MAX_TITLE_CHARS]
            if note is not None and note != row.prompt:
                row.prompt = note[:MAX_NOTE_CHARS]
                # The brief tells jerv these are now the owner's words, not its own.
                row.set_by = "owner_ui"
            if notify_done is not None:
                row.notify_done = notify_done
            await session.flush()
            return _info(row)

    async def run_now(self, ctx: SessionContext, task_id: str, *, now: datetime) -> Reminder | None:
        """Due now, in the lane like any other: it queues behind a running one. A repeat's open
        run is used up early and the next keeps its own time; a missed or failed run is put
        back on the books."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, task_id)
            if row is None or row.canceled_at is not None:
                return None
            info = _info(row)
            if info.awaiting_approval:
                raise BookingRefused("It still needs your OK. Answer it in its chat.", "asking")
            if row.fired_at is not None and row.finished_at is None:
                raise BookingRefused("It's running now.", "running")
            if row.finished_at is not None:
                if not _ended(info):
                    raise BookingRefused("It already ran.", "ran")
                await self._reopen(ctx, session, row, now)
            late = now + max(RUN_NOW_WINDOW, (row.late_until or row.fire_at) - row.fire_at)
            nxt = next_run_at(info)
            if nxt is not None:
                late = min(late, max(nxt, now + SKIP_GRACE))
            row.fire_at = now
            row.late_until = late
            await session.flush()
            return _info(row)

    async def remove(self, ctx: SessionContext, task_id: str, *, now: datetime) -> bool:
        """The row's ✕ and the sheet's Cancel: a task still to run is canceled (a repeat as a
        whole, an ask declined), a missed or failed one dropped from the page. False when there
        is nothing by that id left to take back; BookingRefused while it runs."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, task_id)
            if row is None or row.canceled_at is not None:
                return False
            info = _info(row)
            if row.fired_at is not None and row.finished_at is None:
                raise BookingRefused("It's running now. It can't be taken back.", "running")
            if row.finished_at is not None and not _ended(info):
                return False
            row.canceled_at = now
            if info.repeats and _live(info):
                for other in (
                    (
                        await session.execute(
                            select(ChatReminder).where(
                                ChatReminder.series_id == row.series_id,
                                ChatReminder.kind == TASK,
                                ChatReminder.fired_at.is_(None),
                                ChatReminder.canceled_at.is_(None),
                                ChatReminder.finished_at.is_(None),
                            )
                        )
                    )
                    .scalars()
                    .all()
                ):
                    other.canceled_at = now
            await session.flush()
            return True
