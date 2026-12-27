"""Widget watches: a widget rerun on a schedule, with the box's alert rules on each run
(WIDGETS_PLAN.md §6, W3).

A watch is a `chat_reminders` row of `kind = 'watch'` (W3's migration), as a future task is one of
`kind = 'task'`: it reuses the session cascade, the domain policy, the retention hold and the
proposal stamps. `fire_at` is the next run; the lane (`agent/watchlane.py`) claims a due watch by
moving `fire_at` forward in the same statement, so two ticks never run one watch twice. Every
reminder and future-task read names its own kind, so none of them sees a watch.

Only the owner's own clean turn sets a watch outright (`widgets.may_save`, the rule a widget's
sources use); any other turn leaves an ask the owner answers on the receipt card, bound to what
the card showed (`digest`). A watch runs only an approved widget, at most one per widget, three
per chat and ten on the box (counted under the owner's full context, as future tasks are, so a
domain chat cannot learn how many other domains hold), every 1 to 60 minutes, and it ends within
48 hours.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import DateTime, and_, case, func, literal, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.futuretasktools import owner_wide
from jbrain.agent.url_provenance import names_a_site
from jbrain.agent.watchalerts import Counts
from jbrain.agent.widgets import code_key, pretty_name
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import AgentSession, ChatReminder, ChatWidget

WATCH: Final = "watch"
MIN_EVERY_SECONDS: Final = 60
MAX_EVERY_SECONDS: Final = 3600
MAX_AHEAD: Final = timedelta(hours=48)
MAX_PER_CHAT: Final = 3
MAX_ON_BOX: Final = 10
MAX_RULE_CHARS: Final = 160
# Dead-man (§6): after this many failed runs in a row the owner is told once, and the watch keeps
# trying at the slower pace until it expires.
DEAD_AFTER: Final = 3
DEAD_EVERY_SECONDS: Final = 300
_BOX_LOCK: Final = "widget-watch-box"
# The column's own cap (migration 0403): a push line is one short line already.
MAX_PUSH_LINE: Final = 300


class WatchRefused(Exception):
    """A watch that can't be set or changed, in words for Dave (or, from a route, the owner)."""


class StaleWatch(WatchRefused):
    """The receipt card's answer is about a watch ask that changed since it was drawn."""


_STALE: Final = "This watch or its widget's code changed since this card. Answer the newer one."


def watch_digest(
    widget_id: str,
    every_seconds: int,
    expires_at: datetime,
    push_when: str,
    wake_when: str,
    code: str = "",
) -> str:
    """What the owner's Allow on a watch ask is bound to: the widget, the cadence, the end and
    the two rules the card showed, and the widget's code and hold as they stood then (`code`,
    `widgets.code_key`). Unwatched, a turn may re-save the code outright; without the code in
    here a tainted turn could re-save it after the ask and the old card would still start it.
    The widget's own alert words are bound by its approval."""
    body = {
        "widget": widget_id,
        "every": every_seconds,
        "until": expires_at.isoformat(),
        "push": push_when,
        "wake": wake_when,
    }
    if code:
        body["code"] = code
    return hashlib.sha256(json.dumps(body, separators=(",", ":")).encode()).hexdigest()


def check_every(raw: object) -> int:
    """Minutes as Dave writes them, as the seconds the row keeps: 1 to 60 minutes."""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise WatchRefused("every_minutes is a number of minutes, 1 to 60.")
    seconds = round(float(raw) * 60)
    if not MIN_EVERY_SECONDS <= seconds <= MAX_EVERY_SECONDS:
        raise WatchRefused("every_minutes must be 1 to 60.")
    return seconds


def check_until(raw: object, hours: object, now: datetime) -> datetime:
    """When the watch ends: `until` (an ISO time with its offset) or `for_hours` from now, at
    most 48 hours ahead. Required: a watch never runs forever."""
    if raw:
        try:
            when = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError as exc:
            raise WatchRefused("until is an ISO time like 2026-12-26T18:15:00-08:00.") from exc
        if when.tzinfo is None:
            raise WatchRefused("until needs its UTC offset, like 2026-12-26T18:15:00-08:00.")
    elif hours is not None and not isinstance(hours, bool) and isinstance(hours, int | float):
        when = now + timedelta(hours=float(hours))
    else:
        raise WatchRefused(
            "A watch needs an end: until (an ISO time) or for_hours, at most 48 hours ahead."
        )
    if when <= now + timedelta(minutes=1):
        raise WatchRefused("until must be in the future.")
    if when - now > MAX_AHEAD:
        raise WatchRefused("A watch ends within 48 hours; set an earlier until.")
    return when


def check_rule(raw: object, what: str) -> str:
    """A receipt line ("a plane inside 10 nm of SLC-4E"): Dave's description of what the code
    alerts on, shown to the owner on the card and never sent anywhere, still held to one short
    line that names no site."""
    rule = " ".join(str(raw or "").split())
    if len(rule) > MAX_RULE_CHARS:
        raise WatchRefused(f"{what} must be at most {MAX_RULE_CHARS} characters.")
    if rule and names_a_site(rule):
        raise WatchRefused(f"{what} must not name a site or address.")
    return rule


@dataclass(frozen=True)
class Watch:
    id: str
    session_id: str
    widget_id: str
    every_seconds: int
    expires_at: datetime
    fire_at: datetime
    created_at: datetime
    set_by: str = "turn"
    push_when: str = ""
    wake_when: str = ""
    paused_at: datetime | None = None
    proposed_at: datetime | None = None
    approved_at: datetime | None = None
    fired_at: datetime | None = None
    canceled_at: datetime | None = None
    outcome: str | None = None
    alert_state: dict[str, Any] = field(default_factory=dict)
    alert_day: date | None = None
    pushes_today: int = 0
    wakes_today: int = 0
    failures_in_row: int = 0
    last_watch_run_at: datetime | None = None
    dead_told_at: datetime | None = None
    last_error: str | None = None
    last_push_at: datetime | None = None
    last_push_line: str | None = None
    # The widget's code and hold as the repo read them with the watch, for the digest.
    code_key: str = ""
    # Its code was last set by a turn other than the owner's clean one, nor allowed since.
    code_changed: bool = False

    @property
    def open(self) -> bool:
        return self.fired_at is None and self.canceled_at is None

    @property
    def asking(self) -> bool:
        return self.open and self.approved_at is None and self.proposed_at is not None

    def state(self, now: datetime) -> str:
        """asking, watching, paused, or ended (stopped, declined, expired)."""
        if not self.open or self.expires_at <= now:
            return "ended"
        if self.asking:
            return "asking"
        return "paused" if self.paused_at is not None else "watching"

    @property
    def digest(self) -> str:
        return watch_digest(
            self.widget_id,
            self.every_seconds,
            self.expires_at,
            self.push_when,
            self.wake_when,
            self.code_key,
        )

    @property
    def counts(self) -> Counts:
        return Counts(self.alert_day, self.pushes_today, self.wakes_today)

    @property
    def dead(self) -> bool:
        return self.failures_in_row >= DEAD_AFTER


def _watch(row: ChatReminder) -> Watch:
    assert row.widget_id is not None and row.every_seconds is not None
    assert row.expires_at is not None
    return Watch(
        id=str(row.id),
        session_id=str(row.session_id),
        widget_id=str(row.widget_id),
        every_seconds=row.every_seconds,
        expires_at=row.expires_at,
        fire_at=row.fire_at,
        created_at=row.created_at,
        set_by=row.set_by,
        push_when=row.push_when or "",
        wake_when=row.wake_when or "",
        paused_at=row.paused_at,
        proposed_at=row.proposed_at,
        approved_at=row.approved_at,
        fired_at=row.fired_at,
        canceled_at=row.canceled_at,
        outcome=row.outcome,
        alert_state=dict(row.alert_state or {}),
        alert_day=row.alert_day,
        pushes_today=row.pushes_today,
        wakes_today=row.wakes_today,
        failures_in_row=row.failures_in_row,
        last_watch_run_at=row.last_watch_run_at,
        dead_told_at=row.dead_told_at,
        last_error=row.last_error,
        last_push_at=row.last_push_at,
        last_push_line=row.last_push_line,
    )


def _kind() -> tuple:
    return (ChatReminder.kind == WATCH,)


def _open(now: datetime) -> tuple:
    """Holding a place: not stopped, declined or ended, and not past its end."""
    return (
        ChatReminder.kind == WATCH,
        ChatReminder.fired_at.is_(None),
        ChatReminder.canceled_at.is_(None),
        ChatReminder.expires_at > now,
    )


@dataclass(frozen=True)
class Ended:
    """A watch the lane closed: `told` whether the owner should hear of it (it ended while the
    box was down, or while it was failing), with `outcome` done or failed."""

    watch: Watch
    told: bool


@dataclass(frozen=True)
class RunOutcome:
    """What the lane writes back after one run."""

    error: str | None
    alert_state: dict[str, Any]
    counts: Counts
    dead_told: bool = False
    # Set while the watch is failing: the next try waits at least the dead-man pace.
    next_at: datetime | None = None
    # The words of the push this run is about to send, and when: kept for the watch's rows.
    pushed: str | None = None
    pushed_at: datetime | None = None


@dataclass(frozen=True)
class Listed:
    """A watch with what the box-wide views name it by: its chat, that chat's agent, its
    widget (its slug, the title the owner reads, and its newest picture), and the firewall
    domain its row is stamped with."""

    watch: Watch
    chat_title: str
    agent: str
    widget_name: str
    domain: str
    widget_title: str = ""
    image_id: str | None = None
    last_ok_at: datetime | None = None


class WatchRepo:
    """A chat's watches, read and written on RLS-scoped sessions."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def _lock(self, session: AsyncSession, session_id: str) -> None:
        # The chat's lock, then the box's, always in that order.
        for key in (f"widget-watch-chat:{session_id}", _BOX_LOCK):
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
            )

    async def counts(
        self, ctx: SessionContext, session_id: str, *, now: datetime
    ) -> tuple[int, int]:
        """(the chat's open watches, the box's), under the owner's full context."""
        async with scoped_session(self._maker, owner_wide(ctx)) as session:
            box = await session.scalar(select(func.count()).where(*_open(now)))
            chat = await session.scalar(
                select(func.count()).where(
                    *_open(now), ChatReminder.session_id == uuid.UUID(session_id)
                )
            )
        return int(chat or 0), int(box or 0)

    async def set(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        domain_code: str,
        widget_id: str,
        every_seconds: int,
        expires_at: datetime,
        push_when: str,
        wake_when: str,
        propose: bool,
        set_by: str,
        now: datetime,
    ) -> Watch:
        """Set the widget's watch, or with `propose` leave it as an ask. A widget's open watch
        is changed in place, except an approved one, which only the owner's own turn changes
        (an ask beside it would be a second watch). Caps are counted under both locks."""
        async with scoped_session(self._maker, ctx) as session:
            await self._lock(session, session_id)
            row = (
                await session.scalars(
                    select(ChatReminder)
                    .where(
                        ChatReminder.widget_id == uuid.UUID(widget_id),
                        ChatReminder.session_id == uuid.UUID(session_id),
                        *_kind(),
                        ChatReminder.fired_at.is_(None),
                        ChatReminder.canceled_at.is_(None),
                    )
                    .with_for_update()
                )
            ).first()
            if row is not None and row.expires_at is not None and row.expires_at <= now:
                # Past its end and not swept yet: it holds no place, and gives way.
                row.fired_at = row.finished_at = now
                row.outcome = "done" if row.approved_at is not None else "missed"
                await session.flush()
                row = None
            if row is not None and row.approved_at is not None and propose:
                raise WatchRefused(
                    "This widget is already watched, and only the owner changes a running"
                    " watch. Tell them what you'd change; they can stop it on its card and"
                    " you can set a new one."
                )
            if row is None:
                chat, box = await self.counts(ctx, session_id, now=now)
                if chat >= MAX_PER_CHAT:
                    raise WatchRefused(
                        f"This chat already has {MAX_PER_CHAT} watches; stop one first."
                    )
                if box >= MAX_ON_BOX:
                    raise WatchRefused(
                        f"The box already runs {MAX_ON_BOX} watches; one has to end first."
                    )
                row = ChatReminder(
                    id=uuid.uuid4(),
                    session_id=uuid.UUID(session_id),
                    domain_code=domain_code,
                    kind=WATCH,
                    message="",
                    widget_id=uuid.UUID(widget_id),
                    created_at=now,
                    alert_state={},
                )
                session.add(row)
            row.every_seconds = every_seconds
            row.expires_at = expires_at
            row.push_when = push_when
            row.wake_when = wake_when
            row.set_by = set_by
            row.fire_at = now
            row.paused_at = None
            row.proposed_at = now if propose else None
            row.approved_at = None if propose else now
            row.failures_in_row = 0
            row.dead_told_at = None
            await session.flush()
            await session.refresh(row)
            return await self._bound(session, row)

    @staticmethod
    async def _bound(session: AsyncSession, row: ChatReminder) -> Watch:
        """The watch with its widget's code read beside it: the card's digest binds it."""
        return WatchRepo._bind(row, await session.get(ChatWidget, row.widget_id))

    @staticmethod
    def _bind(row: ChatReminder, widget: ChatWidget | None) -> Watch:
        watch = _watch(row)
        if widget is None:
            return watch
        return replace(
            watch,
            code_key=code_key(widget.code, widget.alert_hold),
            code_changed=not widget.code_by_owner,
        )

    async def _row(
        self, session: AsyncSession, watch_id: str, session_id: str | None = None
    ) -> ChatReminder | None:
        query = select(ChatReminder).where(ChatReminder.id == uuid.UUID(watch_id), *_kind())
        if session_id is not None:
            query = query.where(ChatReminder.session_id == uuid.UUID(session_id))
        return (await session.scalars(query.with_for_update())).first()

    async def get(self, ctx: SessionContext, watch_id: str) -> Watch | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await session.scalar(
                select(ChatReminder).where(ChatReminder.id == uuid.UUID(watch_id), *_kind())
            )
            return await self._bound(session, row) if row is not None else None

    async def for_widget(self, ctx: SessionContext, widget_id: str) -> Watch | None:
        """The widget's open watch (asking, running or paused), if any."""
        async with scoped_session(self._maker, ctx) as session:
            row = await session.scalar(
                select(ChatReminder).where(
                    ChatReminder.widget_id == uuid.UUID(widget_id),
                    *_kind(),
                    ChatReminder.fired_at.is_(None),
                    ChatReminder.canceled_at.is_(None),
                )
            )
            return await self._bound(session, row) if row is not None else None

    async def chat(self, ctx: SessionContext, session_id: str) -> list[Watch]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.scalars(
                select(ChatReminder)
                .where(
                    ChatReminder.session_id == uuid.UUID(session_id),
                    *_kind(),
                    ChatReminder.fired_at.is_(None),
                    ChatReminder.canceled_at.is_(None),
                )
                .order_by(ChatReminder.created_at)
            )
            return [await self._bound(session, r) for r in rows]

    async def listed(
        self,
        ctx: SessionContext,
        *,
        now: datetime,
        ended_since: datetime | None = None,
        limit: int = 50,
    ) -> list[Listed]:
        """Every watch `ctx` can see, across chats: the open ones (asking, running, paused, or
        past their end and not swept yet), and with `ended_since` those that ended after it.
        The Tasks page reads it under the owner's whole context, so a firewalled chat's watch
        is counted there and nowhere narrower; the debug view reads the ended ones too."""
        still = and_(ChatReminder.fired_at.is_(None), ChatReminder.canceled_at.is_(None))
        which = still
        if ended_since is not None:
            which = or_(
                still,
                ChatReminder.fired_at >= ended_since,
                ChatReminder.canceled_at >= ended_since,
            )
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(
                        ChatReminder,
                        AgentSession.title,
                        AgentSession.agent,
                        ChatWidget,
                    )
                    .join(AgentSession, AgentSession.id == ChatReminder.session_id)
                    .outerjoin(ChatWidget, ChatWidget.id == ChatReminder.widget_id)
                    .where(*_kind(), which)
                    .order_by(ChatReminder.created_at.desc())
                    .limit(limit)
                )
            ).all()
            out: list[Listed] = []
            # The widget comes in the join, not one read per watch: the chats list asks for
            # this on every load.
            for row, title, agent, widget in rows:
                out.append(
                    Listed(
                        watch=self._bind(row, widget),
                        chat_title=title or "",
                        agent=agent or "",
                        widget_name=widget.name if widget else "",
                        domain=row.domain_code,
                        widget_title=(widget.title or pretty_name(widget.name)) if widget else "",
                        image_id=str(widget.last_image_id)
                        if widget and widget.last_image_id
                        else None,
                        last_ok_at=widget.last_ok_at if widget else None,
                    )
                )
        return out

    async def approve(
        self, ctx: SessionContext, session_id: str, watch_id: str, *, digest: str, now: datetime
    ) -> Watch | None:
        """The receipt card's Allow: the ask starts running now. None when no ask waits;
        StaleWatch when it changed since the card; WatchRefused when its end passed or its
        widget can't run."""
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, watch_id, session_id)
            if row is None or not _watch(row).asking:
                return None
            if (await self._bound(session, row)).digest != digest:
                raise StaleWatch(_STALE)
            if row.expires_at is not None and row.expires_at <= now:
                raise WatchRefused("Its end passed before you answered.")
            widget = await session.get(ChatWidget, row.widget_id)
            if widget is None or widget.approved_at is None:
                raise WatchRefused("Its widget waits for your OK first.")
            row.approved_at, row.fire_at = now, now
            await session.flush()
            return await self._bound(session, row)

    async def decline(
        self, ctx: SessionContext, session_id: str, watch_id: str, *, digest: str, now: datetime
    ) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, watch_id, session_id)
            if row is None or not _watch(row).asking:
                return False
            if (await self._bound(session, row)).digest != digest:
                raise StaleWatch(_STALE)
            row.canceled_at, row.outcome = now, "skipped"
            return True

    async def pause(
        self, ctx: SessionContext, session_id: str, watch_id: str, *, now: datetime
    ) -> Watch | None:
        return await self._set_paused(ctx, session_id, watch_id, now=now, paused=True)

    async def resume(
        self, ctx: SessionContext, session_id: str, watch_id: str, *, now: datetime
    ) -> Watch | None:
        return await self._set_paused(ctx, session_id, watch_id, now=now, paused=False)

    async def _set_paused(
        self, ctx: SessionContext, session_id: str, watch_id: str, *, now: datetime, paused: bool
    ) -> Watch | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, watch_id, session_id)
            if row is None or _watch(row).state(now) not in ("watching", "paused"):
                return None
            if paused:
                row.paused_at = row.paused_at or now
            else:
                # Back on: the next tick runs it, and a failing streak starts over.
                row.paused_at, row.fire_at = None, now
                row.failures_in_row, row.dead_told_at = 0, None
            await session.flush()
            return await self._bound(session, row)

    async def stop(
        self, ctx: SessionContext, session_id: str, watch_id: str, *, now: datetime
    ) -> Watch | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await self._row(session, watch_id, session_id)
            if row is None or not _watch(row).open:
                return None
            row.canceled_at, row.outcome = now, "skipped"
            await session.flush()
            return await self._bound(session, row)

    # --- the lane --------------------------------------------------------------------------

    async def claim_due(
        self, ctx: SessionContext, *, now: datetime, limit: int, skip: frozenset[str] = frozenset()
    ) -> list[Watch]:
        """Claim up to `limit` due watches and move each one's next run on, in one statement: an
        overlapping tick claims none of them again. A failing watch waits the dead-man pace."""
        if limit <= 0:
            return []
        conditions = [
            *_open(now),
            ChatReminder.approved_at.is_not(None),
            ChatReminder.paused_at.is_(None),
            ChatReminder.fire_at <= now,
        ]
        if skip:
            conditions.append(ChatReminder.widget_id.not_in([uuid.UUID(w) for w in skip]))
        due = (
            select(ChatReminder.id)
            .where(*conditions)
            .order_by(ChatReminder.fire_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        pace = case(
            (
                ChatReminder.failures_in_row >= DEAD_AFTER,
                func.greatest(ChatReminder.every_seconds, DEAD_EVERY_SECONDS),
            ),
            else_=ChatReminder.every_seconds,
        )
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.scalars(
                    update(ChatReminder)
                    .where(ChatReminder.id.in_(due))
                    .values(
                        fire_at=literal(now, DateTime(timezone=True))
                        + func.make_interval(0, 0, 0, 0, 0, 0, pace),
                        last_watch_run_at=now,
                    )
                    .returning(ChatReminder)
                )
            ).all()
        return sorted((_watch(r) for r in rows), key=lambda w: w.fire_at)

    async def record(self, ctx: SessionContext, watch_id: str, outcome: RunOutcome) -> None:
        """One run's result on the row: the alert state, the day's counts, the failing streak."""
        values: dict[str, Any] = {
            "alert_state": outcome.alert_state,
            "alert_day": outcome.counts.day,
            "pushes_today": outcome.counts.pushes,
            "wakes_today": outcome.counts.wakes,
            "last_error": outcome.error,
        }
        if outcome.error is None:
            values |= {"failures_in_row": 0, "dead_told_at": None}
        else:
            values["failures_in_row"] = ChatReminder.failures_in_row + 1
            if outcome.dead_told:
                values["dead_told_at"] = func.now()
        if outcome.next_at is not None:
            values["fire_at"] = func.greatest(ChatReminder.fire_at, outcome.next_at)
        if outcome.pushed is not None:
            values["last_push_line"] = outcome.pushed[:MAX_PUSH_LINE]
            values["last_push_at"] = outcome.pushed_at or func.now()
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(ChatReminder)
                .where(ChatReminder.id == uuid.UUID(watch_id), *_kind())
                .values(**values)
            )

    async def end_expired(
        self, ctx: SessionContext, *, now: datetime, late: timedelta
    ) -> list[Ended]:
        """Close every watch past its end. One that ended while it was failing, or more than
        `late` ago (the box was down when it ended), is told; an ask that was never answered
        just lapses."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.scalars(
                    update(ChatReminder)
                    .where(
                        *_kind(),
                        ChatReminder.fired_at.is_(None),
                        ChatReminder.canceled_at.is_(None),
                        ChatReminder.expires_at <= now,
                    )
                    .values(
                        fired_at=now,
                        finished_at=now,
                        outcome=case(
                            (ChatReminder.approved_at.is_(None), "missed"),
                            (ChatReminder.failures_in_row >= DEAD_AFTER, "failed"),
                            else_="done",
                        ),
                    )
                    .returning(ChatReminder)
                )
            ).all()
        out: list[Ended] = []
        for row in rows:
            watch = _watch(row)
            if watch.approved_at is None:
                continue
            told = watch.dead or (now - watch.expires_at > late and watch.paused_at is None)
            out.append(Ended(watch, told))
        return out
