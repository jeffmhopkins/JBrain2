"""The stored outbox behind the notification stream (migration 0358).

docs/archive/OWNER_NOTIFICATIONS_PLAN.md N1. The bus writes each event here before fanning it
out; a phone that reconnects reads the rows after its last acknowledged `seq`, so an event
raised while it was out of reach still arrives. A week is kept: older catch-up is noise.

Every query runs on an owner session (CLAUDE.md rule 3). The owner's principal is looked up
on first use and cached, since the outbox is built before the owner may exist.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from typing import Final

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_shares import share_sensitivity
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.db.session import SessionContext, scoped_session
from jbrain.notify.bus import Notification
from jbrain.notify.channels import chat_of, routed

log = structlog.get_logger()

RETAIN: Final = timedelta(days=7)
#: The most a reconnect replays; a phone further behind gets the newest this many.
REPLAY_MAX: Final = 200
#: The most rows kept inside `RETAIN`: camera motion and radio refusals can be set off from
#: outside, so the week alone doesn't bound the table.
KEEP_MAX: Final = 5000

_TITLE_MAX = 512
_BODY_MAX = 4000


def _clip(value: str, limit: int) -> str:
    raw = value.encode()
    if len(raw) <= limit:
        return value
    return raw[: limit - 3].decode(errors="ignore") + "..."


class OwnerMissing(Exception):
    """No owner principal yet, so there is no one to store a notification for."""


class SqlOwnerOutbox:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        owner_id: Callable[[], Awaitable[str | None]],
    ):
        self._maker = maker
        self._owner_id = owner_id
        self._ctx: SessionContext | None = None

    async def _owner(self) -> SessionContext:
        if self._ctx is None:
            pid = await self._owner_id()
            if pid is None:
                raise OwnerMissing
            self._ctx = SessionContext(principal_id=str(pid), principal_kind="owner")
        return self._ctx

    async def private(self, session_id: str) -> bool:
        """Whether a chat's text must stay off the lock screen and out of this table: the chat,
        or a chat above it (a helper's brief came from its parent), reads a firewalled domain,
        names a subject, or has turns that read one (`share_sensitivity`, which also counts
        mail). Fails closed: a chat that can't be read is private."""
        ctx = await self._owner()
        try:
            async with scoped_session(self._maker, ctx) as s:
                chain = (
                    await s.execute(
                        text(
                            "WITH RECURSIVE chain AS ("
                            " SELECT id, parent_session_id, domain_scopes, subject_ids"
                            " FROM app.agent_sessions WHERE id = CAST(:sid AS uuid)"
                            " UNION SELECT p.id, p.parent_session_id, p.domain_scopes,"
                            " p.subject_ids FROM app.agent_sessions p"
                            " JOIN chain c ON p.id = c.parent_session_id)"
                            " SELECT id, domain_scopes, subject_ids FROM chain"
                        ),
                        {"sid": session_id},
                    )
                ).all()
            if not chain:
                return True
            for row in chain:
                if not SENSITIVE_SCOPES.isdisjoint(row.domain_scopes or ()) or row.subject_ids:
                    return True
            # Turns that read a firewalled source, in this chat or any above it.
            for chat_id in [session_id, *(str(r.id) for r in chain if str(r.id) != session_id)]:
                reasons = await share_sensitivity(self._maker, ctx, chat_id)
                if reasons is None or reasons:
                    return True
        except Exception:
            log.warning("notify.private_check_failed", exc_info=True)
            return True
        return False

    async def append(self, note: Notification) -> Notification:
        note = routed(note)
        chat = chat_of(note.open)
        if chat is not None and not note.private and await self.private(chat):
            note = replace(note, private=True)
        note = replace(
            note,
            title=_clip(note.title, _TITLE_MAX),
            body=_clip(note.body, _BODY_MAX),
            ref=_clip(note.ref, 256),
            collapse=_clip(note.collapse, 160),
        )
        async with scoped_session(self._maker, await self._owner()) as s:
            row = (
                await s.execute(
                    text(
                        "INSERT INTO app.owner_notifications"
                        " (kind, channel, title, body, ref, open, collapse, private)"
                        " VALUES (:kind, :channel, :title, :body, :ref, :open, :collapse,"
                        " :private) RETURNING seq, id"
                    ),
                    {
                        "kind": note.kind,
                        "channel": note.channel,
                        "title": note.title,
                        # A private chat's words stay in the chat, behind its own firewall: the
                        # row keeps only the title. The live phone still gets the words, kept
                        # off its lock screen; a replay shows the title and opens the chat.
                        "body": "" if note.private else note.body,
                        "ref": note.ref,
                        "open": note.open,
                        "collapse": note.collapse,
                        "private": note.private,
                    },
                )
            ).one()
            await s.commit()
        return replace(note, seq=int(row.seq), id=str(row.id))

    async def since(self, after: int) -> list[Notification]:
        """The stored events after `after`, oldest first: at most `REPLAY_MAX` (the newest of
        them) and none older than `RETAIN`."""
        async with scoped_session(self._maker, await self._owner()) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT * FROM (SELECT seq, id, kind, channel, title, body, ref, open,"
                        " collapse, private FROM app.owner_notifications"
                        " WHERE seq > :after AND created_at > now() - CAST(:retain AS interval)"
                        " ORDER BY seq DESC LIMIT :limit) newest ORDER BY seq"
                    ),
                    {"after": after, "retain": RETAIN, "limit": REPLAY_MAX},
                )
            ).all()
        return [
            Notification(
                kind=r.kind,
                title=r.title,
                body=r.body,
                ref=r.ref,
                channel=r.channel,
                open=r.open,
                collapse=r.collapse,
                private=r.private,
                seq=int(r.seq),
                id=str(r.id),
            )
            for r in rows
        ]

    async def cursor(self, device_id: str) -> int:
        """The phone's last acknowledged `seq`. A phone seen for the first time starts at the
        newest row, so a newly paired phone doesn't ring with the past week."""
        async with scoped_session(self._maker, await self._owner()) as s:
            await s.execute(
                text(
                    "INSERT INTO app.owner_notify_cursors (device_id, acked_seq)"
                    " SELECT CAST(:d AS uuid), coalesce(max(seq), 0)"
                    " FROM app.owner_notifications ON CONFLICT (device_id) DO NOTHING"
                ),
                {"d": device_id},
            )
            got = (
                await s.execute(
                    text(
                        "SELECT acked_seq FROM app.owner_notify_cursors"
                        " WHERE device_id = CAST(:d AS uuid)"
                    ),
                    {"d": device_id},
                )
            ).scalar_one()
            await s.commit()
        return int(got)

    async def ack(self, device_id: str, seq: int) -> int:
        """Move the phone's cursor up to `seq` (never back, and never past the newest row) and
        return where it now stands."""
        async with scoped_session(self._maker, await self._owner()) as s:
            got = (
                await s.execute(
                    text(
                        "INSERT INTO app.owner_notify_cursors AS c (device_id, acked_seq)"
                        " VALUES (CAST(:d AS uuid), LEAST(:seq,"
                        "   (SELECT coalesce(max(seq), 0) FROM app.owner_notifications)))"
                        " ON CONFLICT (device_id) DO UPDATE"
                        " SET acked_seq = GREATEST(c.acked_seq, EXCLUDED.acked_seq),"
                        "     updated_at = now()"
                        " RETURNING acked_seq"
                    ),
                    {"d": device_id, "seq": max(0, seq)},
                )
            ).scalar_one()
            await s.commit()
        return int(got)

    async def prune(self) -> int:
        """Drop events past `RETAIN`, and all but the newest `KEEP_MAX`; how many went."""
        async with scoped_session(self._maker, await self._owner()) as s:
            result = await s.execute(
                text(
                    "DELETE FROM app.owner_notifications"
                    " WHERE created_at <= now() - CAST(:retain AS interval)"
                    " OR seq <= (SELECT seq FROM app.owner_notifications"
                    "   ORDER BY seq DESC OFFSET :keep LIMIT 1)"
                ),
                {"retain": RETAIN, "keep": KEEP_MAX},
            )
            await s.commit()
        return int(getattr(result, "rowcount", 0) or 0)


async def prune_loop(outbox: SqlOwnerOutbox, *, every_s: float = 3600.0) -> None:
    """Prune the outbox hourly for the app's lifetime; a failed pass waits for the next."""
    while True:
        try:
            await outbox.prune()
        except OwnerMissing:
            pass
        except Exception:
            log.warning("notify.prune_failed", exc_info=True)
        await asyncio.sleep(every_s)
