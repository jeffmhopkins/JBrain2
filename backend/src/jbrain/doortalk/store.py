"""Door talks on disk: one `app.door_talks` row per conversation (migration 0364,
DOOR_TALK_PLAN.md §8). Every call runs on the caller's RLS-scoped session: the table is the
owner's alone."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.doortalk.persona import Line

StartedBy = Literal["owner", "motion", "sound"]


@dataclass(frozen=True)
class DoorTalk:
    id: str
    camera_id: str
    camera_name: str
    event_id: str | None
    started_by: str
    state: str
    end_reason: str
    lines: list[dict[str, Any]]
    summary: str
    taken_over: bool
    audio_sha256: str | None
    audio_s: float | None
    created_at: datetime
    ended_at: datetime | None


_COLUMNS = """
    id::text AS id, camera_id, camera_name, event_id::text AS event_id, started_by, state,
    end_reason, lines, summary, taken_over, audio_sha256, audio_s, created_at, ended_at
"""


def _row(r: Any) -> DoorTalk:
    lines = r.lines if isinstance(r.lines, list) else []
    return DoorTalk(
        id=r.id,
        camera_id=r.camera_id,
        camera_name=r.camera_name,
        event_id=r.event_id,
        started_by=r.started_by,
        state=r.state,
        end_reason=r.end_reason,
        lines=[x for x in lines if isinstance(x, dict)],
        summary=r.summary,
        taken_over=r.taken_over,
        audio_sha256=r.audio_sha256,
        audio_s=r.audio_s,
        created_at=r.created_at,
        ended_at=r.ended_at,
    )


def _lines(lines: list[Line]) -> str:
    return json.dumps([{"who": x.who, "text": x.text} for x in lines])


class DoorTalkRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def create(
        self,
        ctx: SessionContext,
        *,
        camera_id: str,
        camera_name: str,
        started_by: StartedBy,
        event_id: str | None = None,
    ) -> DoorTalk:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "INSERT INTO app.door_talks (camera_id, camera_name, started_by, event_id)"
                        " VALUES (:cid, :name, :by, CAST(:event AS uuid)) RETURNING " + _COLUMNS
                    ),
                    {"cid": camera_id, "name": camera_name, "by": started_by, "event": event_id},
                )
            ).one()
        return _row(row)

    async def save_lines(
        self, ctx: SessionContext, talk_id: str, lines: list[Line], *, taken_over: bool
    ) -> None:
        """The conversation so far, written as it goes, so a crash keeps what was said."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.door_talks SET lines = CAST(:lines AS jsonb),"
                    " taken_over = :over WHERE id = CAST(:id AS uuid)"
                ),
                {"id": talk_id, "lines": _lines(lines), "over": taken_over},
            )

    async def finish(
        self,
        ctx: SessionContext,
        talk_id: str,
        *,
        lines: list[Line],
        reason: str,
        summary: str,
        taken_over: bool,
        audio_sha256: str | None,
        audio_s: float | None,
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.door_talks SET state = 'ended', ended_at = now(),"
                    " lines = CAST(:lines AS jsonb), end_reason = :reason, summary = :summary,"
                    " taken_over = :over, audio_sha256 = :sha, audio_s = :secs"
                    " WHERE id = CAST(:id AS uuid)"
                ),
                {
                    "id": talk_id,
                    "lines": _lines(lines),
                    "reason": reason[:40],
                    "summary": summary[:500],
                    "over": taken_over,
                    "sha": audio_sha256,
                    "secs": audio_s,
                },
            )

    async def get(self, ctx: SessionContext, talk_id: str) -> DoorTalk | None:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(f"SELECT {_COLUMNS} FROM app.door_talks WHERE id = CAST(:id AS uuid)"),
                    {"id": talk_id},
                )
            ).one_or_none()
        return _row(row) if row is not None else None

    async def recent(
        self, ctx: SessionContext, *, camera_id: str | None = None, limit: int = 20
    ) -> list[DoorTalk]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM app.door_talks"
                        " WHERE CAST(:cid AS text) IS NULL OR camera_id = :cid"
                        " ORDER BY created_at DESC LIMIT :limit"
                    ),
                    {"cid": camera_id, "limit": max(1, min(100, limit))},
                )
            ).all()
        return [_row(r) for r in rows]

    async def end_stale(self, ctx: SessionContext) -> int:
        """Conversations a restart left live: nothing is talking any more, so they end."""
        async with scoped_session(self._maker, ctx) as session:
            done = await session.execute(
                text(
                    "UPDATE app.door_talks SET state = 'ended', ended_at = now(),"
                    " end_reason = 'restarted' WHERE state = 'live'"
                )
            )
        return int(done.rowcount)  # type: ignore[attr-defined]
