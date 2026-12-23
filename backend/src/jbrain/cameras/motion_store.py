"""The motion tables: per-camera detection settings and webhook token, zones, and motion
events (migration 0362, all owner-only). docs/plans/LAN_CAMERAS_PLAN.md W3b.

Rules and settings are stored as JSON and read back through the pydantic models in
`motion_rules`, so a stored value the models no longer accept reads as the defaults.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.cameras.config import clean_name
from jbrain.cameras.motion_rules import (
    MAX_ZONES_PER_VIEW,
    Box,
    DetectionSettings,
    IgnoreRule,
    WatchRule,
    Zone,
    ZoneKind,
    check_polygon,
    read_rule,
    read_settings,
)
from jbrain.db.session import SessionContext, scoped_session

MAX_PAGE = 200
MAX_SAID_CHARS = 1000
# How long a jerv wake may wait for its turn before it is no longer worth one.
WAKE_EXPIRES_S = 600


class ZoneError(ValueError):
    """A zone that can't be saved as asked; its text says why."""


def _uuid(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_matches(presented: str, stored_hash: str | None) -> bool:
    if not stored_hash or not presented:
        return False
    return hmac.compare_digest(hash_token(presented), stored_hash)


@dataclass(frozen=True)
class CameraZone:
    id: str
    camera_id: str
    view_id: str
    name: str
    kind: ZoneKind
    points: tuple[tuple[float, float], ...]
    rule: WatchRule | IgnoreRule

    def as_zone(self) -> Zone:
        return Zone(self.id, self.name, self.kind, self.points, self.rule)


def _zone(row: Any) -> CameraZone:
    points = row.points if isinstance(row.points, list) else json.loads(row.points)
    rule = row.rule if isinstance(row.rule, dict) else json.loads(row.rule)
    return CameraZone(
        id=row.id,
        camera_id=row.camera_id,
        view_id=row.view_id,
        name=row.name,
        kind=row.kind,
        points=tuple((float(x), float(y)) for x, y in points),
        rule=read_rule(row.kind, rule),
    )


def _json(raw: Any) -> Any:
    return json.loads(raw) if isinstance(raw, str) else raw


class MotionSettingsStore(Protocol):
    async def get(self, ctx: SessionContext, camera_id: str) -> DetectionSettings: ...

    async def put(
        self, ctx: SessionContext, camera_id: str, settings: DetectionSettings
    ) -> DetectionSettings: ...

    async def all(self, ctx: SessionContext) -> dict[str, DetectionSettings]: ...

    async def webhook_hash(self, ctx: SessionContext, camera_id: str) -> str | None: ...

    async def set_webhook_hash(
        self, ctx: SessionContext, camera_id: str, digest: str | None
    ) -> None: ...

    async def forget_cameras(self, ctx: SessionContext, keep: Iterable[str]) -> int: ...


class MotionSettingsRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def get(self, ctx: SessionContext, camera_id: str) -> DetectionSettings:
        async with scoped_session(self._maker, ctx) as session:
            raw = (
                await session.execute(
                    text("SELECT settings FROM app.camera_motion_settings WHERE camera_id = :cid"),
                    {"cid": camera_id},
                )
            ).scalar_one_or_none()
        return read_settings(_json(raw))

    async def put(
        self, ctx: SessionContext, camera_id: str, settings: DetectionSettings
    ) -> DetectionSettings:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.camera_motion_settings (camera_id, settings)"
                    " VALUES (:cid, CAST(:s AS jsonb))"
                    " ON CONFLICT (camera_id) DO UPDATE"
                    " SET settings = excluded.settings, updated_at = now()"
                ),
                {"cid": camera_id, "s": settings.model_dump_json()},
            )
        return settings

    async def all(self, ctx: SessionContext) -> dict[str, DetectionSettings]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text("SELECT camera_id, settings FROM app.camera_motion_settings")
            )
            return {r.camera_id: read_settings(_json(r.settings)) for r in rows}

    async def webhook_hash(self, ctx: SessionContext, camera_id: str) -> str | None:
        async with scoped_session(self._maker, ctx) as session:
            return (
                await session.execute(
                    text(
                        "SELECT webhook_hash FROM app.camera_motion_settings WHERE camera_id = :cid"
                    ),
                    {"cid": camera_id},
                )
            ).scalar_one_or_none()

    async def set_webhook_hash(
        self, ctx: SessionContext, camera_id: str, digest: str | None
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.camera_motion_settings (camera_id, webhook_hash)"
                    " VALUES (:cid, :h)"
                    " ON CONFLICT (camera_id) DO UPDATE"
                    " SET webhook_hash = excluded.webhook_hash, updated_at = now()"
                ),
                {"cid": camera_id, "h": digest},
            )

    async def forget_cameras(self, ctx: SessionContext, keep: Iterable[str]) -> int:
        async with scoped_session(self._maker, ctx) as session:
            gone = await session.execute(
                text("DELETE FROM app.camera_motion_settings WHERE NOT (camera_id = ANY(:keep))"),
                {"keep": list(keep)},
            )
            return int(gone.rowcount)  # type: ignore[attr-defined]


class ZoneStore(Protocol):
    async def list(
        self, ctx: SessionContext, camera_id: str, view_id: str | None = None
    ) -> list[CameraZone]: ...

    async def create(
        self,
        ctx: SessionContext,
        camera_id: str,
        view_id: str,
        name: str,
        kind: ZoneKind,
        points: Sequence[Sequence[float]],
        rule: WatchRule | IgnoreRule,
    ) -> CameraZone: ...

    async def update(
        self,
        ctx: SessionContext,
        zone_id: str,
        *,
        name: str | None = None,
        points: Sequence[Sequence[float]] | None = None,
        rule: WatchRule | IgnoreRule | None = None,
    ) -> CameraZone | None: ...

    async def delete(self, ctx: SessionContext, zone_id: str) -> bool: ...


def zone_name(raw: str) -> str:
    name = clean_name(raw)
    if not name:
        raise ZoneError("a zone needs a name")
    return name


def zone_points(points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
    try:
        return check_polygon(points)
    except (ValueError, TypeError) as exc:
        raise ZoneError(str(exc)) from None


_ZONE_COLUMNS = "id::text AS id, camera_id, view_id::text AS view_id, name, kind, points, rule"


class ZoneRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def list(
        self, ctx: SessionContext, camera_id: str, view_id: str | None = None
    ) -> list[CameraZone]:
        vid = _uuid(view_id)
        if view_id is not None and vid is None:
            return []
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(
                    f"SELECT {_ZONE_COLUMNS} FROM app.camera_zones WHERE camera_id = :cid"
                    " AND (CAST(:vid AS uuid) IS NULL OR view_id = CAST(:vid AS uuid))"
                    " ORDER BY kind DESC, name"
                ),
                {"cid": camera_id, "vid": vid},
            )
            return [_zone(r) for r in rows]

    async def create(
        self,
        ctx: SessionContext,
        camera_id: str,
        view_id: str,
        name: str,
        kind: ZoneKind,
        points: Sequence[Sequence[float]],
        rule: WatchRule | IgnoreRule,
    ) -> CameraZone:
        name = zone_name(name)
        clean = zone_points(points)
        vid = _uuid(view_id)
        if vid is None:
            raise ZoneError("no such view")
        try:
            async with scoped_session(self._maker, ctx) as session:
                # The view must be this camera's: a zone on another camera's view would be
                # live while the wrong camera sat there.
                owner = (
                    await session.execute(
                        text("SELECT camera_id FROM app.camera_views WHERE id = :vid"),
                        {"vid": vid},
                    )
                ).scalar_one_or_none()
                if owner != camera_id:
                    raise ZoneError("no such view")
                count = (
                    await session.execute(
                        text("SELECT count(*) FROM app.camera_zones WHERE view_id = :vid"),
                        {"vid": vid},
                    )
                ).scalar_one()
                if count >= MAX_ZONES_PER_VIEW:
                    raise ZoneError(f"a view keeps at most {MAX_ZONES_PER_VIEW} zones")
                row = (
                    await session.execute(
                        text(
                            "INSERT INTO app.camera_zones"
                            " (camera_id, view_id, name, kind, points, rule)"
                            " VALUES (:cid, :vid, :name, :kind, CAST(:pts AS jsonb),"
                            " CAST(:rule AS jsonb))"
                            f" RETURNING {_ZONE_COLUMNS}"
                        ),
                        {
                            "cid": camera_id,
                            "vid": vid,
                            "name": name,
                            "kind": kind,
                            "pts": json.dumps(clean),
                            "rule": rule.model_dump_json(),
                        },
                    )
                ).one()
                return _zone(row)
        except IntegrityError:
            raise ZoneError(f"this view already has a zone called {name!r}") from None

    async def update(
        self,
        ctx: SessionContext,
        zone_id: str,
        *,
        name: str | None = None,
        points: Sequence[Sequence[float]] | None = None,
        rule: WatchRule | IgnoreRule | None = None,
    ) -> CameraZone | None:
        zid = _uuid(zone_id)
        if zid is None:
            return None
        clean_name_ = zone_name(name) if name is not None else None
        clean_points = zone_points(points) if points is not None else None
        try:
            async with scoped_session(self._maker, ctx) as session:
                found = (
                    await session.execute(
                        text("SELECT kind FROM app.camera_zones WHERE id = :id FOR UPDATE"),
                        {"id": zid},
                    )
                ).scalar_one_or_none()
                if found is None:
                    return None
                if rule is not None and isinstance(rule, WatchRule) != (found == "watch"):
                    raise ZoneError(f"a {found} zone takes a {found} rule")
                row = (
                    await session.execute(
                        text(
                            "UPDATE app.camera_zones SET"
                            " name = coalesce(:name, name),"
                            " points = coalesce(CAST(:pts AS jsonb), points),"
                            " rule = coalesce(CAST(:rule AS jsonb), rule),"
                            " updated_at = now()"
                            f" WHERE id = :id RETURNING {_ZONE_COLUMNS}"
                        ),
                        {
                            "id": zid,
                            "name": clean_name_,
                            "pts": json.dumps(clean_points) if clean_points else None,
                            "rule": rule.model_dump_json() if rule is not None else None,
                        },
                    )
                ).one()
                return _zone(row)
        except IntegrityError:
            raise ZoneError(f"this view already has a zone called {clean_name_!r}") from None

    async def delete(self, ctx: SessionContext, zone_id: str) -> bool:
        zid = _uuid(zone_id)
        if zid is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            gone = await session.execute(
                text("DELETE FROM app.camera_zones WHERE id = :id"), {"id": zid}
            )
            return bool(gone.rowcount)  # type: ignore[attr-defined]


@dataclass(frozen=True)
class NewEvent:
    camera_id: str
    camera_name: str
    source: str
    outcome: str
    reason: str = ""
    zone_id: str | None = None
    zone_name: str | None = None
    classes: tuple[str, ...] = ()
    confidence: float | None = None
    box: Box | None = None
    quiet: bool = False
    image_id: str | None = None
    alert_state: str | None = None


@dataclass(frozen=True)
class MotionEvent:
    id: str
    camera_id: str
    camera_name: str
    source: str
    outcome: str
    reason: str
    zone_id: str | None
    zone_name: str | None
    classes: tuple[str, ...]
    confidence: float | None
    box: dict[str, float] | None
    quiet: bool
    image_id: str | None
    alert_state: str | None
    alert_session_id: str | None
    jerv_said: str
    created_at: datetime


@dataclass(frozen=True)
class DayCount:
    day: str
    outcome: str
    reason: str
    count: int


class MotionEventStore(Protocol):
    async def record(self, ctx: SessionContext, event: NewEvent) -> MotionEvent: ...

    async def get(self, ctx: SessionContext, event_id: str) -> MotionEvent | None: ...

    async def list(
        self,
        ctx: SessionContext,
        *,
        camera_id: str | None = None,
        outcome: str | None = None,
        before: datetime | None = None,
        before_id: str | None = None,
        limit: int = 50,
        since: datetime | None = None,
        outcomes: Sequence[str] | None = None,
    ) -> list[MotionEvent]: ...

    async def daily_counts(
        self, ctx: SessionContext, *, tz: str, since: datetime, camera_id: str | None = None
    ) -> list[DayCount]: ...

    async def woken_since(self, ctx: SessionContext, camera_id: str, since: datetime) -> int: ...

    async def last_alerts(
        self, ctx: SessionContext, camera_id: str, since: datetime
    ) -> dict[str, datetime]: ...

    async def claim_wake(self, ctx: SessionContext, *, now: datetime) -> MotionEvent | None: ...

    async def reap_wakes(
        self,
        ctx: SessionContext,
        *,
        now: datetime,
        running_for_s: float,
        skip: Collection[str] = (),
    ) -> list[MotionEvent]: ...

    async def finish_alert(
        self,
        ctx: SessionContext,
        event_id: str,
        *,
        state: str,
        session_id: str | None = None,
        said: str = "",
    ) -> None: ...

    async def clear_today(self, ctx: SessionContext, camera_id: str, since: datetime) -> int: ...


_EVENT_COLUMNS = """
    id::text AS id, camera_id, camera_name, source, outcome, reason,
    zone_id::text AS zone_id, zone_name, classes, confidence, box, quiet,
    image_id::text AS image_id, alert_state, alert_session_id::text AS alert_session_id,
    jerv_said, created_at
"""


def _event(row: Any) -> MotionEvent:
    return MotionEvent(
        id=row.id,
        camera_id=row.camera_id,
        camera_name=row.camera_name,
        source=row.source,
        outcome=row.outcome,
        reason=row.reason,
        zone_id=row.zone_id,
        zone_name=row.zone_name,
        classes=tuple(row.classes or ()),
        confidence=None if row.confidence is None else float(row.confidence),
        box=_json(row.box),
        quiet=row.quiet,
        image_id=row.image_id,
        alert_state=row.alert_state,
        alert_session_id=row.alert_session_id,
        jerv_said=row.jerv_said,
        created_at=row.created_at,
    )


class MotionEventRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def record(self, ctx: SessionContext, event: NewEvent) -> MotionEvent:
        box = event.box
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        # Every value cast: in INSERT ... SELECT a bare parameter would be
                        # typed text and refused by the real and boolean columns.
                        "INSERT INTO app.camera_motion_events (camera_id, camera_name, source,"
                        " outcome, reason, zone_id, zone_name, classes, confidence, box, quiet,"
                        " image_id, alert_state)"
                        " SELECT CAST(:cid AS text), CAST(:cname AS text), CAST(:source AS text),"
                        " CAST(:outcome AS text), CAST(:reason AS text),"
                        " (SELECT z.id FROM app.camera_zones z WHERE z.id = CAST(:zid AS uuid)),"
                        " CAST(:zname AS text), CAST(:classes AS text[]), CAST(:conf AS real),"
                        " CAST(:box AS jsonb), CAST(:quiet AS boolean),"
                        " (SELECT g.id FROM app.generated_images g"
                        "  WHERE g.id = CAST(:img AS uuid)), CAST(:state AS text)"
                        f" RETURNING {_EVENT_COLUMNS}"
                    ),
                    {
                        "cid": event.camera_id,
                        "cname": event.camera_name,
                        "source": event.source,
                        "outcome": event.outcome,
                        "reason": event.reason,
                        "zid": _uuid(event.zone_id),
                        "zname": event.zone_name,
                        "classes": list(event.classes),
                        "conf": event.confidence,
                        "box": json.dumps({"x": box.x, "y": box.y, "w": box.w, "h": box.h})
                        if box is not None
                        else None,
                        "quiet": event.quiet,
                        "img": _uuid(event.image_id),
                        "state": event.alert_state,
                    },
                )
            ).one()
            return _event(row)

    async def get(self, ctx: SessionContext, event_id: str) -> MotionEvent | None:
        eid = _uuid(event_id)
        if eid is None:
            return None
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(f"SELECT {_EVENT_COLUMNS} FROM app.camera_motion_events WHERE id = :id"),
                    {"id": eid},
                )
            ).one_or_none()
            return _event(row) if row is not None else None

    async def list(
        self,
        ctx: SessionContext,
        *,
        camera_id: str | None = None,
        outcome: str | None = None,
        before: datetime | None = None,
        before_id: str | None = None,
        limit: int = 50,
        since: datetime | None = None,
        outcomes: Sequence[str] | None = None,
    ) -> list[MotionEvent]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(
                    f"SELECT {_EVENT_COLUMNS} FROM app.camera_motion_events"
                    " WHERE (CAST(:cid AS text) IS NULL OR camera_id = :cid)"
                    " AND (CAST(:outcome AS text) IS NULL OR outcome = :outcome)"
                    " AND (CAST(:outcomes AS text[]) IS NULL"
                    "  OR outcome = ANY(CAST(:outcomes AS text[])))"
                    " AND (CAST(:since AS timestamptz) IS NULL"
                    "  OR created_at >= CAST(:since AS timestamptz))"
                    + _CURSOR
                    + " ORDER BY created_at DESC, id DESC LIMIT :limit"
                ),
                {
                    "cid": camera_id,
                    "outcome": outcome,
                    "outcomes": list(outcomes) if outcomes is not None else None,
                    "before": before,
                    "before_id": _uuid(before_id),
                    "since": since,
                    "limit": max(1, min(MAX_PAGE, limit)),
                },
            )
            return [_event(r) for r in rows]

    async def daily_counts(
        self, ctx: SessionContext, *, tz: str, since: datetime, camera_id: str | None = None
    ) -> list[DayCount]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(
                    "SELECT to_char(created_at AT TIME ZONE CAST(:tz AS text), 'YYYY-MM-DD')"
                    " AS day,"
                    " outcome, reason, count(*) AS n FROM app.camera_motion_events"
                    " WHERE created_at >= :since"
                    " AND (CAST(:cid AS text) IS NULL OR camera_id = :cid)"
                    " GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
                ),
                {"tz": tz, "since": since, "cid": camera_id},
            )
            return [DayCount(r.day, r.outcome, r.reason, int(r.n)) for r in rows]

    async def woken_since(self, ctx: SessionContext, camera_id: str, since: datetime) -> int:
        async with scoped_session(self._maker, ctx) as session:
            return int(
                (
                    await session.execute(
                        text(
                            "SELECT count(*) FROM app.camera_motion_events"
                            " WHERE camera_id = :cid AND outcome = 'wake'"
                            " AND created_at >= :since"
                        ),
                        {"cid": camera_id, "since": since},
                    )
                ).scalar_one()
            )

    async def last_alerts(
        self, ctx: SessionContext, camera_id: str, since: datetime
    ) -> dict[str, datetime]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(
                    "SELECT zone_id::text AS zone_id, max(created_at) AS at"
                    " FROM app.camera_motion_events"
                    " WHERE camera_id = :cid AND outcome IN ('notify', 'wake')"
                    " AND zone_id IS NOT NULL AND created_at >= :since GROUP BY zone_id"
                ),
                {"cid": camera_id, "since": since},
            )
            return {r.zone_id: r.at for r in rows}

    async def claim_wake(self, ctx: SessionContext, *, now: datetime) -> MotionEvent | None:
        """The oldest wake still worth a turn, marked running from `now`. One at a time: they
        all run in the one Camera alerts chat. One too old is `reap_wakes`' to close."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "UPDATE app.camera_motion_events SET alert_state = 'running',"
                        " alert_claimed_at = CAST(:now AS timestamptz)"
                        " WHERE id = (SELECT id FROM app.camera_motion_events"
                        "  WHERE alert_state = 'pending'"
                        "  AND created_at >= CAST(:now AS timestamptz)"
                        "   - make_interval(secs => :ttl)"
                        "  ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)"
                        f" RETURNING {_EVENT_COLUMNS}"
                    ),
                    {"now": now, "ttl": WAKE_EXPIRES_S},
                )
            ).one_or_none()
            return _event(row) if row is not None else None

    async def reap_wakes(
        self,
        ctx: SessionContext,
        *,
        now: datetime,
        running_for_s: float,
        skip: Collection[str] = (),
    ) -> list[MotionEvent]:
        """Close the wakes no turn will answer, and return those whose plain line the owner
        is still owed: a wake that waited past `WAKE_EXPIRES_S` is expired (owed unless it
        fell in quiet hours), and one claimed more than `running_for_s` ago and not in
        `skip` (the turns this process holds) was left by a box that went down mid-turn,
        and is failed (owed)."""
        async with scoped_session(self._maker, ctx) as session:
            expired = (
                await session.execute(
                    text(
                        "UPDATE app.camera_motion_events SET alert_state = 'expired'"
                        " WHERE alert_state = 'pending'"
                        " AND created_at < CAST(:now AS timestamptz) - make_interval(secs => :ttl)"
                        f" RETURNING {_EVENT_COLUMNS}"
                    ),
                    {"now": now, "ttl": WAKE_EXPIRES_S},
                )
            ).all()
            crashed = (
                await session.execute(
                    text(
                        "UPDATE app.camera_motion_events SET alert_state = 'failed'"
                        " WHERE alert_state = 'running'"
                        " AND NOT (id = ANY(CAST(:skip AS uuid[])))"
                        " AND COALESCE(alert_claimed_at, created_at)"
                        "  < CAST(:now AS timestamptz) - make_interval(secs => :running)"
                        f" RETURNING {_EVENT_COLUMNS}"
                    ),
                    {
                        "now": now,
                        "running": running_for_s,
                        "skip": [u for u in (_uuid(i) for i in skip) if u is not None],
                    },
                )
            ).all()
        owed = [_event(r) for r in expired if not r.quiet] + [_event(r) for r in crashed]
        return sorted(owed, key=lambda e: e.created_at)

    async def finish_alert(
        self,
        ctx: SessionContext,
        event_id: str,
        *,
        state: str,
        session_id: str | None = None,
        said: str = "",
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.camera_motion_events SET alert_state = :state,"
                    " alert_session_id = (SELECT s.id FROM app.agent_sessions s"
                    "  WHERE s.id = CAST(:sid AS uuid)),"
                    " jerv_said = :said WHERE id = CAST(:id AS uuid)"
                ),
                {
                    "id": _uuid(event_id),
                    "state": state,
                    "sid": _uuid(session_id),
                    "said": said[:MAX_SAID_CHARS],
                },
            )

    async def clear_today(self, ctx: SessionContext, camera_id: str, since: datetime) -> int:
        async with scoped_session(self._maker, ctx) as session:
            gone = await session.execute(
                text(
                    "DELETE FROM app.camera_motion_events"
                    " WHERE camera_id = :cid AND created_at >= :since"
                    " AND alert_state IS DISTINCT FROM 'running'"
                ),
                {"cid": camera_id, "since": since},
            )
            return int(gone.rowcount)  # type: ignore[attr-defined]


# A (created_at, id) cursor: rows that share an instant are never split across two pages.
# A cursor with no id falls back to the time alone.
_CURSOR = (
    " AND (CAST(:before AS timestamptz) IS NULL"
    " OR created_at < CAST(:before AS timestamptz)"
    " OR (CAST(:before_id AS uuid) IS NOT NULL AND created_at = CAST(:before AS timestamptz)"
    "     AND id < CAST(:before_id AS uuid)))"
)
