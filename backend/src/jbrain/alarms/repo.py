"""Reading and writing `app.owner_alarms` (migration 0366), always on an owner session.

The phone syncs by version: `changes(after)` is every row whose version is past the one it
holds, tombstones included, so a delete reaches it too (a phone starting from nothing needs
none of them). Everything the owner or jerv sees leaves tombstones out.
"""

from __future__ import annotations

import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.alarms import signal
from jbrain.db.session import SessionContext, scoped_session

Kind = Literal["alarm", "timer"]
Sound = Literal["beacon", "chime", "rise"]
Event = Literal["rang", "stopped", "snoozed", "missed"]

SOUNDS: Final = ("beacon", "chime", "rise")
EVENTS: Final = ("rang", "stopped", "snoozed", "missed")
LABEL_MAX: Final = 80
#: Bit 0 Monday … bit 6 Sunday (the desk panel's convention); 0 rings once.
DAY_NAMES: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_COLUMNS = (
    "id, kind, label, minute, days, zone, duration_s, fire_at, ring_at, sound, snooze_min, enabled,"
    " session_id, last_event, last_event_at, version, deleted_at, updated_at"
)


@dataclass(frozen=True)
class Alarm:
    id: str
    kind: Kind
    label: str
    minute: int | None
    days: int
    zone: str
    duration_s: int | None
    fire_at: datetime | None
    ring_at: datetime | None
    sound: Sound
    snooze_min: int
    enabled: bool
    session_id: str | None
    last_event: Event | None
    last_event_at: datetime | None
    version: int
    deleted_at: datetime | None
    updated_at: datetime

    def wire(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "minute": self.minute,
            "days": self.days,
            "zone": self.zone,
            "duration_s": self.duration_s,
            "fire_at": self.fire_at.isoformat() if self.fire_at else None,
            "ring_at": self.ring_at.isoformat() if self.ring_at else None,
            "sound": self.sound,
            "snooze_min": self.snooze_min,
            "enabled": self.enabled,
            "session_id": self.session_id,
            "last_event": self.last_event,
            "last_event_at": self.last_event_at.isoformat() if self.last_event_at else None,
            "version": self.version,
            "deleted": self.deleted_at is not None,
        }


def _row(r: Any) -> Alarm:
    return Alarm(
        id=str(r.id),
        kind=r.kind,
        label=r.label,
        minute=r.minute,
        days=int(r.days),
        zone=r.zone,
        duration_s=r.duration_s,
        fire_at=r.fire_at,
        ring_at=r.ring_at,
        sound=r.sound,
        snooze_min=int(r.snooze_min),
        enabled=bool(r.enabled),
        session_id=str(r.session_id) if r.session_id else None,
        last_event=r.last_event,
        last_event_at=r.last_event_at,
        version=int(r.version),
        deleted_at=r.deleted_at,
        updated_at=r.updated_at,
    )


# How long a finished timer may still ring on the phone (10 minutes) and then some.
_FINISHED = timedelta(minutes=15)
# A phone's clock a little behind the box's still names the ring it means.
_SKEW = timedelta(minutes=1)


class TooMany(Exception):
    """The 50-row cap the table's trigger holds."""


class NotForTimers(Exception):
    """A timer's end is fixed: only its label and its switch change."""


def clean_label(raw: str) -> str:
    """A label as the phone and jerv will read it: one line, no control or invisible format
    characters (a bidi override turns a label around), at most LABEL_MAX characters."""
    kept = "".join(c for c in raw if unicodedata.category(c) not in ("Cc", "Cf"))
    return " ".join(kept.split())[:LABEL_MAX]


def _zone(name: str) -> ZoneInfo:
    # A zone that stopped resolving must not take every alarm's sync down with it.
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("America/New_York")


def occurrence(minute: int, days: int, zone: str, now: datetime) -> datetime | None:
    """The first ring of `minute` (in `zone`) on the `days` mask strictly after `now`; with no
    days, the next one at all. A wall time a spring-forward skips rings at the shifted instant,
    as java.time does on the phone."""
    tz = _zone(zone)
    local = now.astimezone(tz)
    for ahead in range(8):
        day = (local + timedelta(days=ahead)).date()
        if days and not days & (1 << day.weekday()):
            continue
        at = datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=tz)
        at = at.astimezone(UTC).astimezone(tz)  # normalise a skipped wall time forward
        if at > now:
            return at.astimezone(UTC)
    return None


def next_ring(alarm: Alarm, now: datetime) -> datetime | None:
    """When an enabled alarm or timer next rings, for showing; the phone computes its own."""
    if not alarm.enabled or alarm.deleted_at is not None:
        return None
    if alarm.kind == "timer":
        return alarm.fire_at if alarm.fire_at and alarm.fire_at > now else None
    if alarm.days == 0:
        return alarm.ring_at if alarm.ring_at and alarm.ring_at > now else None
    assert alarm.minute is not None
    return occurrence(alarm.minute, alarm.days, alarm.zone, now)


class SqlAlarmRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def _one(
        self,
        ctx: SessionContext,
        sql: str,
        params: dict[str, Any],
        sweep_before: datetime | None = None,
    ) -> Alarm | None:
        async with scoped_session(self._maker, ctx) as s:
            if sweep_before is not None:
                # Timers long done that no phone reported go now, as deletes the phone syncs.
                await s.execute(
                    text(
                        "UPDATE app.owner_alarms SET deleted_at = now() WHERE kind = 'timer'"
                        " AND deleted_at IS NULL AND fire_at < :before"
                    ),
                    {"before": sweep_before - _FINISHED},
                )
            try:
                row = (await s.execute(text(sql), params)).one_or_none()
            except Exception as exc:
                if "at most 50" in str(exc):
                    raise TooMany from exc
                raise
            await s.commit()
        if row is None:
            return None
        signal.changed()
        return _row(row)

    async def create_alarm(
        self,
        ctx: SessionContext,
        *,
        minute: int,
        days: int = 0,
        zone: str,
        label: str = "",
        sound: Sound = "beacon",
        snooze_min: int = 10,
        session_id: str | None = None,
        now: datetime | None = None,
    ) -> Alarm:
        got = await self._one(
            ctx,
            "INSERT INTO app.owner_alarms (kind, label, minute, days, zone, ring_at, sound,"
            " snooze_min, session_id) VALUES ('alarm', :label, :minute, :days, :zone, :ring_at,"
            f" :sound, :snooze, CAST(:session AS uuid)) RETURNING {_COLUMNS}",
            {
                "label": clean_label(label),
                "ring_at": None if days else occurrence(minute, 0, zone, now or datetime.now(UTC)),
                "minute": minute,
                "days": days,
                "zone": zone,
                "sound": sound,
                "snooze": snooze_min,
                "session": session_id,
            },
            sweep_before=now or datetime.now(UTC),
        )
        assert got is not None
        return got

    async def create_timer(
        self,
        ctx: SessionContext,
        *,
        seconds: int,
        label: str = "",
        now: datetime | None = None,
        session_id: str | None = None,
    ) -> Alarm:
        start = now or datetime.now(UTC)
        got = await self._one(
            ctx,
            "INSERT INTO app.owner_alarms (kind, label, duration_s, fire_at, session_id)"
            " VALUES ('timer', :label, :seconds, :fire_at, CAST(:session AS uuid))"
            f" RETURNING {_COLUMNS}",
            {
                "label": clean_label(label),
                "seconds": seconds,
                "fire_at": start + timedelta(seconds=seconds),
                "session": session_id,
            },
            sweep_before=start,
        )
        assert got is not None
        return got

    async def live(self, ctx: SessionContext) -> list[Alarm]:
        """Every alarm and timer not deleted, alarms by time of day, then timers by end."""
        async with scoped_session(self._maker, ctx) as s:
            rows = (
                await s.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM app.owner_alarms WHERE deleted_at IS NULL"
                        " ORDER BY kind, minute NULLS LAST, fire_at NULLS LAST, created_at"
                    )
                )
            ).all()
        return [_row(r) for r in rows]

    async def chat_summary(
        self, ctx: SessionContext, now: datetime
    ) -> dict[str, tuple[int, datetime]]:
        """Each chat whose timers and one-off alarms are still to ring → (how many, the
        soonest), for the Chats list's chip beside its reminders. A repeating alarm is left
        out: it would hold the chip up for good."""
        out: dict[str, tuple[int, datetime]] = {}
        for alarm in await self.live(ctx):
            if alarm.session_id is None or (alarm.kind == "alarm" and alarm.days):
                continue
            at = next_ring(alarm, now)
            if at is None:
                continue
            n, soonest = out.get(alarm.session_id, (0, at))
            out[alarm.session_id] = (n + 1, min(soonest, at))
        return out

    async def get(self, ctx: SessionContext, alarm_id: str) -> Alarm | None:
        """One live row by its id, or by the first 8 or more characters of it."""
        key = alarm_id.strip().lower()
        try:
            uuid.UUID(key)
            where, params = "id = CAST(:id AS uuid)", {"id": key}
        except ValueError:
            if len(key) < 8 or not all(c in "0123456789abcdef-" for c in key):
                return None
            where, params = "id::text LIKE :prefix", {"prefix": key + "%"}
        async with scoped_session(self._maker, ctx) as s:
            rows = (
                await s.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM app.owner_alarms"
                        f" WHERE deleted_at IS NULL AND {where} LIMIT 2"
                    ),
                    params,
                )
            ).all()
        return _row(rows[0]) if len(rows) == 1 else None

    async def update(
        self, ctx: SessionContext, alarm_id: str, *, now: datetime | None = None, **fields: Any
    ) -> Alarm | None:
        """Change some of an alarm's fields; None when it isn't there (or was deleted). A
        timer's only changeable fields are its label and its switch (`NotForTimers`)."""
        allowed = {"label", "minute", "days", "zone", "sound", "snooze_min", "enabled"}
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        current = await self.get(ctx, alarm_id)
        if current is None or not sets:
            return current
        if current.kind == "timer" and not set(sets) <= {"label", "enabled"}:
            raise NotForTimers
        if "label" in sets:
            sets["label"] = clean_label(str(sets["label"]))
        if current.kind == "alarm":
            minute = int(sets.get("minute", current.minute or 0))
            days = int(sets.get("days", current.days))
            zone = str(sets.get("zone", current.zone))
            # A one-off's instant moves with its time, and a switch back on is a new promise.
            # Switched on with its moment past (the phone never said it rang) is renewed too.
            stale = current.ring_at is None or current.ring_at <= (now or datetime.now(UTC))
            renewed = bool({"minute", "days", "zone"} & set(sets)) or (
                sets.get("enabled") is True and (not current.enabled or stale)
            )
            if days:
                sets["ring_at"] = None
            elif renewed or current.ring_at is None:
                sets["ring_at"] = occurrence(minute, 0, zone, now or datetime.now(UTC))
        assignments = ", ".join(f"{k} = :{k}" for k in sets)
        return await self._one(
            ctx,
            f"UPDATE app.owner_alarms SET {assignments}"
            f" WHERE id = CAST(:id AS uuid) AND deleted_at IS NULL RETURNING {_COLUMNS}",
            {**sets, "id": current.id},
        )

    async def delete(self, ctx: SessionContext, alarm_id: str) -> bool:
        got = await self._one(
            ctx,
            "UPDATE app.owner_alarms SET deleted_at = now(), enabled = false"
            f" WHERE id = CAST(:id AS uuid) AND deleted_at IS NULL RETURNING {_COLUMNS}",
            {"id": alarm_id},
        )
        return got is not None

    async def record_event(
        self, ctx: SessionContext, alarm_id: str, event: Event, at: datetime
    ) -> Alarm | None:
        """What the phone reports. A stopped or missed one-off alarm switches itself off, and a
        finished timer goes, as the phone already dropped it — but only when the report is of
        the ring it holds now: a late report of an old ring must not undo a move made since."""
        return await self._one(
            ctx,
            "UPDATE app.owner_alarms SET last_event = :event, last_event_at = :at,"
            " enabled = CASE WHEN :event IN ('stopped', 'missed') AND kind = 'alarm'"
            "   AND days = 0 AND ring_at <= :late THEN false ELSE enabled END,"
            " deleted_at = CASE WHEN kind = 'timer' AND :event IN ('stopped', 'missed')"
            "   AND fire_at <= :late THEN now() ELSE deleted_at END"
            f" WHERE id = CAST(:id AS uuid) AND deleted_at IS NULL RETURNING {_COLUMNS}",
            {"id": alarm_id, "event": event, "at": at, "late": at + _SKEW},
        )

    async def changes(self, ctx: SessionContext, after: int) -> tuple[list[Alarm], int, int]:
        """Rows past `after`, oldest change first; the version the phone should hold next; and
        the table's newest version, which a phone holding more than it knows to start over
        from (a restored box). From 0, tombstones are left out: nothing to delete yet."""
        live_only = " AND deleted_at IS NULL" if after == 0 else ""
        async with scoped_session(self._maker, ctx) as s:
            rows = (
                await s.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM app.owner_alarms WHERE version > :after"
                        f"{live_only} ORDER BY version"
                    ),
                    {"after": after},
                )
            ).all()
            head = (
                await s.execute(text("SELECT coalesce(max(version), 0) FROM app.owner_alarms"))
            ).scalar_one()
        got = [_row(r) for r in rows]
        return got, max([after, *(a.version for a in got)]), int(head)
