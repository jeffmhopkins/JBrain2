"""A notification for every finished turn in a chat the owner has written in.

docs/archive/OWNER_NOTIFICATIONS_PLAN.md N2. Owner, 2026-12-22: "Only from a session in which
I've actually responded in. And then immediately." Every path that runs a turn already
announces its end on the run bus (`agent.run_bus`) for the open PWA, so this listens there
rather than in each turn path, and a new turn path is covered the day it announces.

Left out on purpose:
- a chat with no owner message in it (a task's own chat, a fresh relay);
- a desk panel chat, which answers aloud on the panel;
- a reminder's turn, whose reminder already rang the phone when it came due.

The phone drops an answer's notification itself while the app is on its screen (any chat:
owner, 2026-12-23, "If I'm in the app, I don't need these notifications"), and a question's only
while its own chat is open there (owner, 2026-12-28), so the box needs no view of what the owner
is looking at (android notify/OnScreen.kt). A chat that reads a firewalled domain is sent `private`:
the phone shows the title on the lock screen, never the answer.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import structlog
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.item_edits import EDIT_PLACED
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.run_bus import RunBus, RunEvent
from jbrain.agent.session import TASK_ORIGIN, WATCH_ORIGIN
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import AgentSession, AgentTurn, Run
from jbrain.notify.bus import Notification, NotifyBus, notify_owner
from jbrain.plaintext import speakable

log = structlog.get_logger()

NOTIFY_KIND: Final = "reply"
# The answer shown is the opening of the reply, cut at a word.
_BODY_CHARS: Final = 280
# An answer recorded longer ago than this is not the turn that just ended (that turn
# recorded nothing), so it is not re-sent.
_FRESH: Final = timedelta(minutes=2)
_UNNAMED = "jerv"
# Chats whose "user" turns the box wrote, never the owner: a task's prompt, the nightly
# tool-use review, a debug run. The panel answers aloud on the panel.
_NOT_OWNER_ORIGINS: Final = frozenset({TASK_ORIGIN, "tool_review", "debug", "panel"})
# How a turn ends when it didn't fail, as `app.runs.stop_reason` records it; anything else
# (error, budget, context_overflow, stranded, …) is a failure. `stopped` is the owner's own
# Stop and `deferred` a normal hand-off, so neither is news.
# A turn that halts to ask the owner or wait for an approval isn't a failure either.
_FINISHED: Final = frozenset(
    {
        None,
        "",
        "end_turn",
        "done",
        "stopped",
        "deferred",
        "tool_use",
        "awaiting_owner",
        "awaiting_approval",
        "resumed",
        "cancelled",
        "canceled",
    }
)
# A turn that ends waiting on the owner (a question, an approval) goes to Needs you.
_WAITING: Final = frozenset({"awaiting_owner", "awaiting_approval"})
# Placeholder answers that only say a card was placed; the card is not news by itself.
_PLACEHOLDERS: Final = frozenset({EDIT_PLACED})


@dataclass(frozen=True)
class TurnEnd:
    """What a finished turn's chat says about whether, and how, to notify."""

    title: str
    origin: str | None
    scopes: tuple[str, ...]
    owner_wrote: bool
    answer: str
    answer_seq: int
    answered_at: datetime | None
    continuation: dict[str, Any] | None
    stop_reason: str | None


async def read_turn_end(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, session_id: str
) -> TurnEnd | None:
    """The chat and its newest answer, in one owner-scoped read; None for an unknown chat."""
    sid = uuid.UUID(session_id)
    wrote = exists().where(AgentTurn.session_id == sid, AgentTurn.role == "user")
    async with scoped_session(maker, ctx) as s:
        chat = (
            await s.execute(
                select(
                    AgentSession.title,
                    AgentSession.origin,
                    AgentSession.domain_scopes,
                    wrote.label("wrote"),
                ).where(AgentSession.id == sid)
            )
        ).one_or_none()
        if chat is None:
            return None
        last = (
            await s.execute(
                select(
                    AgentTurn.content,
                    AgentTurn.seq,
                    AgentTurn.created_at,
                    AgentTurn.continuation,
                    Run.stop_reason,
                )
                .outerjoin(Run, Run.id == AgentTurn.run_id)
                .where(AgentTurn.session_id == sid, AgentTurn.role == "assistant")
                .order_by(AgentTurn.seq.desc())
                .limit(1)
            )
        ).one_or_none()
    return TurnEnd(
        title=chat.title or "",
        origin=chat.origin,
        scopes=tuple(chat.domain_scopes or ()),
        owner_wrote=bool(chat.wrote),
        answer=last.content if last else "",
        answer_seq=int(last.seq) if last else -1,
        answered_at=last.created_at if last else None,
        continuation=last.continuation if last else None,
        stop_reason=last.stop_reason if last else None,
    )


def _opening(answer: str) -> str:
    # A notification draws no Markdown: "**ten**" would show its stars (owner, 2026-12-23).
    # An answer that is all code or a link would strip to nothing: show it as written instead.
    text = speakable(answer) or " ".join(answer.split())
    if len(text) <= _BODY_CHARS:
        return text
    cut = text[:_BODY_CHARS].rsplit(" ", 1)[0]
    return cut + "…"


def reply_notification(
    session_id: str, end: TurnEnd, *, now: datetime, last_seq: int = -1
) -> Notification | None:
    """The notification for this turn's end, or None when it should stay quiet."""
    if not end.owner_wrote or end.origin in _NOT_OWNER_ORIGINS:
        return None
    if end.answer.strip() in _PLACEHOLDERS:
        return None
    if end.continuation and "reminder" in end.continuation:
        return None
    if end.answer_seq <= last_seq or end.answered_at is None:
        return None
    if now - end.answered_at > _FRESH:
        return None
    title = end.title or _UNNAMED
    failed = end.stop_reason not in _FINISHED
    waiting = end.stop_reason in _WAITING
    body = _opening(end.answer)
    if failed and not body:
        body = f"jerv stopped: {end.stop_reason}"
    if waiting and not body:
        body = "jerv is waiting for you"
    if not body:
        return None
    return Notification(
        kind="needs_you" if waiting else NOTIFY_KIND,
        title=title,
        body=body,
        ref=session_id,
        channel="needs_you" if waiting else "replies",
        open=f"chat:{session_id}",
        collapse=f"reply:{session_id}",
        private=not SENSITIVE_SCOPES.isdisjoint(end.scopes),
        local=end.origin == WATCH_ORIGIN,
    )


class ReplyNotifier:
    def __init__(
        self,
        runs: RunBus,
        maker: async_sessionmaker[AsyncSession],
        notify: NotifyBus,
        owner_id: Callable[[], Awaitable[str | None]],
        *,
        enabled: Callable[[SessionContext], Awaitable[bool]] | None = None,
        retry_s: float = 30.0,
    ):
        self._runs = runs
        self._maker = maker
        self._notify = notify
        self._owner_id = owner_id
        self._retry_s = retry_s
        # The owner's switch (Device settings). A turn waiting on him still goes to Needs you
        # with it off: that is a question, not news of an answer.
        self._enabled = enabled
        # The newest answer already notified, per chat, so a second "ended" for the same
        # turn (a reattach, a retry) never pings twice. Bounded by the chats touched since
        # start, which is small for one owner.
        self._sent: dict[str, int] = {}

    async def run(self) -> None:
        pid = await self._find_owner()
        while pid is None:
            await asyncio.sleep(self._retry_s)
            pid = await self._find_owner()
        ctx = SessionContext(principal_id=str(pid), principal_kind="owner")
        q = self._runs.subscribe(str(pid))
        try:
            while True:
                event = await q.get()
                if event.phase == "ended":
                    await self.consider(ctx, event)
        finally:
            self._runs.unsubscribe(q)

    async def _find_owner(self) -> str | None:
        try:
            return await self._owner_id()
        except Exception:
            log.warning("notify.reply_owner_lookup_failed", exc_info=True)
            return None

    async def consider(self, ctx: SessionContext, event: RunEvent) -> None:
        """Notify for one ended turn. Never raises: a failed read loses one ping, not the loop."""
        try:
            end = await read_turn_end(self._maker, ctx, event.session_id)
        except Exception:
            log.warning("notify.reply_read_failed", session=event.session_id, exc_info=True)
            return
        if end is None:
            return
        note = reply_notification(
            event.session_id,
            end,
            now=datetime.now(UTC),
            last_seq=self._sent.get(event.session_id, -1),
        )
        if note is None:
            return
        if note.channel == "replies" and not await self._replies_on(ctx):
            return
        self._sent[event.session_id] = end.answer_seq
        notify_owner(self._notify, note)

    async def _replies_on(self, ctx: SessionContext) -> bool:
        if self._enabled is None:
            return True
        try:
            return await self._enabled(ctx)
        except Exception:
            # A setting that can't be read leaves them on: a missed answer is the worse loss.
            log.warning("notify.reply_setting_read_failed", exc_info=True)
            return True
