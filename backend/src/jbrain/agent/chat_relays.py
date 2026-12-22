"""The messages one of the owner's chats sends another, and his standing OKs
(docs/plans/CROSS_CHAT_MESSAGES_PLAN.md, X1).

One row of `app.chat_relays` holds a message, the owner's answer and where its delivery stands:
`waiting` on its card, then `sent`, `read` while the other chat's turn runs, and `done` or
`failed`. A card can also end `replaced`, `declined` or `taken_back`. Written only as the owner.

Which two chats may talk is the database's rule (`app.chat_relay_pair_ok`, migration 0340), run by
a trigger on every insert and every move to `sent` or `read`. Its refusal comes back here as
`Refused`, so no caller can skip it by checking less.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

import structlog
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_search_asks import lock_chat
from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger()

Answer = Literal["once", "chat", "no"]
State = Literal["waiting", "replaced", "declined", "sent", "taken_back", "read", "done", "failed"]
MAX_WORDS = 4000
NOT_A_PAIR = (
    "these chats can't message each other: both must be your own general chats open to past-chat"
    " search, and neither with a public link"
)


class Refused(ValueError):
    """The step can't be taken; the message says why, for the owner."""


@dataclass(frozen=True)
class Relay:
    id: str
    from_session_id: str
    to_session_id: str
    to_title: str
    from_title: str
    words: str
    answer: Answer | None
    sent_by: Literal["card", "grant"] | None
    state: State
    read_run_id: str | None


_COLUMNS = (
    "r.id::text AS id, r.from_session_id::text AS from_session_id,"
    " r.to_session_id::text AS to_session_id, r.words, r.answer, r.sent_by, r.state,"
    " r.read_run_id::text AS read_run_id,"
    " coalesce(t.title, '') AS to_title, coalesce(f.title, '') AS from_title"
)
_FROM = (
    " FROM app.chat_relays r"
    " JOIN app.agent_sessions t ON t.id = r.to_session_id"
    " JOIN app.agent_sessions f ON f.id = r.from_session_id"
)


def _relay(row: Any) -> Relay:
    return Relay(
        id=row.id,
        from_session_id=row.from_session_id,
        to_session_id=row.to_session_id,
        to_title=row.to_title,
        from_title=row.from_title,
        words=row.words,
        answer=row.answer,
        sent_by=row.sent_by,
        state=row.state,
        read_run_id=row.read_run_id,
    )


def _uuid(value: str) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def _refused(exc: DBAPIError) -> Refused | None:
    """The trigger's refusal, as the owner reads it. Any other database error is not ours."""
    orig = exc.orig
    if (getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)) != "42501":
        return None
    said = str(exc.orig)
    if "was asked something" in said:
        return Refused("a chat that is answering another chat can't send a message itself")
    if "standing OK" in said:
        return Refused("there is no standing OK for that chat; it needs a card")
    if "its card" in said:
        return Refused("a message is sent from its card")
    return Refused(NOT_A_PAIR)


class ChatRelays:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def pair_ok(self, ctx: SessionContext, from_id: str, to_id: str) -> bool:
        """The database's rule for these two chats, read now."""
        if _uuid(from_id) is None or _uuid(to_id) is None:
            return False
        async with scoped_session(self._maker, ctx) as s:
            return bool(
                (
                    await s.execute(
                        text("SELECT app.chat_relay_pair_ok(CAST(:f AS uuid), CAST(:t AS uuid))"),
                        {"f": from_id, "t": to_id},
                    )
                ).scalar_one()
            )

    async def granted(self, ctx: SessionContext, from_id: str, to_id: str) -> bool:
        """Whether Allow for rest of chat is on for this pair. A grant whose pair no longer
        passes the rule is ended here, so it never comes back if the rule passes again."""
        if _uuid(from_id) is None or _uuid(to_id) is None:
            return False
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT id::text, app.chat_relay_pair_ok(from_session_id, to_session_id)"
                        "   AS ok FROM app.chat_relay_grants"
                        " WHERE from_session_id = CAST(:f AS uuid)"
                        "   AND to_session_id = CAST(:t AS uuid) AND ended_at IS NULL"
                    ),
                    {"f": from_id, "t": to_id},
                )
            ).first()
            if row is None:
                return False
            if not row.ok:
                await _end_grant_rows(s, "id = CAST(:id AS uuid)", {"id": row.id})
                return False
        return True

    async def draft(self, ctx: SessionContext, from_id: str, to_id: str, words: str) -> Relay:
        """A message waiting on its card, replacing one still unanswered from this chat."""
        return await self._insert(ctx, from_id, to_id, words, sent=False)

    async def send_granted(
        self, ctx: SessionContext, from_id: str, to_id: str, words: str
    ) -> Relay:
        """A message sent under the pair's Allow for rest of chat, with no card. The insert's
        trigger checks the grant again under a lock, so a Stop landing in between still holds."""
        if not await self.granted(ctx, from_id, to_id):
            raise Refused("there is no standing OK for that chat; it needs a card")
        return await self._insert(ctx, from_id, to_id, words, sent=True)

    async def _insert(
        self, ctx: SessionContext, from_id: str, to_id: str, words: str, *, sent: bool
    ) -> Relay:
        words = words.strip()
        if not words or len(words) > MAX_WORDS:
            raise Refused(f"a message is 1 to {MAX_WORDS} characters")
        if _uuid(from_id) is None or _uuid(to_id) is None:
            raise Refused(NOT_A_PAIR)
        try:
            async with scoped_session(self._maker, ctx) as s:
                # Both chats, in a fixed order, as the link mint takes its one.
                for sid in sorted((from_id, to_id)):
                    if not await lock_chat(s, sid):
                        raise Refused(NOT_A_PAIR)
                await s.execute(
                    text(
                        "UPDATE app.chat_relays SET state = 'replaced'"
                        " WHERE from_session_id = CAST(:f AS uuid) AND state = 'waiting'"
                    ),
                    {"f": from_id},
                )
                relay_id = (
                    await s.execute(
                        text(
                            "INSERT INTO app.chat_relays"
                            " (from_session_id, to_session_id, words, answer, answered_at,"
                            "  sent_by, state)"
                            " VALUES (CAST(:f AS uuid), CAST(:t AS uuid), :w,"
                            "  CASE WHEN :sent THEN 'chat' END, CASE WHEN :sent THEN now() END,"
                            "  CASE WHEN :sent THEN 'grant' END,"
                            "  CASE WHEN :sent THEN 'sent' ELSE 'waiting' END)"
                            " RETURNING id::text"
                        ),
                        {"f": from_id, "t": to_id, "w": words, "sent": sent},
                    )
                ).scalar_one()
                relay = await self._read(s, relay_id)
        except DBAPIError as exc:
            refused = _refused(exc)
            if refused is None:
                raise
            raise refused from None
        assert relay is not None
        log.info("chat_relay.recorded", relay_id=relay.id, state=relay.state)
        return relay

    async def get(self, ctx: SessionContext, relay_id: str) -> Relay | None:
        async with scoped_session(self._maker, ctx) as s:
            return await self._read(s, relay_id)

    async def _read(self, s: AsyncSession, relay_id: str, *, lock: bool = False) -> Relay | None:
        if _uuid(relay_id) is None:
            return None
        row = (
            await s.execute(
                text(
                    f"SELECT {_COLUMNS}{_FROM} WHERE r.id = CAST(:id AS uuid)"
                    f"{' FOR UPDATE OF r' if lock else ''}"
                ),
                {"id": relay_id},
            )
        ).first()
        return _relay(row) if row is not None else None

    async def answer(
        self, ctx: SessionContext, relay_id: str, answer: Answer, words: str | None = None
    ) -> Relay | None:
        """The owner's tap on the card, with his edit of the words if he made one. Allow sends
        it; Allow for rest of chat also turns the pair's grant on. The same answer twice
        succeeds, so a lost response can be retried. None for an unknown message."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                relay = await self._read(s, relay_id)
                if relay is None:
                    return None
                for sid in sorted((relay.from_session_id, relay.to_session_id)):
                    await lock_chat(s, sid)
                relay = await self._read(s, relay_id, lock=True)
                if relay is None:
                    return None
                if relay.answer is not None:
                    if relay.answer != answer:
                        raise Refused("this message was already answered")
                    return relay
                if relay.state != "waiting":
                    raise Refused("this message was replaced by a newer one")
                edited = relay.words if words is None else words.strip()
                if not edited or len(edited) > MAX_WORDS:
                    raise Refused(f"a message is 1 to {MAX_WORDS} characters")
                await s.execute(
                    text(
                        "UPDATE app.chat_relays SET answer = :a, answered_at = now(), words = :w,"
                        "  state = CASE WHEN :a = 'no' THEN 'declined' ELSE 'sent' END,"
                        "  sent_by = CASE WHEN :a = 'no' THEN NULL ELSE 'card' END"
                        " WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": relay_id, "a": answer, "w": edited},
                )
                if answer == "chat":
                    await s.execute(
                        text(
                            "INSERT INTO app.chat_relay_grants (from_session_id, to_session_id)"
                            " VALUES (CAST(:f AS uuid), CAST(:t AS uuid))"
                            " ON CONFLICT DO NOTHING"
                        ),
                        {"f": relay.from_session_id, "t": relay.to_session_id},
                    )
                answered = await self._read(s, relay_id)
        except DBAPIError as exc:
            refused = _refused(exc)
            if refused is None:
                raise
            raise refused from None
        log.info("chat_relay.answered", relay_id=relay_id, answer=answer)
        return answered

    async def take_back(self, ctx: SessionContext, relay_id: str) -> Relay | None:
        """Take a sent message back before the other chat has read it. None when unknown."""
        async with scoped_session(self._maker, ctx) as s:
            relay = await self._read(s, relay_id, lock=True)
            if relay is None:
                return None
            if relay.state == "taken_back":
                return relay
            if relay.state == "waiting":
                raise Refused("it hasn't been sent; cancel it on its card")
            if relay.state != "sent":
                raise Refused("the other chat has already read it")
            await s.execute(
                text(
                    "UPDATE app.chat_relays SET state = 'taken_back' WHERE id = CAST(:id AS uuid)"
                ),
                {"id": relay_id},
            )
            return await self._read(s, relay_id)

    async def stop(self, ctx: SessionContext, from_id: str, to_id: str) -> None:
        """Stop: end the pair's Allow for rest of chat. Nothing to end is a success."""
        if _uuid(from_id) is None or _uuid(to_id) is None:
            return
        async with scoped_session(self._maker, ctx) as s:
            await _end_grant_rows(
                s,
                "from_session_id = CAST(:f AS uuid) AND to_session_id = CAST(:t AS uuid)",
                {"f": from_id, "t": to_id},
            )

    # --- delivery ---------------------------------------------------------------------------

    async def due(self, ctx: SessionContext, *, limit: int = 20) -> list[Relay]:
        """Sent messages not yet read, oldest first."""
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_COLUMNS}{_FROM} WHERE r.state = 'sent' ORDER BY r.asked_at LIMIT :n"
                ),
                {"n": limit},
            )
            return [_relay(r) for r in rows]

    async def claim(self, ctx: SessionContext, relay_id: str, run_id: str) -> bool:
        """Take a sent message for the turn `run_id` in its chat. False when another turn took
        it, it was taken back, or the two chats no longer pass the rule (it is then `failed`)."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                row = (
                    await s.execute(
                        text(
                            "UPDATE app.chat_relays SET state = 'read',"
                            "  read_run_id = CAST(:run AS uuid)"
                            " WHERE id = CAST(:id AS uuid) AND state = 'sent' RETURNING id"
                        ),
                        {"id": relay_id, "run": run_id},
                    )
                ).first()
                return row is not None
        except DBAPIError as exc:
            if _refused(exc) is None:
                raise
        await self.settle(ctx, relay_id, ok=False, from_state="sent")
        log.info("chat_relay.refused_at_delivery", relay_id=relay_id)
        return False

    async def release(self, ctx: SessionContext, relay_id: str) -> None:
        """Hand a claimed message back when its turn never started. When the two chats no
        longer pass the rule it can't go back to waiting, so it fails instead."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                await s.execute(
                    text(
                        "UPDATE app.chat_relays SET state = 'sent', read_run_id = NULL"
                        " WHERE id = CAST(:id AS uuid) AND state = 'read'"
                    ),
                    {"id": relay_id},
                )
            return
        except DBAPIError as exc:
            if _refused(exc) is None:
                raise
        await self.settle(ctx, relay_id, ok=False)

    async def reap(self, ctx: SessionContext, *, keep: Iterable[str] = ()) -> int:
        """Fail every message being read by a run that is no longer running: one cut off by a
        restart or a crash, which would otherwise read as Working, and bar a link, forever."""
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    "UPDATE app.chat_relays r SET state = 'failed'"
                    " WHERE r.state = 'read' AND NOT EXISTS ("
                    "   SELECT 1 FROM app.runs a"
                    "   WHERE a.id = r.read_run_id AND a.status = 'running')"
                    "  AND NOT (r.id::text = ANY(:keep))"
                    " RETURNING r.id"
                ),
                {"keep": list(keep)},
            )
            return len(rows.all())

    async def settle(
        self, ctx: SessionContext, relay_id: str, *, ok: bool, from_state: str = "read"
    ) -> None:
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relays SET state = :to"
                    " WHERE id = CAST(:id AS uuid) AND state = :from"
                ),
                {"id": relay_id, "to": "done" if ok else "failed", "from": from_state},
            )


async def end_relay_grants(s: AsyncSession, session_id: str) -> None:
    """End every Allow for rest of chat from or to this chat: it is getting a public link."""
    await _end_grant_rows(
        s,
        "(from_session_id = CAST(:sid AS uuid) OR to_session_id = CAST(:sid AS uuid))",
        {"sid": session_id},
    )


async def relaying(s: AsyncSession, session_id: str) -> bool:
    """Whether a message from or to this chat is on its way or being read, whose words a link
    minted now would publish before the rule could stop it."""
    return bool(
        (
            await s.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM app.chat_relays WHERE state IN ('sent', 'read')"
                    " AND CAST(:sid AS uuid) IN (from_session_id, to_session_id))"
                ),
                {"sid": session_id},
            )
        ).scalar_one()
    )


async def received(s: AsyncSession, session_id: str) -> bool:
    """Whether this chat holds a message from another chat, which a link would publish. Read off
    its own turns, not the relay rows: the row goes when the sending chat is deleted, and a turn
    that failed part-way still stored the message."""
    return bool(
        (
            await s.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM app.agent_turns"
                    " WHERE session_id = CAST(:sid AS uuid) AND continuation ? 'relay')"
                ),
                {"sid": session_id},
            )
        ).scalar_one()
    )


async def _end_grant_rows(s: AsyncSession, where: str, params: dict[str, str]) -> None:
    await s.execute(
        text(
            f"UPDATE app.chat_relay_grants SET ended_at = now() WHERE ended_at IS NULL AND {where}"
        ),
        params,
    )
