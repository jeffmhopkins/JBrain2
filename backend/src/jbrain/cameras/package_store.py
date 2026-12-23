"""The package table (owner-only): one row per visit to a camera's door,
and what it left (docs/plans/LAN_CAMERAS_PLAN.md W3g). The engine that moves a row along is
`cameras.packages`; jerv's look at a row is `agent.camera_alerts`."""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.cameras.motion_rules import Box
from jbrain.db.session import SessionContext, scoped_session

PackageState = Literal["visit", "pending", "running", "left", "taken", "none", "skipped", "failed"]
# The states still moving: a visit under way, jerv's look, and a package still out.
OPEN_STATES: tuple[PackageState, ...] = ("visit", "pending", "running", "left")
MAX_PAGE = 200
MAX_SAID_CHARS = 1000
# A look waits this long for jerv's turn: hours, not a wake's ten minutes, because a box left
# at the door is still there after jmolt's night or a busy box, and a stale look is still
# worth one. Past it the owner hears the plain line (`camera_alerts`), never nothing.
CHECK_EXPIRES_S = 3 * 3600


def _uuid(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


@dataclass(frozen=True)
class CameraPackage:
    id: str
    camera_id: str
    camera_name: str
    view_id: str | None
    state: str
    reason: str
    before_image_id: str | None
    after_image_id: str | None
    box: dict[str, float] | None
    started_at: datetime
    last_seen_at: datetime
    checked_at: datetime | None
    told_at: datetime | None
    reminded_at: datetime | None
    looked_at: datetime | None
    closed_at: datetime | None
    alert_session_id: str | None
    jerv_said: str
    created_at: datetime


_COLUMNS = """
    id::text AS id, camera_id, camera_name, view_id::text AS view_id, state, reason,
    before_image_id::text AS before_image_id, after_image_id::text AS after_image_id, box,
    started_at, last_seen_at, checked_at, told_at, reminded_at, looked_at, closed_at,
    alert_session_id::text AS alert_session_id, jerv_said, created_at
"""


def _row(row: Any) -> CameraPackage:
    box = row.box
    return CameraPackage(
        id=row.id,
        camera_id=row.camera_id,
        camera_name=row.camera_name,
        view_id=row.view_id,
        state=row.state,
        reason=row.reason,
        before_image_id=row.before_image_id,
        after_image_id=row.after_image_id,
        box=json.loads(box) if isinstance(box, str) else box,
        started_at=row.started_at,
        last_seen_at=row.last_seen_at,
        checked_at=row.checked_at,
        told_at=row.told_at,
        reminded_at=row.reminded_at,
        looked_at=row.looked_at,
        closed_at=row.closed_at,
        alert_session_id=row.alert_session_id,
        jerv_said=row.jerv_said,
        created_at=row.created_at,
    )


def box_json(box: Box | None) -> str | None:
    return json.dumps({"x": box.x, "y": box.y, "w": box.w, "h": box.h}) if box else None


class PackageStore(Protocol):
    async def open_visit(
        self,
        ctx: SessionContext,
        *,
        camera_id: str,
        camera_name: str,
        view_id: str | None,
        before_image_id: str | None,
        now: datetime,
        state: PackageState = "visit",
        reason: str = "",
    ) -> CameraPackage | None: ...

    async def visit_of(self, ctx: SessionContext, camera_id: str) -> CameraPackage | None: ...

    async def seen(self, ctx: SessionContext, package_id: str, now: datetime) -> None: ...

    async def open_rows(self, ctx: SessionContext) -> list[CameraPackage]: ...

    async def update(
        self,
        ctx: SessionContext,
        package_id: str,
        *,
        state: PackageState | None = None,
        reason: str | None = None,
        after_image_id: str | None = None,
        box: Box | None = None,
        checked_at: datetime | None = None,
        reminded_at: datetime | None = None,
        looked_at: datetime | None = None,
        closed_at: datetime | None = None,
    ) -> None: ...

    async def claim_check(self, ctx: SessionContext, *, now: datetime) -> CameraPackage | None: ...

    async def reap_checks(
        self,
        ctx: SessionContext,
        *,
        now: datetime,
        running_for_s: float,
        skip: Collection[str] = (),
    ) -> list[CameraPackage]: ...

    async def finish_check(
        self,
        ctx: SessionContext,
        package_id: str,
        *,
        state: PackageState,
        session_id: str | None,
        said: str,
        told_at: datetime | None,
    ) -> None: ...

    async def get(self, ctx: SessionContext, package_id: str) -> CameraPackage | None: ...

    async def list(
        self, ctx: SessionContext, *, camera_id: str | None = None, limit: int = 50
    ) -> list[CameraPackage]: ...


class PackageRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def open_visit(
        self,
        ctx: SessionContext,
        *,
        camera_id: str,
        camera_name: str,
        view_id: str | None,
        before_image_id: str | None,
        now: datetime,
        state: PackageState = "visit",
        reason: str = "",
    ) -> CameraPackage | None:
        """A new row from `now`; None when the camera already has a visit open (the unique
        index decides, so two sightings at once open one)."""
        try:
            async with scoped_session(self._maker, ctx) as session:
                row = (
                    await session.execute(
                        text(
                            "INSERT INTO app.camera_packages (camera_id, camera_name, view_id,"
                            " state, reason, before_image_id, started_at, last_seen_at)"
                            " SELECT CAST(:cid AS text), CAST(:cname AS text),"
                            " (SELECT v.id FROM app.camera_views v"
                            "  WHERE v.id = CAST(:vid AS uuid)),"
                            " CAST(:state AS text), CAST(:reason AS text),"
                            " (SELECT g.id FROM app.generated_images g"
                            "  WHERE g.id = CAST(:img AS uuid)),"
                            " CAST(:now AS timestamptz), CAST(:now AS timestamptz)"
                            f" RETURNING {_COLUMNS}"
                        ),
                        {
                            "cid": camera_id,
                            "cname": camera_name,
                            "vid": _uuid(view_id),
                            "state": state,
                            "reason": reason,
                            "img": _uuid(before_image_id),
                            "now": now,
                        },
                    )
                ).one()
                return _row(row)
        except IntegrityError as exc:
            if "camera_packages_one_visit_idx" in str(exc):
                return None
            raise

    async def visit_of(self, ctx: SessionContext, camera_id: str) -> CameraPackage | None:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM app.camera_packages"
                        " WHERE camera_id = :cid AND state = 'visit'"
                    ),
                    {"cid": camera_id},
                )
            ).one_or_none()
            return _row(row) if row is not None else None

    async def seen(self, ctx: SessionContext, package_id: str, now: datetime) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.camera_packages SET last_seen_at = GREATEST(last_seen_at,"
                    " CAST(:now AS timestamptz)), updated_at = now()"
                    " WHERE id = CAST(:id AS uuid) AND state = 'visit'"
                ),
                {"id": _uuid(package_id), "now": now},
            )

    async def open_rows(self, ctx: SessionContext) -> list[CameraPackage]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM app.camera_packages"
                    " WHERE state IN ('visit', 'left') AND closed_at IS NULL ORDER BY created_at"
                )
            )
            return [_row(r) for r in rows]

    async def update(
        self,
        ctx: SessionContext,
        package_id: str,
        *,
        state: PackageState | None = None,
        reason: str | None = None,
        after_image_id: str | None = None,
        box: Box | None = None,
        checked_at: datetime | None = None,
        reminded_at: datetime | None = None,
        looked_at: datetime | None = None,
        closed_at: datetime | None = None,
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.camera_packages SET"
                    " state = coalesce(CAST(:state AS text), state),"
                    " reason = coalesce(CAST(:reason AS text), reason),"
                    " after_image_id = coalesce((SELECT g.id FROM app.generated_images g"
                    "  WHERE g.id = CAST(:img AS uuid)), after_image_id),"
                    " box = coalesce(CAST(:box AS jsonb), box),"
                    " checked_at = coalesce(CAST(:checked AS timestamptz), checked_at),"
                    " reminded_at = coalesce(CAST(:reminded AS timestamptz), reminded_at),"
                    " looked_at = coalesce(CAST(:looked AS timestamptz), looked_at),"
                    " closed_at = coalesce(CAST(:closed AS timestamptz), closed_at),"
                    " updated_at = now()"
                    " WHERE id = CAST(:id AS uuid)"
                ),
                {
                    "id": _uuid(package_id),
                    "state": state,
                    "reason": reason,
                    "img": _uuid(after_image_id),
                    "box": box_json(box),
                    "checked": checked_at,
                    "reminded": reminded_at,
                    "looked": looked_at,
                    "closed": closed_at,
                },
            )

    async def claim_check(self, ctx: SessionContext, *, now: datetime) -> CameraPackage | None:
        """The oldest look still worth a turn, marked running from `now`."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "UPDATE app.camera_packages SET state = 'running',"
                        " claimed_at = CAST(:now AS timestamptz), updated_at = now()"
                        " WHERE id = (SELECT id FROM app.camera_packages"
                        "  WHERE state = 'pending'"
                        "  AND checked_at >= CAST(:now AS timestamptz)"
                        "   - make_interval(secs => :ttl)"
                        "  ORDER BY checked_at LIMIT 1 FOR UPDATE SKIP LOCKED)"
                        f" RETURNING {_COLUMNS}"
                    ),
                    {"now": now, "ttl": CHECK_EXPIRES_S},
                )
            ).one_or_none()
            return _row(row) if row is not None else None

    async def reap_checks(
        self,
        ctx: SessionContext,
        *,
        now: datetime,
        running_for_s: float,
        skip: Collection[str] = (),
    ) -> list[CameraPackage]:
        """Fail the looks no turn will answer, and return them: one that waited too long
        (`reason` expired, whose caller tells the plain unchecked line) and one a box that
        went down left running (turn_lost)."""
        async with scoped_session(self._maker, ctx) as session:
            gone = await session.execute(
                text(
                    "UPDATE app.camera_packages SET state = 'failed', updated_at = now(),"
                    " reason = CASE WHEN state = 'pending' THEN 'expired' ELSE 'turn_lost' END"
                    " WHERE (state = 'pending' AND checked_at"
                    "   < CAST(:now AS timestamptz) - make_interval(secs => :ttl))"
                    " OR (state = 'running' AND NOT (id = ANY(CAST(:skip AS uuid[])))"
                    "   AND COALESCE(claimed_at, checked_at, created_at)"
                    "   < CAST(:now AS timestamptz) - make_interval(secs => :running))"
                    f" RETURNING {_COLUMNS}"
                ),
                {
                    "now": now,
                    "ttl": CHECK_EXPIRES_S,
                    "running": running_for_s,
                    "skip": [u for u in (_uuid(i) for i in skip) if u is not None],
                },
            )
            return [_row(r) for r in gone]

    async def finish_check(
        self,
        ctx: SessionContext,
        package_id: str,
        *,
        state: PackageState,
        session_id: str | None,
        said: str,
        told_at: datetime | None,
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.camera_packages SET state = :state,"
                    " alert_session_id = (SELECT s.id FROM app.agent_sessions s"
                    "  WHERE s.id = CAST(:sid AS uuid)),"
                    " jerv_said = :said, told_at = CAST(:told AS timestamptz),"
                    " updated_at = now() WHERE id = CAST(:id AS uuid)"
                ),
                {
                    "id": _uuid(package_id),
                    "state": state,
                    "sid": _uuid(session_id),
                    "said": said[:MAX_SAID_CHARS],
                    "told": told_at,
                },
            )

    async def get(self, ctx: SessionContext, package_id: str) -> CameraPackage | None:
        pid = _uuid(package_id)
        if pid is None:
            return None
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(f"SELECT {_COLUMNS} FROM app.camera_packages WHERE id = :id"),
                    {"id": pid},
                )
            ).one_or_none()
            return _row(row) if row is not None else None

    async def list(
        self, ctx: SessionContext, *, camera_id: str | None = None, limit: int = 50
    ) -> list[CameraPackage]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM app.camera_packages"
                    " WHERE (CAST(:cid AS text) IS NULL OR camera_id = :cid)"
                    " ORDER BY created_at DESC, id DESC LIMIT :limit"
                ),
                {"cid": camera_id, "limit": max(1, min(MAX_PAGE, limit))},
            )
            return [_row(r) for r in rows]
