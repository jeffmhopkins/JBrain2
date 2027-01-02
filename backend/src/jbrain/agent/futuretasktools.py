"""Future tasks: jerv's `future_task` tool and the bookings behind it (FUTURE_TASKS_PLAN.md).

A future task is work a chat books for later: when it comes due jerv takes one turn in that
chat on the note it left itself, and the phone hears when the work is done. It is a
`chat_reminders` row with `kind = 'task'` (migration 0358), so it reuses the reminder's claim
stamps, series columns, cascade and RLS policy, and every reminder path skips it.

The owner's bound (2026-12-22) is a ceiling he can say out loud: at most 50 on the books, each
at most 10 runs, run one at a time, never ahead of him. Booking is where the first two hold:

- Only the owner's own /chat turn in a chat whose policy is Yes schedules at once. Every other
  turn (a reminder's, a future task's, a plan step, a Task run, a relay) and every Ask first
  chat only proposes, and a proposal runs only once the owner approves it. A turn that read a
  hostile page cannot quietly book more unwatched turns, and nothing unattended refills the
  books.
- 15 minutes to a year ahead, every run of a repeat inside the year; a repeat is 2 to 10 runs,
  an hour to 90 days apart.
- 3 open per chat, 50 box-wide, a series counting once, and proposals counting toward both;
  at most one open proposal per chat, so ask cards cannot fill the caps.

Both caps are counted under a per-chat and a box-wide advisory lock, so two turns can't both
take the last place. The box-wide count is read under the owner's full context, because the
turn's domain-narrowed session would not see another domain's tasks and would undercount; only
the number crosses over, never a row.
"""

from __future__ import annotations

import contextvars
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import ColumnElement, and_, func, not_, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.remindertools import (
    MAX_PROMPT_CHARS,
    Reminder,
    _info,
    _local,
    _open,
    _open_next,
    _parse_at,
    _until,
    every_words,
    owner_turn,
    reminder_depth,
    zone_for,
)
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.tool_artifacts import artifact_domain, artifact_scopes
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import AgentSession, ChatReminder

TASK: Final = "task"
# Shorter than this is a timer's job.
MIN_LEAD: Final = timedelta(minutes=15)
# An ask needs time for the owner to see the card and answer it.
MIN_PROPOSAL_LEAD: Final = timedelta(hours=1)
# A renewal or a yearly check; every run of a repeat must fall inside it.
MAX_AHEAD: Final = timedelta(days=365)
# One chat is one thread of work; matches MAX_SERIES_PER_CHAT. A repeat counts as one.
MAX_OPEN_PER_CHAT: Final = 3
# The owner's number for the whole box (2026-12-22). A repeat counts as one.
MAX_OPEN_BOX: Final = 50
MAX_PROPOSALS_PER_CHAT: Final = 1
MAX_TITLE_CHARS: Final = 80
MAX_NOTE_CHARS: Final = MAX_PROMPT_CHARS
# A short series of check-ins, not a standing job: tighter is a timer's, wider a calendar's.
MIN_RUNS: Final = 2
MAX_RUNS: Final = 10
MIN_EVERY_MINUTES: Final = 60
MAX_EVERY_MINUTES: Final = 90 * 24 * 60
DEFAULT_LATE_HOURS: Final = 6
MIN_LATE_HOURS: Final = 1
MAX_LATE_HOURS: Final = 24
POLICIES: Final = frozenset({"ask", "yes", "never"})
# A turn that failed before the model answered (setup, model down) is tried once more, this
# long after; one that failed after it answered is not.
RETRY_AFTER: Final = timedelta(minutes=10)
MAX_ATTEMPTS: Final = 2

# Set by the future-task lane around a task's own turn (F2), so that turn can only propose,
# whatever else it inherited. Default False.
future_task_run: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "future_task_run", default=False
)


class BookingRefused(Exception):
    """A limit held. `str(exc)` names it and the way forward, in words for jerv or the owner;
    `limit` names which one for the chat's card, which words it to the owner itself."""

    def __init__(self, message: str, limit: str = "other") -> None:
        super().__init__(message)
        self.limit = limit


# A refusal in the owner's words, for a route answering the owner's own tap: the exception's
# text is written for jerv ("action list shows them").
_OWNER_WORDS: Final = {
    "chat": "This chat already holds 3 future tasks. Cancel one first.",
    "box": "Your chats already hold 50 future tasks. Cancel one on Tasks first.",
    "soon": "Pick a time at least 15 minutes ahead.",
    "far": "Every run has to fall within a year from now. Pick an earlier time.",
    "expired": "Expired: its time passed before you answered.",
    "never": "Future tasks are off in this chat. Allow them in its Settings first.",
    "approved": "It's already scheduled, so its time can't change here. Cancel it to rebook.",
}


def owner_words(exc: BookingRefused) -> str:
    return _OWNER_WORDS.get(exc.limit, str(exc))


class ProposalExpired(BookingRefused):
    """The proposal's time passed before the owner answered."""

    def __init__(self, message: str) -> None:
        super().__init__(message, "expired")


@dataclass(frozen=True)
class Booked:
    task: Reminder
    # Open future tasks on the whole box after this one. It stays out of the turn's words and
    # its card (a domain chat would learn what other domains booked); a test reads it.
    box_open: int
    # The chat's own places taken after this one, for the card's "2 of 3 here".
    chat_open: int = 0


def _open_tasks(now: datetime) -> tuple:
    """Open future tasks: not run, canceled or finished, and not a proposal whose time passed
    unanswered (the lane cancels those; until it does, a dead ask holds no place)."""
    expired_ask = and_(
        ChatReminder.proposed_at.is_not(None),
        ChatReminder.approved_at.is_(None),
        ChatReminder.fire_at <= now,
    )
    return (
        ChatReminder.kind == TASK,
        *_open(),
        ChatReminder.finished_at.is_(None),
        not_(expired_ask),
    )


def _deadline() -> ColumnElement[datetime]:
    """The last moment a run may start: its late window, or six hours for a row written
    without one (a direct insert)."""
    return func.coalesce(
        ChatReminder.late_until,
        ChatReminder.fire_at + timedelta(hours=DEFAULT_LATE_HOURS),
    )


def _waiting() -> tuple:
    """A task the lane may still start: open, not finished and not an unanswered ask."""
    return (
        ChatReminder.kind == TASK,
        *_open(),
        ChatReminder.finished_at.is_(None),
        or_(ChatReminder.proposed_at.is_(None), ChatReminder.approved_at.is_not(None)),
    )


def _place() -> ColumnElement[int]:
    """What takes one place: a series counts once, a one-off as itself."""
    return func.count(func.distinct(func.coalesce(ChatReminder.series_id, ChatReminder.id)))


def owner_wide(ctx: SessionContext) -> SessionContext:
    """The owner's full context, for the box-wide count only. The turn's own session is
    narrowed to its chat's domains, where RLS hides the rest of the box."""
    if ctx.principal_kind != "owner" or not ctx.principal_id:
        raise BookingRefused("Only the owner's chats can book future tasks.")
    return SessionContext(principal_id=ctx.principal_id, principal_kind="owner")


_BOX_LOCK: Final = "future-task-box"
# What a swept run records as its error, by why the sweep found it unfinished.
RESTARTED: Final = "The box restarted while it ran."
UNSAVED: Final = "Its result could not be saved."


async def _xact_lock(session: AsyncSession, key: str) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
    )


async def _lock(session: AsyncSession, session_id: str) -> None:
    """The chat's lock, then the box's: always in that order, so two bookings never wait on
    each other crosswise."""
    for key in (f"future-task-chat:{session_id}", _BOX_LOCK):
        await _xact_lock(session, key)


def _running() -> ColumnElement[bool]:
    """Some task's turn was started and hasn't finished: canceled or not, it still runs."""
    other = aliased(ChatReminder)
    return (
        select(other.id)
        .where(other.kind == TASK, other.fired_at.is_not(None), other.finished_at.is_(None))
        .exists()
    )


@dataclass(frozen=True)
class Counts:
    chat: int
    box: int
    chat_asks: int


def check_when(
    fire_at: datetime,
    now: datetime,
    *,
    every_minutes: int | None = None,
    times: int | None = None,
    propose: bool = False,
) -> None:
    """The lead and horizon limits, for a booking or a moved time; BookingRefused if not."""
    lead = fire_at - now
    if lead < MIN_LEAD:
        raise BookingRefused(
            "A future task must be at least 15 minutes ahead. For sooner, set a reminder.",
            "soon",
        )
    if propose and lead < MIN_PROPOSAL_LEAD:
        raise BookingRefused(
            "This one would have to ask the owner first, and an ask needs at least an hour so"
            " they can answer it. Pick a later time, or set a plain reminder instead.",
            "ask_lead",
        )
    last = fire_at
    if every_minutes and times:
        last = fire_at + timedelta(minutes=every_minutes * (times - 1))
    if last - now > MAX_AHEAD:
        if last != fire_at:
            raise BookingRefused(
                "The last run would be more than a year ahead. Use fewer runs or a shorter"
                " gap, and tell the owner when it will stop; a repeat is never extended later.",
                "far",
            )
        raise BookingRefused("A future task can be at most a year ahead.", "far")


def check_caps(counts: Counts, *, propose: bool) -> None:
    """The per-chat, box-wide and open-ask caps; BookingRefused naming the one that held."""
    if counts.chat >= MAX_OPEN_PER_CHAT:
        raise BookingRefused(
            f"This chat already has {MAX_OPEN_PER_CHAT} future tasks, the most one chat can"
            " hold (a repeat counts as one, and so does one waiting for the owner's OK)."
            " Cancel one first (action list shows them), or set a plain reminder instead.",
            "chat",
        )
    if counts.box >= MAX_OPEN_BOX:
        raise BookingRefused(
            f"The box already has {MAX_OPEN_BOX} future tasks booked, the most it holds."
            " Tell the owner: they can cancel one on the Tasks page. Or set a plain"
            " reminder instead.",
            "box",
        )
    if propose and counts.chat_asks >= MAX_PROPOSALS_PER_CHAT:
        raise BookingRefused(
            "This chat already has a future task waiting for the owner's OK. Let them"
            " answer that one before asking for another.",
            "ask",
        )


class FutureTaskRepo:
    """A chat's future tasks, read and written on RLS-scoped sessions."""

    def __init__(self, maker: async_sessionmaker[AsyncSession], sessions: AgentSessionRepo):
        self._maker = maker
        self._sessions = sessions

    async def chat(
        self, ctx: SessionContext, session_id: str
    ) -> tuple[SessionContext, str, str] | None:
        """(narrowed context, stamped domain, policy) for this chat, or None when the chat is
        not visible to `ctx`. The domain is stamped as a reminder's is."""
        info = await self._sessions.get(ctx, session_id)
        if info is None:
            return None
        narrowed = read_context(ctx.principal_id, artifact_scopes(info.domain_scopes))
        return narrowed, artifact_domain(info.domain_scopes), info.future_tasks_policy

    async def counts(
        self, ctx: SessionContext, session_id: str, *, now: datetime, exclude: str | None = None
    ) -> Counts:
        """The chat's open places, the box's and the chat's open asks, read under the owner's
        full context so another domain's tasks are counted. `exclude` leaves out one booking
        (a series by its id), for an approval re-checking its own place."""
        skip: tuple = ()
        if exclude is not None:
            key = uuid.UUID(exclude)
            skip = (func.coalesce(ChatReminder.series_id, ChatReminder.id) != key,)
        sid = uuid.UUID(session_id)
        async with scoped_session(self._maker, owner_wide(ctx)) as session:
            box = await session.scalar(select(_place()).where(*_open_tasks(now), *skip))
            chat = await session.scalar(
                select(_place()).where(*_open_tasks(now), *skip, ChatReminder.session_id == sid)
            )
            asks = await session.scalar(
                select(_place()).where(
                    *_open_tasks(now),
                    *skip,
                    ChatReminder.session_id == sid,
                    ChatReminder.approved_at.is_(None),
                    ChatReminder.proposed_at.is_not(None),
                )
            )
        return Counts(chat=int(chat or 0), box=int(box or 0), chat_asks=int(asks or 0))

    async def book(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        domain_code: str,
        title: str,
        note: str,
        fire_at: datetime,
        late_until: datetime,
        now: datetime,
        propose: bool,
        set_by: str = "turn",
        every_minutes: int | None = None,
        times: int | None = None,
        notify_done: bool = True,
    ) -> Booked:
        """Schedule a future task, or with `propose` write it as an ask the runner never claims
        until approved. Every cap is counted under the chat's and the box's locks, held to
        commit; BookingRefused names the limit that held."""
        check_when(fire_at, now, every_minutes=every_minutes, times=times, propose=propose)
        row_id = uuid.uuid4()
        series = {}
        if every_minutes and times:
            series = {
                "series_id": row_id,
                "repeat_every_minutes": every_minutes,
                "repeat_count": times,
                "repeat_anchor": fire_at,
            }
            # A run's wait never reaches the next run, so runs never stack.
            late_until = min(late_until, fire_at + timedelta(minutes=every_minutes))
        async with scoped_session(self._maker, ctx) as session:
            await _lock(session, session_id)
            counts = await self.counts(ctx, session_id, now=now)
            check_caps(counts, propose=propose)
            row = ChatReminder(
                id=row_id,
                session_id=uuid.UUID(session_id),
                domain_code=domain_code,
                kind=TASK,
                title=title,
                message=title,
                prompt=note,
                fire_at=fire_at,
                late_until=late_until,
                set_by=set_by,
                proposed_at=now if propose else None,
                notify_done=notify_done,
                **series,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return Booked(_info(row), counts.box + 1, counts.chat + 1)

    async def pending(self, ctx: SessionContext, session_id: str) -> list[Reminder]:
        """This chat's open future tasks, asks included, soonest first."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(ChatReminder)
                        .where(
                            ChatReminder.session_id == uuid.UUID(session_id),
                            ChatReminder.kind == TASK,
                            *_open(),
                            ChatReminder.finished_at.is_(None),
                        )
                        .order_by(ChatReminder.fire_at)
                    )
                )
                .scalars()
                .all()
            )
        return [_info(r) for r in rows]

    async def booking(self, ctx: SessionContext, session_id: str, task_id: str) -> list[Reminder]:
        """Every row of one booking in this chat, by its id or its series' id, in run order:
        what the chat's card reads to show where it stands now. Empty when there is none."""
        key = uuid.UUID(task_id)
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(ChatReminder)
                        .where(
                            or_(ChatReminder.id == key, ChatReminder.series_id == key),
                            ChatReminder.session_id == uuid.UUID(session_id),
                            ChatReminder.kind == TASK,
                        )
                        .order_by(ChatReminder.repeat_index, ChatReminder.fire_at)
                    )
                )
                .scalars()
                .all()
            )
        return [_info(r) for r in rows]

    async def cancel(self, ctx: SessionContext, session_id: str, task_id: str) -> bool:
        """Take back one of this chat's open future tasks; a run of a series ends the series.
        False when there is none by that id (run, canceled, another chat's, or out of scope)."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    update(ChatReminder)
                    .where(
                        ChatReminder.id == uuid.UUID(task_id),
                        ChatReminder.session_id == uuid.UUID(session_id),
                        ChatReminder.kind == TASK,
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
                    .where(
                        ChatReminder.series_id == row.series_id,
                        ChatReminder.kind == TASK,
                        *_open(),
                    )
                    .values(canceled_at=func.now())
                )
            return True

    async def approve(
        self,
        ctx: SessionContext,
        session_id: str,
        task_id: str,
        *,
        now: datetime,
        fire_at: datetime | None = None,
    ) -> Reminder | None:
        """The ask card's *Schedule it* (or, with `fire_at`, *Pick another time*). The row is
        locked; one whose time passed is refused as expired; both caps are counted again under
        the same locks a booking takes, leaving this ask's own place out. None when there is
        no open ask by that id; an already approved one comes back as it is, unless a new
        time came with it, which it can no longer take. A chat whose policy turned to Never
        since the ask was made refuses it: the owner's switch is the later word."""
        async with scoped_session(self._maker, ctx) as session:
            await _lock(session, session_id)
            # Read under the lock, so a Never set while this waited still holds.
            policy = (
                await session.execute(
                    select(AgentSession.future_tasks_policy).where(
                        AgentSession.id == uuid.UUID(session_id)
                    )
                )
            ).scalar_one_or_none()
            if policy is None:
                return None
            if policy == "never":
                raise BookingRefused(
                    "Future tasks are turned off in this chat now. Allow them in the chat's"
                    " Settings first, or let this ask go.",
                    "never",
                )
            row = (
                await session.execute(
                    select(ChatReminder)
                    .where(
                        ChatReminder.id == uuid.UUID(task_id),
                        ChatReminder.session_id == uuid.UUID(session_id),
                        ChatReminder.kind == TASK,
                        ChatReminder.proposed_at.is_not(None),
                        *_open(),
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            if row.approved_at is not None:
                if fire_at is not None:
                    raise BookingRefused(
                        "It is already scheduled. Cancel it and ask again for another time.",
                        "approved",
                    )
                return _info(row)
            if row.fire_at <= now:
                raise ProposalExpired(
                    "Expired: its time passed before it was answered. Ask jerv to book it again."
                )
            if fire_at is not None:
                check_when(
                    fire_at, now, every_minutes=row.repeat_every_minutes, times=row.repeat_count
                )
                window = (row.late_until or row.fire_at) - row.fire_at
                row.fire_at = fire_at
                row.late_until = fire_at + window
                if row.series_id is not None:
                    row.repeat_anchor = fire_at
            counts = await self.counts(
                ctx, session_id, now=now, exclude=str(row.series_id or row.id)
            )
            check_caps(counts, propose=False)
            row.approved_at = now
            await session.flush()
            return _info(row)

    async def decline(self, ctx: SessionContext, session_id: str, task_id: str) -> bool:
        """The ask card's *Don't*: the ask is taken back, a proposed series as a whole. False
        when there is no unanswered ask by that id."""
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                update(ChatReminder)
                .where(
                    or_(
                        ChatReminder.id == uuid.UUID(task_id),
                        ChatReminder.series_id == uuid.UUID(task_id),
                    ),
                    ChatReminder.session_id == uuid.UUID(session_id),
                    ChatReminder.kind == TASK,
                    ChatReminder.proposed_at.is_not(None),
                    ChatReminder.approved_at.is_(None),
                    *_open(),
                )
                .values(canceled_at=func.now())
                .returning(ChatReminder.id)
            )
            return bool(result.all())


class FutureTaskLaneRepo:
    """The lane's reads and writes (FUTURE_TASKS_PLAN §5): every one runs under the owner's
    whole context, as the reminder runner's do, since the lane serves every chat."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def expire_asks(self, ctx: SessionContext, *, now: datetime) -> int:
        """Cancel every ask whose time came unanswered (a proposed series as a whole: only
        its first run is ever open). How many."""
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                update(ChatReminder)
                .where(
                    ChatReminder.kind == TASK,
                    *_open(),
                    ChatReminder.proposed_at.is_not(None),
                    ChatReminder.approved_at.is_(None),
                    ChatReminder.fire_at <= now,
                )
                .values(canceled_at=now)
                .returning(ChatReminder.id)
            )
            return len(result.all())

    async def miss_late(self, ctx: SessionContext, *, now: datetime) -> list[Reminder]:
        """Mark `missed` every task whose late window ended before it could start, and open a
        repeat's next run (which skips the slots that passed). The missed ones, oldest first."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        update(ChatReminder)
                        .where(*_waiting(), _deadline() < now)
                        .values(outcome="missed", finished_at=now)
                        .returning(ChatReminder)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                await _open_next(session, row, now)
        return sorted((_info(r) for r in rows), key=lambda r: r.fire_at)

    async def due(self, ctx: SessionContext, *, now: datetime) -> list[Reminder]:
        """Tasks that may start now, oldest first."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(ChatReminder)
                        .where(*_waiting(), ChatReminder.fire_at <= now, _deadline() >= now)
                        .order_by(ChatReminder.fire_at, ChatReminder.id)
                    )
                )
                .scalars()
                .all()
            )
        return [_info(r) for r in rows]

    async def claim(
        self, ctx: SessionContext, task_ids: list[str], *, now: datetime
    ) -> list[Reminder]:
        """Stamp these tasks' turn as started, counting the attempt, and open each repeat's
        next run in the same transaction. Only the ones still waiting and due come back: a
        cancel or an edit that moved one won the race. None while another task's turn runs,
        whichever process started it: the box's lock orders the claims, and the update is a
        statement after it, so it sees the last claim's stamp."""
        async with scoped_session(self._maker, ctx) as session:
            await _xact_lock(session, _BOX_LOCK)
            rows = (
                (
                    await session.execute(
                        update(ChatReminder)
                        .where(
                            ChatReminder.id.in_([uuid.UUID(t) for t in task_ids]),
                            *_waiting(),
                            ChatReminder.fire_at <= now,
                            _deadline() >= now,
                            not_(_running()),
                        )
                        .values(fired_at=now, attempts=ChatReminder.attempts + 1)
                        .returning(ChatReminder)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                await _open_next(session, row, now)
        return sorted((_info(r) for r in rows), key=lambda r: r.fire_at)

    async def finish(
        self,
        ctx: SessionContext,
        task_ids: list[str],
        *,
        now: datetime,
        outcome: str,
        run_id: str | None = None,
        error: str | None = None,
    ) -> None:
        values: dict[str, object] = {"outcome": outcome, "finished_at": now, "last_error": error}
        if run_id is not None:
            values["run_id"] = uuid.UUID(run_id)
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(ChatReminder)
                .where(
                    ChatReminder.id.in_([uuid.UUID(t) for t in task_ids]),
                    ChatReminder.kind == TASK,
                )
                .values(**values)
            )

    async def retry(self, ctx: SessionContext, task_id: str, *, now: datetime, error: str) -> bool:
        """Hand a claimed task back to run again `RETRY_AFTER` from now, its late window
        stretched to cover that much but never past a repeat's next run. False, with the task
        left for the caller to fail, when the retry would not fit before that run."""
        at = now + RETRY_AFTER
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    select(ChatReminder)
                    .where(ChatReminder.id == uuid.UUID(task_id), ChatReminder.kind == TASK)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None or row.canceled_at is not None:
                return False
            late = max(row.late_until or row.fire_at, at + RETRY_AFTER)
            info = _info(row)
            if info.repeats and info.repeat_anchor is not None:
                nxt = info.repeat_anchor + timedelta(
                    minutes=(info.every_minutes or 0) * (info.repeat_index + 1)
                )
                late = min(late, nxt)
            if late < at:
                return False
            row.fired_at = None
            row.fire_at = at
            row.late_until = late
            row.last_error = error
            return True

    async def orphans(
        self, ctx: SessionContext, *, now: datetime, reason: str = RESTARTED
    ) -> list[Reminder]:
        """Fail every task whose turn was started and never finished: the process that ran it
        is gone. Run when a lane starts, before its first claim, since one process runs the
        lane. Under the box's lock, so no claim lands mid-sweep, and a canceled one is closed
        too, or it would hold every later claim. The failed ones, to tell the phone."""
        async with scoped_session(self._maker, ctx) as session:
            await _xact_lock(session, _BOX_LOCK)
            rows = (
                (
                    await session.execute(
                        update(ChatReminder)
                        .where(
                            ChatReminder.kind == TASK,
                            ChatReminder.fired_at.is_not(None),
                            ChatReminder.finished_at.is_(None),
                        )
                        .values(
                            outcome="failed",
                            finished_at=now,
                            last_error=reason,
                        )
                        .returning(ChatReminder)
                    )
                )
                .scalars()
                .all()
            )
        return sorted((_info(r) for r in rows if r.canceled_at is None), key=lambda r: r.fire_at)


def _whole(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else None


def _series_from(arguments: dict) -> tuple[int, int] | None | str:
    """(every_minutes, times) for a repeat, None for a one-off, or why not."""
    every, times = arguments.get("every_minutes"), arguments.get("times")
    if every is None and times is None:
        return None
    if every is None or times is None:
        return "A repeating future task needs both every_minutes and times."
    e, t = _whole(every), _whole(times)
    if e is None or t is None:
        return "every_minutes and times must be whole numbers."
    if not MIN_EVERY_MINUTES <= e <= MAX_EVERY_MINUTES:
        return (
            f"every_minutes must be {MIN_EVERY_MINUTES} to {MAX_EVERY_MINUTES} (an hour to 90"
            " days). For tighter, set a repeating reminder."
        )
    if not MIN_RUNS <= t <= MAX_RUNS:
        return (
            f"times must be {MIN_RUNS} to {MAX_RUNS}; for one run, leave both out. A repeat is"
            " never extended later, so fit the ask into these and tell the owner when it ends."
        )
    return e, t


def _late_from(arguments: dict) -> int | str:
    raw = arguments.get("late_hours")
    if raw is None:
        return DEFAULT_LATE_HOURS
    hours = _whole(raw)
    if hours is None or not MIN_LATE_HOURS <= hours <= MAX_LATE_HOURS:
        return f"late_hours must be a whole number from {MIN_LATE_HOURS} to {MAX_LATE_HOURS}."
    return hours


_WIDGET_RUN = re.compile(
    # Not "update": "update the budget widget figures" is ordinary English, not a widget run.
    r"\bwidget\s+(run|refresh)\b|\b(re)?(run|refresh|redraw)\b[^.]{0,40}\bwidget\b",
    re.I,
)
_CHAINED = re.compile(
    r"\b(book|set|schedule|queue|plan)\b[^.]{0,40}\b(next|another|again|following|one more"
    r"|follow-?up)\b"
    r"|\bfuture[_ ]task\s+set\b|\bnext\s+block\b",
    re.I,
)


def widget_refresh(text: str, *, repeats: bool) -> bool:
    """A booking whose work is rerunning a widget again and again: a repeat, or one that books
    the next one. One future task that runs a widget once and reports stays allowed."""
    return bool(_WIDGET_RUN.search(text)) and (repeats or bool(_CHAINED.search(text)))


def outside_source(reads: Sequence[str]) -> str:
    """Where a turn's outside text came from, in words for the model to pass on: the owner
    told "an attached file" can judge the ask, where a bare "outside text" leaves them
    guessing which page."""
    seen: list[str] = []
    for read in reads:
        if read == "history":
            words = "outside text read earlier in this chat"
        elif read == "attachments":
            words = "an attached file"
        elif read == "helpers":
            words = "a helper's report"
        elif read == "widget_ask":
            words = "a widget's Ask Dave message, written when the widget was saved"
        elif read == "watch":
            words = "a widget watch's feed, which woke this turn"
        elif read == "desk":
            words = "a builder's draft on the desk"
        else:
            words = f"this turn's {read} call"
        if words not in seen:
            seen.append(words)
    return f"it follows {' and '.join(seen) or 'outside text'}"


def may_schedule(policy: str, *, read_outside: bool = False) -> bool:
    """Whether this turn books at once rather than asking: only the owner's own /chat turn,
    in a chat whose policy is Yes, before it has read any outside text. A reminder's, a future
    task's, a plan step, a Task run or a relay only ever proposes; so does an owner turn once
    a page, a mail, a note or a search result reached it, since that text may be what is
    asking for the booking."""
    return (
        policy == "yes"
        and owner_turn.get()
        and not read_outside
        and reminder_depth.get() is None
        and not future_task_run.get()
    )


def _short(task: Reminder) -> str:
    return (task.series_id or task.id)[:8]


def _runs_words(task: Reminder) -> str:
    if not task.repeats:
        return ""
    every = every_words(task.every_minutes or 0)
    return f"{every}, run {task.repeat_index + 1} of {task.repeat_count}"


CARD_VIEW: Final = "future_task"


def _card(
    state: str,
    session_id: str,
    *,
    title: str,
    fire_at: datetime,
    every: int | None,
    times: int | None,
    extra: dict[str, object],
) -> ViewPayload:
    """The chat's card for a booking (mock E), an ask (F) or a refusal (H). Data only: the
    card words the state and the limit itself, and reads the booking again for where it
    stands now, so a reload shows an answered ask answered."""
    data: dict[str, object] = {
        "state": state,
        "session_id": session_id,
        "title": title,
        "fire_at": fire_at.isoformat(),
        **extra,
    }
    if every and times:
        data["every_minutes"] = every
        data["times"] = times
        data["last_at"] = (fire_at + timedelta(minutes=every * (times - 1))).isoformat()
    return ViewPayload(view=CARD_VIEW, data=data)


def build_future_task_handlers(repo: FutureTaskRepo) -> dict[str, ToolHandler]:
    async def future_task_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        action = str(arguments.get("action") or "set").strip().lower()
        zone = zone_for(ctx.timezone)
        now = datetime.now(UTC)
        if not ctx.agent_session_id:
            return "A future task belongs to a chat, and this run has none."
        session_id = ctx.agent_session_id
        resolved = await repo.chat(ctx.session, session_id)
        if resolved is None:
            return "This chat's future tasks can't be reached from here."
        scoped, domain, policy = resolved

        if action == "list":
            pending = await repo.pending(scoped, session_id)
            if not pending:
                return ToolOutput("No future tasks are booked in this chat.", result_brief="none")
            lines = []
            for t in pending:
                state = " (waiting for the owner's OK)" if t.awaiting_approval else ""
                runs = f" ({_runs_words(t)})" if t.repeats else ""
                lines.append(
                    f"- {_short(t)}: {_local(t.fire_at, zone, now)} ({_until(t.fire_at, now)}):"
                    f" {t.title}{runs}{state}"
                )
            return ToolOutput(
                f"Future tasks in this chat ({len(pending)} of {MAX_OPEN_PER_CHAT}):\n"
                + "\n".join(lines),
                result_brief=f"{len(pending)} booked",
            )

        if action == "cancel":
            ref = str(arguments.get("id") or "").strip().lower()
            if not ref:
                return "cancel needs the future task's id, from action list."
            seen: dict[str, Reminder] = {}
            for t in await repo.pending(scoped, session_id):
                if t.id.startswith(ref) or (t.series_id or "").startswith(ref):
                    seen.setdefault(t.series_id or t.id, t)
            matches = list(seen.values())
            if len(matches) != 1:
                return (
                    f"No open future task {ref!r} in this chat."
                    if not matches
                    else f"{ref!r} matches more than one future task; give more of the id."
                )
            target = matches[0]
            if not await repo.cancel(scoped, session_id, target.id):
                return f"Future task {ref!r} already ran or was canceled."
            ended = " and the rest of its series" if target.repeats else ""
            return ToolOutput(
                f"Canceled the future task {target.title!r}{ended}.", result_brief="canceled"
            )

        if action != "set":
            return f"action must be set, list or cancel, not {action!r}."
        if policy == "never":
            return (
                "The owner turned future tasks off in this chat. Set a plain reminder instead,"
                " or tell the owner they can allow them in this chat's Settings."
            )
        title = " ".join(str(arguments.get("title") or "").split())
        if not title:
            return "set needs a short title, the words the owner sees on the Tasks page."
        if len(title) > MAX_TITLE_CHARS:
            return f"Keep the title under {MAX_TITLE_CHARS} characters."
        note = str(arguments.get("note") or "").strip()
        if not note:
            return (
                "set needs the note: what you will do when it comes due, written for yourself"
                " with the ids and details you will need."
            )
        if len(note) > MAX_NOTE_CHARS:
            return f"Keep the note under {MAX_NOTE_CHARS} characters."
        at = str(arguments.get("at") or "").strip()
        if not at:
            return "set needs at: an ISO date-time like '2027-01-05T09:00', or a clock time."
        when = _parse_at(at, zone, now)
        if when is None:
            return (
                f"Couldn't read {at!r} as a time. Use an ISO date-time like '2027-01-05T09:00'"
                " or a clock time like '17:30'."
            )
        series = _series_from(arguments)
        if isinstance(series, str):
            return series
        late = _late_from(arguments)
        if isinstance(late, str):
            return late
        every, times = series if series else (None, None)
        if widget_refresh(f"{title} {note}", repeats=bool(series)):
            # On the box jerv planned five chained tasks to rerun one widget for ten days, a turn
            # each, before finding that a widget schedule does it with no turn at all.
            return ToolOutput(
                "Not booked: a widget that reruns on a cadence is a widget schedule, not future"
                " tasks. Use widget schedule (freq hours with every and until, or daily at set"
                " times): one OK, no turn of yours per run, its alert pushes the owner. A single"
                " future task may still run it once and report.",
                result_brief="not booked",
            )
        window = timedelta(hours=late)
        if every:
            window = min(window, timedelta(minutes=every))
        propose = not may_schedule(policy, read_outside=ctx.read_outside)
        try:
            booked = await repo.book(
                scoped,
                session_id,
                domain_code=domain,
                title=title,
                note=note,
                fire_at=when,
                late_until=when + window,
                now=now,
                propose=propose,
                set_by="owner_turn" if owner_turn.get() else "turn",
                every_minutes=every,
                times=times,
            )
        except BookingRefused as exc:
            # Keyed by the words too: two unnamed limits ("other") are different refusals.
            key = f"{exc.limit}:{exc}"
            again = key in ctx.refusals_shown
            ctx.refusals_shown.add(key)
            return ToolOutput(
                str(exc)
                + (" (The owner already has this turn's card saying so.)" if again else ""),
                view=None
                if again
                else _card(
                    "refused",
                    session_id,
                    title=title,
                    fire_at=when,
                    every=every,
                    times=times,
                    extra={"limit": exc.limit},
                ),
                result_brief="not booked",
            )
        task = booked.task
        local = _local(when, zone, now)
        cadence = ""
        if every and times:
            last = _local(when + timedelta(minutes=every * (times - 1)), zone, now)
            cadence = f", then {every_words(every)}, {times} runs in all (the last at {last})"
        card = {
            "task_id": task.series_id or task.id,
            "chat_open": booked.chat_open,
            "chat_max": MAX_OPEN_PER_CHAT,
        }
        if propose:
            if policy == "ask":
                why, reason = "this chat asks first", "ask_first"
            elif owner_turn.get() and ctx.read_outside:
                why = f"{outside_source(ctx.outside_reads)}, so the owner confirms it"
                reason = "outside"
            else:
                why, reason = "only the owner's own turn can book one outright", "not_owner"
            return ToolOutput(
                f"Proposed future task {_short(task)}: {title!r} at {local}"
                f" ({_until(when, now)}){cadence}. It is not booked yet ({why}): the owner sees"
                " an ask card in this chat, and it runs only if they say Schedule it. Tell the"
                " owner what you asked for and why.",
                view=_card(
                    "asking",
                    session_id,
                    title=title,
                    fire_at=when,
                    every=every,
                    times=times,
                    extra={**card, "note": note, "reason": reason},
                ),
                result_brief=f"asked, {local}",
            )
        return ToolOutput(
            f"Future task {_short(task)} booked: {title!r} at {local} ({_until(when, now)})"
            f"{cadence}. When it comes due you get one turn in this chat on your note, and the"
            " owner's phone hears when the work is done. If it can't start within"
            f" {late} h of its time it is missed. Cancel this id to take it back.",
            view=_card(
                "scheduled",
                session_id,
                title=title,
                fire_at=when,
                every=every,
                times=times,
                extra=card,
            ),
            result_brief=f"{local}, {_until(when, now)}",
        )

    return {"future_task": future_task_tool}
