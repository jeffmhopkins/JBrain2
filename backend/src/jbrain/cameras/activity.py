"""The camera activity log: every look and move, and who made it (`app.camera_activity`).

Written by jerv's tools and by the PWA's camera routes, so the owner can see what the
cameras were turned to and what was seen, by jerv in a chat, by a scheduled task, or by
himself. A jerv call names its chat; the repo works out at insert whether that chat is a
scheduled task's run (and which task), so the tools need not know.

Writing the log never fails the look or move it records: the caller logs and carries on.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

# "cast" is a camera's live picture put on a TV (W3d/W3e), whoever put it there.
Kind = Literal["look", "move", "cast"]
# "motion" is the box itself, sending a camera back to its watch view (W3b); "follow" is a
# camera following what it sees and coming back (W3h, `cameras.follow`).
Actor = Literal["jerv", "task", "owner", "motion", "follow"]
MAX_DETAIL_CHARS = 500
MAX_PAGE = 200


@dataclass(frozen=True)
class ActivityEntry:
    camera_id: str
    camera_name: str
    kind: Kind
    actor: Actor
    action: str = ""
    session_id: str | None = None
    from_pan: float | None = None
    from_tilt: float | None = None
    to_pan: float | None = None
    to_tilt: float | None = None
    view_name: str | None = None
    image_id: str | None = None
    ok: bool = True
    detail: str = ""


@dataclass(frozen=True)
class ActivityRow:
    id: str
    camera_id: str
    camera_name: str
    kind: str
    action: str
    actor: str
    session_id: str | None
    session_title: str | None
    task_id: str | None
    task_name: str | None
    from_pan: float | None
    from_tilt: float | None
    to_pan: float | None
    to_tilt: float | None
    view_name: str | None
    image_id: str | None
    ok: bool
    detail: str
    created_at: datetime


class ActivityLog(Protocol):
    async def record(self, ctx: SessionContext, entry: ActivityEntry) -> str: ...

    async def list(
        self,
        ctx: SessionContext,
        *,
        camera_id: str | None = None,
        before: datetime | None = None,
        before_id: str | None = None,
        kind: Kind | None = None,
        limit: int = 50,
    ) -> list[ActivityRow]: ...


def _uuid(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def _float(value: Any) -> float | None:
    return None if value is None else float(value)


# The chat is joined rather than trusted: one the caller cannot see (or that is gone) is
# stored as no chat, and a task run's chat is stamped 'task' with the run's task.
_INSERT = """
    INSERT INTO app.camera_activity (
        camera_id, camera_name, kind, action, actor, session_id, task_id,
        from_pan, from_tilt, to_pan, to_tilt, view_name, image_id, ok, detail
    )
    SELECT CAST(:camera_id AS text), CAST(:camera_name AS text), CAST(:kind AS text),
           CAST(:action AS text),
           CASE WHEN CAST(:actor AS text) = 'jerv' AND s.origin = 'task' THEN 'task'
                ELSE CAST(:actor AS text) END,
           s.id,
           (SELECT r.task_id FROM app.task_runs r WHERE r.session_id = s.id
            ORDER BY r.started_at DESC LIMIT 1),
           CAST(:from_pan AS real), CAST(:from_tilt AS real),
           CAST(:to_pan AS real), CAST(:to_tilt AS real), CAST(:view_name AS text),
           (SELECT g.id FROM app.generated_images g WHERE g.id = CAST(:image_id AS uuid)),
           CAST(:ok AS boolean), CAST(:detail AS text)
    FROM (SELECT 1) AS one
    LEFT JOIN app.agent_sessions s ON s.id = CAST(:session_id AS uuid)
    RETURNING id::text
"""

_SELECT = """
    SELECT a.id::text AS id, a.camera_id, a.camera_name, a.kind, a.action, a.actor,
           a.session_id::text AS session_id, s.title AS session_title,
           a.task_id::text AS task_id, t.name AS task_name,
           a.from_pan, a.from_tilt, a.to_pan, a.to_tilt, a.view_name,
           a.image_id::text AS image_id, a.ok, a.detail, a.created_at
    FROM app.camera_activity a
    LEFT JOIN app.agent_sessions s ON s.id = a.session_id
    LEFT JOIN app.tasks t ON t.id = a.task_id
    WHERE (CAST(:camera_id AS text) IS NULL OR a.camera_id = :camera_id)
      AND (CAST(:kind AS text) IS NULL OR a.kind = :kind)
      AND (CAST(:before AS timestamptz) IS NULL
           OR a.created_at < CAST(:before AS timestamptz)
           OR (CAST(:before_id AS uuid) IS NOT NULL
               AND a.created_at = CAST(:before AS timestamptz)
               AND a.id < CAST(:before_id AS uuid)))
    ORDER BY a.created_at DESC, a.id DESC
    LIMIT :limit
"""


class CameraActivityRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def record(self, ctx: SessionContext, entry: ActivityEntry) -> str:
        async with scoped_session(self._maker, ctx) as session:
            made = await session.execute(
                text(_INSERT),
                {
                    "camera_id": entry.camera_id,
                    "camera_name": entry.camera_name,
                    "kind": entry.kind,
                    "action": entry.action,
                    "actor": entry.actor,
                    "session_id": _uuid(entry.session_id),
                    "from_pan": entry.from_pan,
                    "from_tilt": entry.from_tilt,
                    "to_pan": entry.to_pan,
                    "to_tilt": entry.to_tilt,
                    "view_name": entry.view_name,
                    "image_id": _uuid(entry.image_id),
                    "ok": entry.ok,
                    "detail": entry.detail[:MAX_DETAIL_CHARS],
                },
            )
            return str(made.scalar_one())

    async def list(
        self,
        ctx: SessionContext,
        *,
        camera_id: str | None = None,
        before: datetime | None = None,
        before_id: str | None = None,
        kind: Kind | None = None,
        limit: int = 50,
    ) -> list[ActivityRow]:
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(_SELECT),
                {
                    "camera_id": camera_id,
                    "before": before,
                    "before_id": _uuid(before_id),
                    "kind": kind,
                    "limit": max(1, min(MAX_PAGE, limit)),
                },
            )
            return [
                ActivityRow(
                    id=r.id,
                    camera_id=r.camera_id,
                    camera_name=r.camera_name,
                    kind=r.kind,
                    action=r.action,
                    actor=r.actor,
                    session_id=r.session_id,
                    session_title=r.session_title,
                    task_id=r.task_id,
                    task_name=r.task_name,
                    from_pan=_float(r.from_pan),
                    from_tilt=_float(r.from_tilt),
                    to_pan=_float(r.to_pan),
                    to_tilt=_float(r.to_tilt),
                    view_name=r.view_name,
                    image_id=r.image_id,
                    ok=r.ok,
                    detail=r.detail,
                    created_at=r.created_at,
                )
                for r in rows
            ]
