"""The owner's recent chats, rebuilt as each was last sent, for the warm keeper to read again after
an engine restart (`warm_keeper.WarmKeeper._reread_chats`).

An update restarts the engine, which drops every chat it held: the owner's next message in a 535k
token chat then waited 4 min 17 s while Gufo read it from the persona's prefix on (2026-12-21).
The prompt built here is the chat's last request: its history as its next turn replays it, up to
but not including the last reply. Gufo checkpoints a prompt at its end, before the reply, and the
next turn's prompt carries on from there; a stand-in message after the history would put
that checkpoint past text the next turn never sends.
"""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.continuation import InChatSteps, names_on_request_tool
from jbrain.agent.priming import JERV, prime_inputs
from jbrain.agent.toolregistry import SEARCH_CHATS, ToolRegistry
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import AssistantMessage, LlmMessage, LlmTool, local_catalog
from jbrain.models.agent import AgentSession, Run

log = structlog.get_logger()

# A chat left longer than this is not read again, except the one replied in last.
RECENT = timedelta(days=3)
MAX_CHATS = 8

# A run of a turn the owner wrote. /chat's stamp alone keeps the message, so a scheduled task's own
# run is none, and a chat he then goes on with counts from his first reply. A turn he did not write
# stamps `on_request` null; a run from before the stamp had that key counts.
_OWNER_TURN = (
    func.jsonb_typeof(Run.call_stamp) == "object",
    Run.call_stamp.has_key("user_message"),
    or_(
        func.jsonb_typeof(Run.call_stamp["on_request"]) == "array",
        ~Run.call_stamp.has_key("on_request"),
    ),
)


@dataclass(frozen=True)
class RecentChat:
    id: str
    title: str
    # The size of its last call (0 when none was recorded).
    tokens: int


@dataclass(frozen=True)
class ChatPrompt:
    system: str
    tools: list[LlmTool]
    messages: list[LlmMessage]
    effort: str | None


@dataclass
class ChatRereads:
    maker: async_sessionmaker[AsyncSession]
    registry: ToolRegistry
    # Builds a chat's own replayed prompt outside /chat, as a plan step inside it does.
    steps: InChatSteps
    owner_id: Callable[[], Awaitable[Any]]

    async def _owner(self) -> SessionContext | None:
        owner = await self.owner_id()
        if not owner:
            return None
        return SessionContext(principal_id=str(owner), principal_kind="owner", owner_scoped=True)

    async def recent(self) -> list[RecentChat]:
        """The jerv chats the owner replied in lately, the latest reply first."""
        ctx = await self._owner()
        if ctx is None:
            return []
        replied = func.max(Run.started_at).label("replied")
        async with scoped_session(self.maker, ctx) as s:
            rows = (
                await s.execute(
                    select(
                        AgentSession.id, AgentSession.title, AgentSession.context_tokens, replied
                    )
                    .join(Run, Run.session_id == AgentSession.id)
                    .where(
                        AgentSession.agent == JERV,
                        # A sub-agent's chat is its parent's work, and a debug chat the token
                        # holder's.
                        AgentSession.parent_session_id.is_(None),
                        AgentSession.status != "archived",
                        AgentSession.origin.is_distinct_from("debug"),
                        *_OWNER_TURN,
                    )
                    .group_by(AgentSession.id)
                    .order_by(replied.desc())
                    .limit(MAX_CHATS)
                )
            ).all()
        cutoff = datetime.now(UTC) - RECENT
        return [
            RecentChat(id=str(row.id), title=row.title, tokens=row.context_tokens or 0)
            for i, row in enumerate(rows)
            if i == 0 or row.replied >= cutoff
        ]

    async def prompt(self, chat_id: str, served: str) -> ChatPrompt | None:
        """The chat's last request to `served`. None when it ran on another model, is due for
        compaction, or was offered tools this can't tell."""
        ctx = await self._owner()
        if ctx is None:
            return None
        stamp = await self._stamp(ctx, chat_id)
        if stamp is None or (stamp.get("provider"), stamp.get("model")) != (
            local_catalog.LOCAL_PROVIDER,
            served,
        ):
            return None
        built = await self.steps.history(ctx, chat_id)
        if built is None:
            return None
        history, words = built
        offered = stamp.get("on_request")
        if offered is None:
            # A turn from before the stamp named them.
            if names_on_request_tool(words):
                return None
            offered = []
        if SEARCH_CHATS not in offered and await self.steps.may_search_chats(ctx, chat_id):
            return None
        messages = before_last_reply(history)
        if not messages:
            return None
        system, tools, _hidden = await prime_inputs(self.registry, served, on_request=offered)
        effort = stamp.get("reasoning_effort")
        return ChatPrompt(system=system, tools=tools, messages=messages, effort=effort)

    async def _stamp(self, ctx: SessionContext, chat_id: str) -> dict[str, Any] | None:
        """What the chat's last owner turn ran on, and was offered."""
        async with scoped_session(self.maker, ctx) as s:
            stamp = (
                await s.execute(
                    select(Run.call_stamp)
                    .where(Run.session_id == uuid.UUID(chat_id), *_OWNER_TURN)
                    .order_by(Run.started_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        return stamp if isinstance(stamp, dict) else None


def before_last_reply(history: Sequence[LlmMessage]) -> list[LlmMessage]:
    """The history up to its last reply, which is what the call that wrote the reply was sent."""
    end = len(history)
    while end and isinstance(history[end - 1], AssistantMessage):
        end -= 1
    return list(history[:end])
