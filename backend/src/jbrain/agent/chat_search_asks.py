"""The asks jerv raises to look in past chats, and the owner's answers
(docs/archive/CHAT_SEARCH_PLAN.md, "Asks and grants").

One row of `app.chat_search_asks` holds an ask, its answer and the one reply it started. Written
only as the owner; the search itself runs pinned to a row (`chat_search`).

A chat with a live public link may not search, and one that is searching may not be given a link.
A search's steps are stored only when its turn ends, so neither side can see the other by reading
rows alone: `allowed_now` and `chat_shares.mint_share` both lock the chat's session row first.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger()

# "task": no tap; a scheduled task's run wrote it for itself, under the task's own allowance.
Answer = Literal["once", "chat", "no", "task"]
# How long an Allow waits for its reply to start; past it the owner is asked again.
CLAIM_WITHIN = "10 minutes"
# How long a task run's own grant lasts from its start; the sessions policy (migration 0351)
# holds the same figure, so it runs out in the database too.
TASK_WINDOW = "30 minutes"

State = Literal[
    "waiting", "replaced", "ready", "lapsed", "running", "done", "unfinished", "stopped"
]


@dataclass(frozen=True)
class Ask:
    id: str
    session_id: str
    words: str
    answer: Answer | None
    ended: bool
    # An Allow nobody used within `CLAIM_WITHIN`.
    lapsed: bool
    claimed_run_id: str | None
    # The claimed reply said something.
    replied: bool

    def state(self, *, running: bool) -> State:
        """What the card shows. `running`: the claimed reply is live now."""
        if self.answer is None:
            return "replaced" if self.ended else "waiting"
        if self.claimed_run_id is not None:
            if running:
                return "running"
            if self.answer in ("chat", "task") and self.ended:
                return "stopped"
            return "done" if self.replied else "unfinished"
        if self.ended:
            return "stopped"
        return "lapsed" if self.lapsed else "ready"


class Refused(ValueError):
    """The ask can't take that step; the message says why, for the owner."""


_COLUMNS = (
    "a.id::text AS id, a.session_id::text AS session_id, a.words, a.answer,"
    " a.ended_at IS NOT NULL AS ended,"
    " a.answer = 'once' AND a.claimed_run_id IS NULL"
    f"   AND a.answered_at < now() - interval '{CLAIM_WITHIN}' AS lapsed,"
    " a.claimed_run_id::text AS claimed_run_id,"
    " EXISTS (SELECT 1 FROM app.agent_turns t WHERE t.session_id = a.session_id"
    "   AND t.run_id = a.claimed_run_id AND t.role = 'assistant' AND t.content <> '') AS replied"
)


def _ask(row: Any) -> Ask:
    return Ask(
        id=row.id,
        session_id=row.session_id,
        words=row.words,
        answer=row.answer,
        ended=row.ended,
        lapsed=bool(row.lapsed),
        claimed_run_id=row.claimed_run_id,
        replied=row.replied,
    )


async def lock_chat(s: AsyncSession, session_id: str) -> bool:
    """Hold the chat's row to the end of this transaction. False when there is no such chat."""
    row = await s.execute(
        text("SELECT 1 FROM app.agent_sessions WHERE id = CAST(:sid AS uuid) FOR UPDATE"),
        {"sid": session_id},
    )
    return row.first() is not None


async def _linked(s: AsyncSession, session_id: str) -> bool:
    return bool(
        (
            await s.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM app.chat_share_links"
                    " WHERE session_id = CAST(:sid AS uuid) AND revoked_at IS NULL)"
                ),
                {"sid": session_id},
            )
        ).scalar_one()
    )


class ChatSearchAsks:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def record(self, ctx: SessionContext, session_id: str, words: str) -> str | None:
        """A new ask, replacing one still unanswered in this chat. None when the chat has a
        public link."""
        async with scoped_session(self._maker, ctx) as s:
            if not await lock_chat(s, session_id) or await _linked(s, session_id):
                return None
            await s.execute(
                text(
                    "UPDATE app.chat_search_asks SET ended_at = now()"
                    " WHERE session_id = CAST(:sid AS uuid) AND answer IS NULL"
                    "   AND ended_at IS NULL"
                ),
                {"sid": session_id},
            )
            ask_id = (
                await s.execute(
                    text(
                        "INSERT INTO app.chat_search_asks (session_id, words)"
                        " VALUES (CAST(:sid AS uuid), :words) RETURNING id::text"
                    ),
                    {"sid": session_id, "words": words},
                )
            ).scalar_one()
        log.info("chat_search.asked", session_id=session_id, ask_id=ask_id)
        return str(ask_id)

    async def get(self, ctx: SessionContext, ask_id: str) -> Ask | None:
        async with scoped_session(self._maker, ctx) as s:
            return await self._read(s, ask_id)

    async def _read(self, s: AsyncSession, ask_id: str, *, lock: bool = False) -> Ask | None:
        try:
            uuid.UUID(ask_id)
        except ValueError:
            return None
        row = (
            await s.execute(
                text(
                    f"SELECT {_COLUMNS} FROM app.chat_search_asks a"
                    f" WHERE a.id = CAST(:id AS uuid){' FOR UPDATE OF a' if lock else ''}"
                ),
                {"id": ask_id},
            )
        ).first()
        return _ask(row) if row is not None else None

    async def answer(self, ctx: SessionContext, ask_id: str, answer: Answer) -> Ask | None:
        """Write the owner's answer. The same answer twice succeeds, so a lost response can be
        retried. None for an unknown ask; `Refused` when it can no longer be answered."""
        async with scoped_session(self._maker, ctx) as s:
            ask = await self._read(s, ask_id)
            if ask is None:
                return None
            # The chat before the ask, the order `record` and the link mint take them in.
            await lock_chat(s, ask.session_id)
            ask = await self._read(s, ask_id, lock=True)
            if ask is None:
                return None
            if ask.ended:
                raise Refused("this question was replaced or has ended")
            if ask.answer is not None:
                if ask.answer != answer:
                    raise Refused("this question was already answered")
                return ask
            if answer != "no" and await _linked(s, ask.session_id):
                raise Refused("this chat has a public link; turn it off first")
            await s.execute(
                text(
                    "UPDATE app.chat_search_asks SET answer = :answer, answered_at = now()"
                    " WHERE id = CAST(:id AS uuid)"
                ),
                {"id": ask_id, "answer": answer},
            )
            answered = await self._read(s, ask_id)
        log.info("chat_search.answered", ask_id=ask_id, answer=answer)
        return answered

    async def claim(
        self, ctx: SessionContext, ask_id: str, session_id: str, run_id: str
    ) -> Answer | None:
        """Take the one reply this answer starts, for the run `run_id`. None when it is not this
        chat's, not answered, ended, lapsed or already taken, by another turn in the same instant
        included."""
        try:
            uuid.UUID(ask_id)
        except ValueError:
            return None
        async with scoped_session(self._maker, ctx) as s:
            # Waits out a link being made, so the reply's first search sees it.
            if not await lock_chat(s, session_id):
                return None
            row = await s.execute(
                text(
                    "UPDATE app.chat_search_asks SET claimed_run_id = CAST(:run AS uuid)"
                    " WHERE id = CAST(:id AS uuid) AND session_id = CAST(:sid AS uuid)"
                    "   AND answer IS NOT NULL AND ended_at IS NULL AND claimed_run_id IS NULL"
                    f"  AND (answer <> 'once' OR answered_at > now() - interval '{CLAIM_WITHIN}')"
                    " RETURNING answer"
                ),
                {"id": ask_id, "sid": session_id, "run": run_id},
            )
            return row.scalar_one_or_none()

    async def end_once(self, ctx: SessionContext, ask_id: str) -> None:
        """A single Allow ends with its reply."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_search_asks SET ended_at = now()"
                    " WHERE id = CAST(:id AS uuid) AND answer = 'once' AND ended_at IS NULL"
                ),
                {"id": ask_id},
            )

    async def grant(self, ctx: SessionContext, session_id: str) -> str | None:
        """The ask behind this chat's live Allow for rest of conversation, if it has one."""
        async with scoped_session(self._maker, ctx) as s:
            return (
                await s.execute(
                    text(
                        "SELECT id::text FROM app.chat_search_asks"
                        " WHERE session_id = CAST(:sid AS uuid) AND answer = 'chat'"
                        "   AND ended_at IS NULL ORDER BY answered_at DESC LIMIT 1"
                    ),
                    {"sid": session_id},
                )
            ).scalar_one_or_none()

    async def declined(self, ctx: SessionContext, session_id: str) -> bool:
        """Whether the owner's last answer in this chat was Don't allow."""
        async with scoped_session(self._maker, ctx) as s:
            last = await s.execute(
                text(
                    "SELECT answer FROM app.chat_search_asks"
                    " WHERE session_id = CAST(:sid AS uuid) AND answer IS NOT NULL"
                    " ORDER BY answered_at DESC LIMIT 1"
                ),
                {"sid": session_id},
            )
            return last.scalar_one_or_none() == "no"

    async def grant_task(
        self, ctx: SessionContext, session_id: str, run_id: str, words: str
    ) -> str | None:
        """A scheduled task's run lets itself search past chats, as its task allows: an ask
        already answered and claimed by `run_id`, so no other turn can use it, live for
        `TASK_WINDOW`. None when the chat has a public link; the ask trigger refuses a chat
        that may not search at all (marked Never, not jerv's, not
        started by the owner or a task)."""
        async with scoped_session(self._maker, ctx) as s:
            if not await lock_chat(s, session_id) or await _linked(s, session_id):
                return None
            ask_id = (
                await s.execute(
                    text(
                        "INSERT INTO app.chat_search_asks"
                        " (session_id, words, answer, answered_at, claimed_run_id)"
                        " VALUES (CAST(:sid AS uuid), :words, 'task', now(), CAST(:run AS uuid))"
                        " RETURNING id::text"
                    ),
                    {"sid": session_id, "words": words, "run": run_id},
                )
            ).scalar_one()
        log.info("chat_search.task_granted", session_id=session_id, ask_id=ask_id)
        return str(ask_id)

    async def allow(self, ctx: SessionContext, session_id: str) -> str | None:
        """Always allow, picked in the chat's Settings (owner, 2026-12-22): the same Allow for rest
        of conversation the card gives, without waiting for jerv to ask. It lifts a Never and
        answers an ask still waiting, so the card and Settings agree. Stop ends it as it ends the
        card's. None for an unknown chat; `Refused` under a public link. The caller checks the
        chat is one that could ever ask; the ask trigger holds that too."""
        async with scoped_session(self._maker, ctx) as s:
            if not await lock_chat(s, session_id):
                return None
            if await _linked(s, session_id):
                raise Refused("this chat has a public link; turn it off first")
            await s.execute(
                text(
                    "UPDATE app.agent_sessions SET past_chats_never = false"
                    " WHERE id = CAST(:sid AS uuid)"
                ),
                {"sid": session_id},
            )
            live = (
                await s.execute(
                    text(
                        "SELECT id::text FROM app.chat_search_asks"
                        " WHERE session_id = CAST(:sid AS uuid) AND answer = 'chat'"
                        "   AND ended_at IS NULL LIMIT 1"
                    ),
                    {"sid": session_id},
                )
            ).scalar_one_or_none()
            if live is not None:
                return str(live)
            waiting = (
                await s.execute(
                    text(
                        "UPDATE app.chat_search_asks SET answer = 'chat', answered_at = now()"
                        " WHERE session_id = CAST(:sid AS uuid) AND answer IS NULL"
                        "   AND ended_at IS NULL RETURNING id::text"
                    ),
                    {"sid": session_id},
                )
            ).scalar_one_or_none()
            ask_id = (
                waiting
                or (
                    await s.execute(
                        text(
                            "INSERT INTO app.chat_search_asks"
                            " (session_id, words, answer, answered_at)"
                            " VALUES (CAST(:sid AS uuid), 'your past chats', 'chat', now())"
                            " RETURNING id::text"
                        ),
                        {"sid": session_id},
                    )
                ).scalar_one()
            )
        log.info("chat_search.always_allowed", session_id=session_id, ask_id=ask_id)
        return str(ask_id)

    async def stop(self, ctx: SessionContext, session_id: str) -> None:
        """End every Allow for rest of conversation in this chat."""
        async with scoped_session(self._maker, ctx) as s:
            await end_grants(s, session_id)

    async def closed_by(self, ctx: SessionContext, session_id: str) -> str:
        """What stands in the way of asking in this chat: an ask already `waiting`, his `never`
        for it, his last answer being `no`, or nothing of his ("")."""
        async with scoped_session(self._maker, ctx) as s:
            row = await s.execute(
                text(
                    "SELECT CASE"
                    " WHEN EXISTS (SELECT 1 FROM app.chat_search_asks"
                    "   WHERE session_id = c.id AND answer IS NULL AND ended_at IS NULL)"
                    "   THEN 'waiting'"
                    " WHEN c.past_chats_never THEN 'never'"
                    " WHEN (SELECT answer FROM app.chat_search_asks"
                    "   WHERE session_id = c.id AND answer IS NOT NULL"
                    "   ORDER BY answered_at DESC LIMIT 1) = 'no' THEN 'no'"
                    " ELSE '' END"
                    " FROM app.agent_sessions c WHERE c.id = CAST(:sid AS uuid)"
                ),
                {"sid": session_id},
            )
            return row.scalar_one_or_none() or ""

    async def allowed_now(
        self, ctx: SessionContext, session_id: str, ask_id: str
    ) -> Literal["yes", "linked", "ended"]:
        """Whether a search may run in this chat at this moment. Read before every search: the
        owner can press Stop, or make a link, while jerv works."""
        async with scoped_session(self._maker, ctx) as s:
            if not await lock_chat(s, session_id):
                return "ended"
            if await _linked(s, session_id):
                return "linked"
            live = (
                await s.execute(
                    text(
                        "SELECT 1 FROM app.chat_search_asks WHERE id = CAST(:id AS uuid)"
                        " AND session_id = CAST(:sid AS uuid) AND ended_at IS NULL"
                        " AND (answer <> 'task'"
                        f"   OR answered_at > now() - interval '{TASK_WINDOW}')"
                    ),
                    {"id": ask_id, "sid": session_id},
                )
            ).first()
            return "yes" if live is not None else "ended"


async def end_grants(s: AsyncSession, session_id: str) -> None:
    await s.execute(
        text(
            "UPDATE app.chat_search_asks SET ended_at = now()"
            " WHERE session_id = CAST(:sid AS uuid) AND answer IN ('chat', 'task')"
            "   AND ended_at IS NULL"
        ),
        {"sid": session_id},
    )
