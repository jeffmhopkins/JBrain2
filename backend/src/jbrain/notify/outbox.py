"""The stored outbox behind the notification stream (migration 0358).

docs/plans/OWNER_NOTIFICATIONS_PLAN.md N1. The bus writes each event here before fanning it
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

from jbrain.db.session import SessionContext, scoped_session
from jbrain.notify.bus import Notification
from jbrain.notify.channels import routed

log = structlog.get_logger()

RETAIN: Final = timedelta(days=7)
#: The most a reconnect replays; a phone further behind gets the newest this many.
REPLAY_MAX: Final = 200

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

    async def append(self, note: Notification) -> Notification:
        note = routed(note)
        note = replace(note, title=_clip(note.title, _TITLE_MAX), body=_clip(note.body, _BODY_MAX))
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
                        "body": note.body,
                        "ref": note.ref[:256],
                        "open": note.open,
                        "collapse": note.collapse[:160],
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
                        " WHERE seq > :after AND created_at > now() - :retain"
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
        """The phone's last acknowledged `seq`; 0 for a phone that never acknowledged one."""
        async with scoped_session(self._maker, await self._owner()) as s:
            got = (
                await s.execute(
                    text(
                        "SELECT acked_seq FROM app.owner_notify_cursors"
                        " WHERE device_id = CAST(:d AS uuid)"
                    ),
                    {"d": device_id},
                )
            ).scalar_one_or_none()
        return int(got or 0)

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
        """Drop events past `RETAIN`; how many went."""
        async with scoped_session(self._maker, await self._owner()) as s:
            result = await s.execute(
                text("DELETE FROM app.owner_notifications WHERE created_at <= now() - :retain"),
                {"retain": RETAIN},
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
