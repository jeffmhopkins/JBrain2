"""The messages one of the owner's chats sends another, and his standing OKs
(docs/archive/CROSS_CHAT_MESSAGES_PLAN.md, X1).

One row of `app.chat_relays` holds a message, the owner's answer and where its delivery stands:
`waiting` on its card, then `sent`, `read` while the other chat's turn runs, and `done` or
`failed`. A card can also end `replaced`, `declined` or `taken_back`. Written only as the owner.

Which two chats may talk is the database's rule (`app.chat_relay_pair_ok`, migration 0347), run by
a trigger on every insert and every move to `sent` or `read`. Its refusal comes back here as
`Refused`, so no caller can skip it by checking less.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import structlog
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_search_asks import lock_chat
from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger()

ReplyState = Literal["due", "read", "done", "failed"]
Answer = Literal["once", "chat", "no"]
State = Literal["waiting", "replaced", "declined", "sent", "taken_back", "read", "done", "failed"]
MAX_WORDS = 4000
NOT_A_PAIR = (
    "these chats can't message each other: both must be your own general chats open to past-chat"
    " search, and neither with a public link"
)


class Refused(ValueError):
    """The step can't be taken; the message says why, for the owner."""


ItemKind = Literal["image", "audio", "video", "document", "report", "file"]
# A message links at most this many things: the card shows each, and the owner approves them all.
MAX_ITEMS = 6


@dataclass(frozen=True)
class Closed:
    """A message `finish` closed: `done` with a reply due back, or `failed`."""

    id: str
    state: str
    to_session_id: str
    read_run_id: str | None


@dataclass(frozen=True)
class ItemIn:
    """One thing to link, as the sending chat's shelf keys it."""

    key: str
    title: str
    kind: ItemKind
    why: str = ""
    # Can edit only for a document, which keeps every version (X5b); anything else is read.
    mode: Literal["read", "edit"] = "read"


@dataclass(frozen=True)
class Item:
    id: str
    relay_id: str
    key: str
    title: str
    kind: ItemKind
    direction: Literal["out", "back"]
    mode: Literal["read", "edit"]
    why: str
    unlinked: bool


@dataclass(frozen=True)
class Linked:
    """A thing another chat lent this one, as its shelf shows it: where it lives, and whether
    it still opens (the two chats still pass the rule, and it is not unlinked)."""

    item: Item
    maker_id: str
    maker_title: str
    live: bool


_ITEM_COLUMNS = (
    "i.id::text AS id, i.relay_id::text AS relay_id, i.artifact_key, i.title, i.kind,"
    " i.direction, i.mode, i.why, i.unlinked_at IS NOT NULL AS unlinked"
)


def _item(row: Any) -> Item:
    return Item(
        id=row.id,
        relay_id=row.relay_id,
        key=row.artifact_key,
        title=row.title,
        kind=row.kind,
        direction=row.direction,
        mode=row.mode,
        why=row.why,
        unlinked=bool(row.unlinked),
    )


async def _add_items(
    s: AsyncSession, relay_id: str, items: Sequence[ItemIn], direction: str
) -> None:
    for it in items[:MAX_ITEMS]:
        await s.execute(
            text(
                "INSERT INTO app.chat_relay_items"
                " (relay_id, artifact_key, title, kind, direction, why, mode)"
                " VALUES (CAST(:r AS uuid), :k, :t, :kind, :d, :why, :mode)"
                " ON CONFLICT DO NOTHING"
            ),
            {
                "r": relay_id,
                "k": it.key[:300],
                "t": it.title[:200],
                "kind": it.kind,
                "d": direction,
                "why": it.why[:200],
                "mode": it.mode,
            },
        )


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
    reply_text: str | None = None
    reply_state: ReplyState | None = None
    asked_at: datetime | None = None
    answered_at: datetime | None = None


_COLUMNS = (
    "r.id::text AS id, r.from_session_id::text AS from_session_id,"
    " r.to_session_id::text AS to_session_id, r.words, r.answer, r.sent_by, r.state,"
    " r.read_run_id::text AS read_run_id, r.reply_text, r.reply_state, r.asked_at,"
    " r.answered_at,"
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
        reply_text=row.reply_text,
        reply_state=row.reply_state,
        asked_at=row.asked_at,
        answered_at=row.answered_at,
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
    if "lent to edit" in said:
        return Refused("only a document can go Can edit; anything else goes read only")
    if "can only be ended" in said:
        return Refused("what goes with a message is set once it's sent")
    if "pass on" in said:
        return Refused("a chat can only pass on what it made or was given, not what it was lent")
    if "join a message" in said:
        return Refused("a file can only go with a message as it is sent")
    return Refused(NOT_A_PAIR)


class ChatRelays:
    @property
    def maker(self) -> async_sessionmaker[AsyncSession]:
        return self._maker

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

    async def draft(
        self,
        ctx: SessionContext,
        from_id: str,
        to_id: str,
        words: str,
        items: Sequence[ItemIn] = (),
    ) -> Relay:
        """A message waiting on its card, replacing one still unanswered from this chat, with
        the things it links (each shown on the card)."""
        return await self._insert(ctx, from_id, to_id, words, sent=False, items=items)

    async def send_granted(
        self,
        ctx: SessionContext,
        from_id: str,
        to_id: str,
        words: str,
        items: Sequence[ItemIn] = (),
    ) -> Relay:
        """A message sent under the pair's Allow for rest of chat, with no card. The insert's
        trigger checks the grant again under a lock, so a Stop landing in between still holds."""
        if not await self.granted(ctx, from_id, to_id):
            raise Refused("there is no standing OK for that chat; it needs a card")
        return await self._insert(ctx, from_id, to_id, words, sent=True, items=items)

    async def _insert(
        self,
        ctx: SessionContext,
        from_id: str,
        to_id: str,
        words: str,
        *,
        sent: bool,
        items: Sequence[ItemIn] = (),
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
                await _add_items(s, relay_id, items, "out")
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
        self,
        ctx: SessionContext,
        relay_id: str,
        answer: Answer,
        words: str | None = None,
        drop: Sequence[str] = (),
        modes: Mapping[str, str] | None = None,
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
                # The things the owner took off the card don't go, in the same write as his OK,
                # while the card still waits (the database refuses it after).
                if drop:
                    await s.execute(
                        text(
                            "DELETE FROM app.chat_relay_items WHERE relay_id = CAST(:id AS uuid)"
                            " AND direction = 'out' AND artifact_key = ANY(:keys)"
                        ),
                        {"id": relay_id, "keys": list(drop)},
                    )
                # His Read only / Can edit toggles, the same way; the database holds Can edit to
                # a document.
                for key, mode in (modes or {}).items():
                    if mode not in ("read", "edit"):
                        raise Refused("a link is read or edit")
                    await s.execute(
                        text(
                            "UPDATE app.chat_relay_items SET mode = :m"
                            " WHERE relay_id = CAST(:id AS uuid) AND direction = 'out'"
                            " AND artifact_key = :k AND mode <> :m"
                        ),
                        {"id": relay_id, "k": key, "m": mode},
                    )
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

    async def items(self, ctx: SessionContext, relay_id: str) -> list[Item]:
        """The things a message links, going out and coming back, in the order they joined."""
        if _uuid(relay_id) is None:
            return []
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_ITEM_COLUMNS} FROM app.chat_relay_items i"
                    " WHERE i.relay_id = CAST(:r AS uuid) ORDER BY i.created_at, i.artifact_key"
                ),
                {"r": relay_id},
            )
            return [_item(r) for r in rows]

    async def linked_into(self, ctx: SessionContext, chat: str) -> list[Linked]:
        """What other chats lent this one, newest first, for its shelf: sent with a message to
        it, or back with the reply to one it sent. One that no longer opens is listed too, as
        "no longer available", until it is unlinked."""
        if _uuid(chat) is None:
            return []
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    "SELECT DISTINCT ON (i.artifact_key, CASE WHEN i.direction = 'out'"
                    f"   THEN r.from_session_id ELSE r.to_session_id END) {_ITEM_COLUMNS},"
                    "  i.created_at,"
                    "  CASE WHEN i.direction = 'out' THEN r.from_session_id"
                    "   ELSE r.to_session_id END::text AS maker_id,"
                    "  coalesce(m.title, '') AS maker_title,"
                    "  EXISTS (SELECT 1 FROM app.chat_relay_link_ok(CAST(:c AS uuid),"
                    "    i.artifact_key) l WHERE l.maker = CASE WHEN i.direction = 'out'"
                    "    THEN r.from_session_id ELSE r.to_session_id END) AS live"
                    " FROM app.chat_relay_items i"
                    " JOIN app.chat_relays r ON r.id = i.relay_id"
                    " LEFT JOIN app.agent_sessions m ON m.id = CASE WHEN i.direction = 'out'"
                    "   THEN r.from_session_id ELSE r.to_session_id END"
                    " WHERE i.unlinked_at IS NULL AND ("
                    "  (i.direction = 'out' AND r.to_session_id = CAST(:c AS uuid)"
                    "   AND r.state IN ('sent', 'read', 'done'))"
                    "  OR (i.direction = 'back' AND r.from_session_id = CAST(:c AS uuid)"
                    "   AND r.state = 'done'))"
                    " ORDER BY i.artifact_key, CASE WHEN i.direction = 'out'"
                    "  THEN r.from_session_id ELSE r.to_session_id END,"
                    "  i.unlinked_at IS NULL DESC, i.created_at DESC"
                ),
                {"c": chat},
            )
            found = sorted(rows, key=lambda r: r.created_at, reverse=True)[:60]
            return [
                Linked(item=_item(r), maker_id=r.maker_id, maker_title=r.maker_title, live=r.live)
                for r in found
            ]

    async def link_maker(
        self, ctx: SessionContext, chat: str, key: str, by: str | None = None
    ) -> str | None:
        """The chat that made `key`, when a live link lends it to `chat` (from `by`, when given:
        one key can be lent by two chats); None otherwise. Every by-id reader of another chat's
        thing asks this, at each read."""
        if _uuid(chat) is None or not key or (by is not None and _uuid(by) is None):
            return None
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT maker::text FROM app.chat_relay_link_ok(CAST(:c AS uuid), :k)"
                        " WHERE CAST(:b AS uuid) IS NULL OR maker = CAST(:b AS uuid) LIMIT 1"
                    ),
                    {"c": chat, "k": key, "b": by},
                )
            ).first()
            return row[0] if row is not None else None

    async def link_back(self, ctx: SessionContext, relay_id: str, items: Sequence[ItemIn]) -> int:
        """Link what the reading turn made back to the chat that asked, with its reply. A refusal
        (a thing it was itself lent) skips that one. How many it linked."""
        linked = 0
        for it in items[:MAX_ITEMS]:
            try:
                async with scoped_session(self._maker, ctx) as s:
                    await _add_items(s, relay_id, [it], "back")
                linked += 1
            except DBAPIError as exc:
                if _refused(exc) is None:
                    raise
        return linked

    async def unlink(self, ctx: SessionContext, item_id: str) -> bool:
        """End a link for good, and every other live one lending the same thing into the same
        chat, so the tile's Unlink means it no longer opens there. False for an unknown one."""
        if _uuid(item_id) is None:
            return False
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT i.artifact_key, i.direction, CASE WHEN i.direction = 'out'"
                        "  THEN r.to_session_id ELSE r.from_session_id END::text AS chat,"
                        " CASE WHEN i.direction = 'out'"
                        "  THEN r.from_session_id ELSE r.to_session_id END::text AS by"
                        " FROM app.chat_relay_items i JOIN app.chat_relays r ON r.id = i.relay_id"
                        " WHERE i.id = CAST(:id AS uuid)"
                    ),
                    {"id": item_id},
                )
            ).first()
            if row is None:
                return False
            # The same thing from the same chat, as the tile shows it (two chats' documents can
            # share a title), and only links that are out: a card still waiting keeps its list.
            await s.execute(
                text(
                    "UPDATE app.chat_relay_items i SET unlinked_at = now()"
                    " FROM app.chat_relays r WHERE r.id = i.relay_id AND i.unlinked_at IS NULL"
                    "  AND i.artifact_key = :k AND ("
                    "   (i.direction = 'out' AND r.to_session_id = CAST(:c AS uuid)"
                    "    AND r.from_session_id = CAST(:b AS uuid)"
                    "    AND r.state IN ('sent', 'read', 'done'))"
                    "   OR (i.direction = 'back' AND r.from_session_id = CAST(:c AS uuid)"
                    "    AND r.to_session_id = CAST(:b AS uuid) AND r.state = 'done'))"
                ),
                {"k": row.artifact_key, "c": row.chat, "b": row.by},
            )
            return True

    async def for_chat(
        self, ctx: SessionContext, session_id: str, *, limit: int = 50
    ) -> list[Relay]:
        """Every message this chat sent or was sent, newest first: the panel's Other chats. A
        card replaced by a newer draft is left out, as the chat no longer shows it."""
        if _uuid(session_id) is None:
            return []
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_COLUMNS}{_FROM}"
                    " WHERE CAST(:sid AS uuid) IN (r.from_session_id, r.to_session_id)"
                    "   AND r.state <> 'replaced'"
                    " ORDER BY r.asked_at DESC LIMIT :n"
                ),
                {"sid": session_id, "n": limit},
            )
            return [_relay(r) for r in rows]

    async def recent(
        self, ctx: SessionContext, *, state: str | None = None, limit: int = 50
    ) -> list[Relay]:
        """The newest messages across every chat, for the debug console."""
        where = " WHERE r.state = :state" if state else ""
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(f"SELECT {_COLUMNS}{_FROM}{where} ORDER BY r.asked_at DESC LIMIT :n"),
                {"state": state, "n": limit} if state else {"n": limit},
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

    async def finish(
        self, ctx: SessionContext, *, keep: Iterable[str] = (), relay_id: str | None = None
    ) -> list[Closed]:
        """Close every message whose reading turn has ended: its answer becomes the reply,
        due back to the asking chat; a turn that errored or said nothing fails it. One claimed
        by a run that never opened (a restart between the claim and the run row) goes back to
        `sent` to be read again, or fails if the two chats no longer pass the rule; one row the
        trigger would refuse must never stall every chat's messages. A reply is kept only while
        the two chats still pass it. Messages this process still holds are left alone, as is any
        whose run is still running. What it closed."""
        where = "r.state = 'read' AND NOT (r.id::text = ANY(:keep))"
        # A message whose chat asked the owner something and waits on his answer, or on its
        # delivery, is still being read: it closes once a turn ends without asking (X4).
        where += (
            " AND NOT (app.chat_relay_pair_ok(r.from_session_id, r.to_session_id) AND EXISTS ("
            "  SELECT 1 FROM app.chat_relay_questions q WHERE q.relay_id = r.id"
            "   AND q.state IN ('waiting', 'answered')))"
        )
        params: dict[str, Any] = {"keep": list(keep)}
        if relay_id is not None:
            where += " AND r.id = CAST(:id AS uuid)"
            params["id"] = relay_id
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relays r SET"
                    "  state = CASE WHEN app.chat_relay_pair_ok(r.from_session_id,"
                    "    r.to_session_id) THEN 'sent' ELSE 'failed' END,"
                    "  read_run_id = NULL"
                    f" WHERE {where} AND NOT EXISTS ("
                    "   SELECT 1 FROM app.runs a WHERE a.id = r.read_run_id)"
                ),
                params,
            )
            rows = await s.execute(
                text(
                    "UPDATE app.chat_relays r SET"
                    "  state = CASE WHEN x.reply <> '' THEN 'done' ELSE 'failed' END,"
                    "  reply_text = NULLIF(left(x.reply, 8000), ''),"
                    "  reply_state = CASE WHEN x.reply <> '' THEN 'due' END"
                    " FROM ("
                    "   SELECT r2.id, CASE WHEN a.status = 'done' AND app.chat_relay_pair_ok("
                    "     r2.from_session_id, r2.to_session_id) THEN coalesce(("
                    "     SELECT btrim(t.content) FROM app.agent_turns t"
                    "     WHERE t.run_id = a.id AND t.role = 'assistant'"
                    "     ORDER BY t.seq DESC LIMIT 1), '') ELSE '' END AS reply"
                    "   FROM app.chat_relays r2 JOIN app.runs a ON a.id = r2.read_run_id"
                    "   WHERE a.status <> 'running'"
                    " ) x"
                    f" WHERE x.id = r.id AND {where}"
                    " RETURNING r.id::text AS id, r.state, r.to_session_id::text AS to_id,"
                    " r.read_run_id::text AS run_id"
                ),
                params,
            )
            return [Closed(r.id, r.state, r.to_id, r.run_id) for r in rows]

    async def fail_unread_reply(self, ctx: SessionContext, relay_id: str) -> None:
        """A reply the asking chat can no longer read (the two chats stopped passing the rule)."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relays SET reply_state = 'failed'"
                    " WHERE id = CAST(:id AS uuid) AND reply_state IN ('due', 'read')"
                ),
                {"id": relay_id},
            )

    async def replies_due(self, ctx: SessionContext, *, limit: int = 20) -> list[Relay]:
        """Replies not yet read by the chat that asked, oldest first."""
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_COLUMNS}{_FROM} WHERE r.reply_state = 'due'"
                    " ORDER BY r.asked_at LIMIT :n"
                ),
                {"n": limit},
            )
            return [_relay(r) for r in rows]

    async def claim_reply(self, ctx: SessionContext, relay_id: str, run_id: str) -> bool:
        """Take a reply for the turn `run_id` in the asking chat. False when another took it, or
        the two chats no longer pass the rule (the reply then fails)."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                row = (
                    await s.execute(
                        text(
                            "UPDATE app.chat_relays SET reply_state = 'read',"
                            "  reply_run_id = CAST(:run AS uuid)"
                            " WHERE id = CAST(:id AS uuid) AND reply_state = 'due' RETURNING id"
                        ),
                        {"id": relay_id, "run": run_id},
                    )
                ).first()
                return row is not None
        except DBAPIError as exc:
            if _refused(exc) is None:
                raise
        await self.fail_unread_reply(ctx, relay_id)
        return False

    async def settle_reply(self, ctx: SessionContext, relay_id: str, *, ok: bool) -> None:
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relays SET reply_state = :to"
                    " WHERE id = CAST(:id AS uuid) AND reply_state = 'read'"
                ),
                {"id": relay_id, "to": "done" if ok else "failed"},
            )

    async def release_reply(self, ctx: SessionContext, relay_id: str) -> None:
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relays SET reply_state = 'due', reply_run_id = NULL"
                    " WHERE id = CAST(:id AS uuid) AND reply_state = 'read'"
                ),
                {"id": relay_id},
            )

    async def finish_replies(self, ctx: SessionContext, *, keep: Iterable[str] = ()) -> None:
        """Close replies read by a turn that has ended; one claimed by a run that never opened
        goes back to `due`."""
        params: dict[str, Any] = {"keep": list(keep)}
        where = "r.reply_state = 'read' AND NOT (r.id::text = ANY(:keep))"
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relays r SET reply_state = 'due', reply_run_id = NULL"
                    f" WHERE {where} AND NOT EXISTS ("
                    "   SELECT 1 FROM app.runs a WHERE a.id = r.reply_run_id)"
                ),
                params,
            )
            await s.execute(
                text(
                    "UPDATE app.chat_relays r SET reply_state ="
                    "  CASE WHEN a.status = 'done' THEN 'done' ELSE 'failed' END"
                    " FROM app.runs a"
                    f" WHERE a.id = r.reply_run_id AND a.status <> 'running' AND {where}"
                ),
                params,
            )

    async def steps(self, ctx: SessionContext, relay: Relay) -> list[tuple[str, bool]]:
        """The tool steps the turn reading this message has taken, in order."""
        if relay.read_run_id is None:
            return []
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    "SELECT name, ok FROM app.run_steps"
                    " WHERE run_id = CAST(:run AS uuid) AND kind = 'tool' ORDER BY idx LIMIT 40"
                ),
                {"run": relay.read_run_id},
            )
            return [(r.name, bool(r.ok)) for r in rows]

    async def take_for(self, ctx: SessionContext, session_id: str, run_id: str) -> list[Relay]:
        """What has come in for this chat's live turn `run_id`, now its to read at this tool
        step: messages sent to it, and replies to messages it sent. A row the rule now refuses
        fails instead. At most three a step."""
        if _uuid(session_id) is None:
            return []
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_COLUMNS}{_FROM}"
                    " WHERE (r.state = 'sent' AND r.to_session_id = CAST(:sid AS uuid)"
                    # One the owner already answered questions on is the runner's to read
                    # again: its brief carries his answers.
                    "     AND NOT EXISTS (SELECT 1 FROM app.chat_relay_questions q"
                    "      WHERE q.relay_id = r.id))"
                    "    OR (r.reply_state = 'due' AND r.from_session_id = CAST(:sid AS uuid))"
                    " ORDER BY r.asked_at LIMIT 3"
                ),
                {"sid": session_id},
            )
            found = [_relay(r) for r in rows]
        taken: list[Relay] = []
        for relay in found:
            # Each claim stands alone: one that breaks must not hide one already claimed, whose
            # reply would otherwise be a turn that never read it.
            try:
                if relay.state == "sent" and relay.to_session_id == session_id:
                    got = await self.claim(ctx, relay.id, run_id)
                else:
                    got = await self.claim_reply(ctx, relay.id, run_id)
            except Exception:
                log.warning("chat_relay_take_failed", relay_id=relay.id, exc_info=True)
                continue
            if got:
                taken.append(relay)
        return taken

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
                    "SELECT EXISTS (SELECT 1 FROM app.chat_relays WHERE"
                    " (state IN ('sent', 'read')"
                    "  AND CAST(:sid AS uuid) IN (from_session_id, to_session_id))"
                    " OR (reply_state IN ('due', 'read')"
                    "  AND CAST(:sid AS uuid) IN (from_session_id, to_session_id)))"
                ),
                {"sid": session_id},
            )
        ).scalar_one()
    )


async def received(s: AsyncSession, session_id: str) -> bool:
    """Whether this chat holds a message, a reply or a document's new version from another chat,
    as a turn of its own or read mid-reply, which a link would publish. Read off
    its own turns, not the relay rows: the row goes when the sending chat is deleted, and a turn
    that failed part-way still stored the message."""
    return bool(
        (
            await s.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM app.agent_turns"
                    " WHERE session_id = CAST(:sid AS uuid) AND ("
                    "  continuation ?| array['relay', 'relay_reply', 'relay_question',"
                    "   'relay_edit']"
                    "  OR jsonb_path_exists(tools, '$[*].owner_notes[*].relay ? (@ != null)')))"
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


async def lent_by(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    chat: str,
    key: str,
    by: str | None = None,
) -> str | None:
    """The chat that lent `chat` the thing `key` through a live link, or None: what a by-id
    reader asks before it opens another chat's file (CROSS_CHAT_MESSAGES_PLAN.md §5a). Any
    failure to ask is no link: a reader fails closed."""
    try:
        return await ChatRelays(maker).link_maker(ctx, chat, key, by)
    except Exception:  # noqa: BLE001 — not lent is the safe answer
        log.warning("chat_relay.link_check_failed", chat=chat, exc_info=True)
        return None
