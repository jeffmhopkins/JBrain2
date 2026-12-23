"""The Android app as the owner's location source, and the sharing switch it obeys.

docs/plans/ANDROID_APP_PLAN.md wave L. An enrolled phone posts its fixes over the owner
site (`api/location_app.py`); the box stores them under a location subject linked to that
phone, so the trail, heat map, timeline, geofences and jerv's tools read them exactly as
they read the old OwnTracks phone's. On its first fix a phone is linked to the owner's
existing phone history when there is one, so the history carries on in one row.

The switch (owner, 2026-12-23: "quickly set my location settings as available or not
available") is one state for the owner: `on`, `paused` until a time, or `off`. The phone
stops recording on anything but `on`; the box also drops a fix captured while it wasn't,
which covers a phone that hasn't heard yet and fixes queued during a pause.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger(__name__)

SharingState = Literal["on", "paused", "off"]


@dataclass(frozen=True)
class Sharing:
    state: SharingState
    until: datetime | None
    changed_at: datetime | None
    last_pause_from: datetime | None = None
    last_pause_to: datetime | None = None

    def effective(self, now: datetime) -> "Sharing":
        """A pause whose time has come is on again, without anything having to write it."""
        if self.state == "paused" and self.until is not None and self.until <= now:
            return Sharing(
                state="on",
                until=None,
                changed_at=self.until,
                last_pause_from=self.last_pause_from,
                last_pause_to=self.until,
            )
        return self

    def allows(self, captured_at: datetime) -> bool:
        """Whether a fix captured then may be stored, judged on an `effective` state."""
        if self.state != "on":
            return self.last_pause_from is not None and captured_at < self.last_pause_from
        if self.last_pause_from is None:
            return True
        end = self.last_pause_to
        return not (self.last_pause_from <= captured_at and (end is None or captured_at < end))


DEFAULT_SHARING = Sharing(state="on", until=None, changed_at=None)


@dataclass(frozen=True)
class AppLink:
    owner_device_id: str
    label: str
    subject_id: str
    report: dict[str, Any] | None
    report_at: datetime | None


class SqlAppSource:
    """Every method runs under the caller's context; the tables' RLS admits only a full
    owner holding the location scope (`location_sharing`) or the owner (`owner_devices`)."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def sharing(self, ctx: SessionContext, now: datetime) -> Sharing:
        async with scoped_session(self._maker, ctx) as session:
            return (await self._read(session, ctx)).effective(now)

    async def set_sharing(
        self, ctx: SessionContext, state: SharingState, until: datetime | None, now: datetime
    ) -> Sharing:
        async with scoped_session(self._maker, ctx) as session:
            # Locked so two taps in a row can't both read "on" and lose the pause start.
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('location_sharing:' || :p))"),
                {"p": ctx.principal_id},
            )
            before = (await self._read(session, ctx)).effective(now)
            pause_from, pause_to = before.last_pause_from, before.last_pause_to
            if state == "on":
                if before.state != "on":
                    pause_to = now
            elif before.state == "on":
                pause_from, pause_to = now, None
            after = Sharing(
                state=state,
                until=until if state == "paused" else None,
                changed_at=now,
                last_pause_from=pause_from,
                last_pause_to=pause_to,
            )
            await session.execute(
                text(
                    "INSERT INTO app.location_sharing"
                    " (principal_id, state, until, changed_at, last_pause_from, last_pause_to)"
                    " VALUES (cast(:p AS uuid), :state, :until, :at, :pf, :pt)"
                    " ON CONFLICT (principal_id) DO UPDATE SET state = EXCLUDED.state,"
                    "  until = EXCLUDED.until, changed_at = EXCLUDED.changed_at,"
                    "  last_pause_from = EXCLUDED.last_pause_from,"
                    "  last_pause_to = EXCLUDED.last_pause_to"
                ),
                {
                    "p": ctx.principal_id,
                    "state": after.state,
                    "until": after.until,
                    "at": now,
                    "pf": after.last_pause_from,
                    "pt": after.last_pause_to,
                },
            )
        return after

    @staticmethod
    async def _read(session: AsyncSession, ctx: SessionContext) -> Sharing:
        row = (
            await session.execute(
                text(
                    "SELECT state, until, changed_at, last_pause_from, last_pause_to"
                    " FROM app.location_sharing WHERE principal_id = cast(:p AS uuid)"
                ),
                {"p": ctx.principal_id},
            )
        ).first()
        if row is None:
            return DEFAULT_SHARING
        return Sharing(
            state=row.state,
            until=row.until,
            changed_at=row.changed_at,
            last_pause_from=row.last_pause_from,
            last_pause_to=row.last_pause_to,
        )

    async def subject_for(self, ctx: SessionContext, device_id: str, label: str) -> str:
        """The subject this phone's fixes go under, linking one on its first fix."""
        async with scoped_session(self._maker, ctx) as session:
            # One lock for every phone, not one each: two phones linking at once would
            # otherwise both pick the same free history (a batch takes it once, so it's cheap).
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('owner_device_loc'))")
            )
            linked = (
                await session.execute(
                    text(
                        "SELECT location_subject_id::text AS sid FROM app.owner_devices"
                        " WHERE id = cast(:d AS uuid)"
                    ),
                    {"d": device_id},
                )
            ).scalar_one_or_none()
            if linked:
                return linked
            sid = await self._history_to_continue(session) or await self._new_subject(
                session, label
            )
            await session.execute(
                text(
                    "UPDATE app.owner_devices SET location_subject_id = cast(:s AS uuid)"
                    " WHERE id = cast(:d AS uuid)"
                ),
                {"s": sid, "d": device_id},
            )
            return sid

    @staticmethod
    async def _history_to_continue(session: AsyncSession) -> str | None:
        """The owner's phone history no other app phone has taken: a phone subject "Me"
        operates, else the one phone with a live OwnTracks key (the family's were
        revoked when the family map was retired). Never a guess among several."""
        free = (
            " s.kind = 'device' AND s.device_role IS NULL"
            " AND NOT EXISTS (SELECT 1 FROM app.owner_devices o"
            "                 WHERE o.location_subject_id = s.id)"
        )
        mine = (
            await session.execute(
                text(
                    "SELECT s.id::text AS sid, max(f.captured_at) AS last"
                    " FROM app.subjects s"
                    " JOIN app.entities d ON d.subject_id = s.id AND d.status != 'merged'"
                    " JOIN app.facts fa ON fa.entity_id = d.id AND fa.predicate = 'operatedBy'"
                    "   AND fa.kind = 'relationship' AND fa.status = 'active'"
                    "   AND fa.assertion = 'asserted'"
                    " JOIN app.entities me ON me.id = fa.object_entity_id"
                    "   AND me.subject_id IS NOT NULL AND lower(me.canonical_name) = 'me'"
                    "   AND me.status != 'merged'"
                    " LEFT JOIN app.location_fixes f ON f.subject_id = s.id"
                    f" WHERE {free}"
                    " GROUP BY s.id ORDER BY last DESC NULLS LAST LIMIT 1"
                )
            )
        ).first()
        if mine is not None:
            return mine.sid
        keyed = (
            await session.execute(
                text(
                    "SELECT DISTINCT s.id::text AS sid FROM app.subjects s"
                    " JOIN app.principals p ON p.subject_id = s.id AND p.kind = 'device_key'"
                    "   AND p.revoked_at IS NULL"
                    f" WHERE {free}"
                    # Never a phone the graph says someone else operates: the owner's fixes
                    # would join that person's history, which their key may read.
                    "   AND NOT EXISTS (SELECT 1 FROM app.entities d"
                    "     JOIN app.facts fa ON fa.entity_id = d.id AND fa.predicate = 'operatedBy'"
                    "       AND fa.kind = 'relationship' AND fa.status = 'active'"
                    "     JOIN app.entities who ON who.id = fa.object_entity_id"
                    "     WHERE d.subject_id = s.id AND d.status != 'merged'"
                    "       AND lower(who.canonical_name) != 'me')"
                    " LIMIT 2"
                )
            )
        ).all()
        return keyed[0].sid if len(keyed) == 1 else None

    @staticmethod
    async def _new_subject(session: AsyncSession, label: str) -> str:
        sid = str(uuid.uuid4())
        await session.execute(
            text(
                "INSERT INTO app.subjects (id, display_name, kind) VALUES (cast(:s AS uuid), :n,"
                " 'device')"
            ),
            {"s": sid, "n": label[:80] or "Phone"},
        )
        return sid

    async def relink(self, ctx: SessionContext, device_id: str, subject_id: str | None) -> bool:
        """Point a phone at another phone history (or none, so its next fix links anew).
        False if the phone or subject isn't one, or another app phone already has it."""
        async with scoped_session(self._maker, ctx) as session:
            if subject_id is not None:
                ok = (
                    await session.execute(
                        text(
                            "SELECT 1 FROM app.subjects s WHERE s.id = cast(:s AS uuid)"
                            " AND s.kind = 'device' AND s.device_role IS NULL"
                            " AND NOT EXISTS (SELECT 1 FROM app.owner_devices o"
                            "   WHERE o.location_subject_id = s.id AND o.id <> cast(:d AS uuid))"
                        ),
                        {"s": subject_id, "d": device_id},
                    )
                ).first()
                if ok is None:
                    return False
            done = await session.execute(
                text(
                    "UPDATE app.owner_devices SET location_subject_id = cast(:s AS uuid)"
                    " WHERE id = cast(:d AS uuid) RETURNING id"
                ),
                {"s": subject_id, "d": device_id},
            )
            return done.first() is not None

    async def save_report(
        self, ctx: SessionContext, device_id: str, report: dict[str, Any], now: datetime
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.owner_devices SET location_report = cast(:r AS jsonb),"
                    " location_report_at = :at WHERE id = cast(:d AS uuid)"
                ),
                {"r": json.dumps(report), "at": now, "d": device_id},
            )

    async def links(self, ctx: SessionContext) -> dict[str, AppLink]:
        """Each linked, unrevoked app phone, keyed by its location subject."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT id::text AS id, label, location_subject_id::text AS sid,"
                        " location_report, location_report_at FROM app.owner_devices"
                        " WHERE location_subject_id IS NOT NULL AND revoked_at IS NULL"
                        # owner_devices admits a narrowed owner; which history is the
                        # phone's, and what it says of its tracking, is location's.
                        "   AND app.is_full_owner()"
                    )
                )
            ).all()
        return {
            r.sid: AppLink(
                owner_device_id=r.id,
                label=r.label,
                subject_id=r.sid,
                report=r.location_report,
                report_at=r.location_report_at,
            )
            for r in rows
        }


class _FindsOwner(Protocol):
    async def find_active_owner(self) -> Any: ...


async def owner_allows(
    maker: "async_sessionmaker[AsyncSession]",
    auth: _FindsOwner,
    captured_at: datetime,
    now: datetime,
) -> bool:
    """Whether the owner's switch lets a fix captured then be stored, for the ingest paths that
    don't come from the app (an OwnTracks key, MQTT). Every key follows it: the family's keys
    were revoked with the family map, so the keys left are the owner's. A box with no owner has
    no switch."""
    owner = await auth.find_active_owner()
    if owner is None:
        return True
    ctx = SessionContext(principal_id=owner.id, principal_kind="owner")
    return (await SqlAppSource(maker).sharing(ctx, now)).allows(captured_at)


class ReadsSharing(Protocol):
    async def sharing(self, ctx: SessionContext, now: datetime) -> Sharing: ...


async def switch_note(source: ReadsSharing, ctx: SessionContext, now: datetime) -> str | None:
    """What to say instead of the owner's position while their switch isn't on, or None. One
    wording for every reader (jerv's turn, its tools, GrowBot). A switch that can't be read
    counts as not on: the owner may have just turned it off."""
    try:
        sharing = await source.sharing(ctx, now)
    except Exception as exc:  # noqa: BLE001 - the switch read must not break the caller
        log.warning("location.sharing_read_failed", error=repr(exc))
        return "The box couldn't check the owner's location switch just now, so no position."
    if sharing.state == "off":
        return "The owner has turned location sharing off, so their position isn't available."
    if sharing.state == "paused" and sharing.until is not None:
        return (
            "The owner has paused location sharing until"
            f" {sharing.until.isoformat(timespec='minutes')} (say it in their time zone),"
            " so their position isn't available until then."
        )
    return None
