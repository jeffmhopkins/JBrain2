"""Saved camera views: a name and a pan/tilt per camera (`app.camera_views`, owner-only).

A view is where the owner wants a camera to look, by name ("the gate"), so jerv can be told
to look there and the PWA can jump there. One view per camera may be its watch view, the
position motion zones are drawn against; the database holds that to one (a partial unique
index), and marking a new one unmarks the old in the same transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.cameras.config import clean_name
from jbrain.db.session import SessionContext, scoped_session

MAX_VIEWS_PER_CAMERA = 24


class ViewError(ValueError):
    """A view that can't be saved as asked; its text says why."""


@dataclass(frozen=True)
class CameraView:
    id: str
    camera_id: str
    name: str
    pan_pct: float
    tilt_pct: float
    is_watch: bool


class CameraViewStore(Protocol):
    """The view calls the tools and the API make (the SQL repo, or a test fake)."""

    async def list(self, ctx: SessionContext, camera_id: str | None = None) -> list[CameraView]: ...

    async def create(
        self,
        ctx: SessionContext,
        camera_id: str,
        name: str,
        pan_pct: float,
        tilt_pct: float,
        *,
        watch: bool = False,
    ) -> CameraView: ...

    async def update(
        self,
        ctx: SessionContext,
        view_id: str,
        *,
        name: str | None = None,
        pan_pct: float | None = None,
        tilt_pct: float | None = None,
        watch: bool | None = None,
    ) -> CameraView | None: ...

    async def delete(self, ctx: SessionContext, view_id: str) -> bool: ...

    async def forget_cameras(self, ctx: SessionContext, keep: Iterable[str]) -> int: ...


def view_name(raw: str) -> str:
    name = clean_name(raw)
    if not name:
        raise ViewError("a view needs a name")
    return name


def bounded(pct: float) -> float:
    return max(0.0, min(100.0, float(pct)))


def _uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


_COLUMNS = "id::text AS id, camera_id, name, pan_pct, tilt_pct, is_watch"


def _view(row: Any) -> CameraView:
    return CameraView(
        id=row.id,
        camera_id=row.camera_id,
        name=row.name,
        pan_pct=float(row.pan_pct),
        tilt_pct=float(row.tilt_pct),
        is_watch=row.is_watch,
    )


class CameraViewRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def list(self, ctx: SessionContext, camera_id: str | None = None) -> list[CameraView]:
        where = "WHERE camera_id = :cid" if camera_id is not None else ""
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(f"SELECT {_COLUMNS} FROM app.camera_views {where} ORDER BY camera_id, name"),
                {"cid": camera_id} if camera_id is not None else {},
            )
            return [_view(r) for r in rows]

    @staticmethod
    async def _unwatch(session: AsyncSession, camera_id: str, keep: uuid.UUID | None) -> None:
        await session.execute(
            text(
                "UPDATE app.camera_views SET is_watch = false, updated_at = now()"
                " WHERE camera_id = :cid AND is_watch AND id IS DISTINCT FROM :keep"
            ),
            {"cid": camera_id, "keep": keep},
        )

    async def create(
        self,
        ctx: SessionContext,
        camera_id: str,
        name: str,
        pan_pct: float,
        tilt_pct: float,
        *,
        watch: bool = False,
    ) -> CameraView:
        name = view_name(name)
        try:
            async with scoped_session(self._maker, ctx) as session:
                count = (
                    await session.execute(
                        text("SELECT count(*) FROM app.camera_views WHERE camera_id = :cid"),
                        {"cid": camera_id},
                    )
                ).scalar_one()
                if count >= MAX_VIEWS_PER_CAMERA:
                    raise ViewError(f"a camera keeps at most {MAX_VIEWS_PER_CAMERA} views")
                if watch:
                    await self._unwatch(session, camera_id, None)
                row = (
                    await session.execute(
                        text(
                            "INSERT INTO app.camera_views"
                            " (camera_id, name, pan_pct, tilt_pct, is_watch)"
                            " VALUES (:cid, :name, :pan, :tilt, :watch)"
                            f" RETURNING {_COLUMNS}"
                        ),
                        {
                            "cid": camera_id,
                            "name": name,
                            "pan": bounded(pan_pct),
                            "tilt": bounded(tilt_pct),
                            "watch": watch,
                        },
                    )
                ).one()
                return _view(row)
        except IntegrityError as exc:
            raise _conflict(exc, name) from None

    async def update(
        self,
        ctx: SessionContext,
        view_id: str,
        *,
        name: str | None = None,
        pan_pct: float | None = None,
        tilt_pct: float | None = None,
        watch: bool | None = None,
    ) -> CameraView | None:
        vid = _uuid(view_id)
        if vid is None:
            return None
        clean = view_name(name) if name is not None else None
        try:
            async with scoped_session(self._maker, ctx) as session:
                found = (
                    await session.execute(
                        text("SELECT camera_id FROM app.camera_views WHERE id = :id FOR UPDATE"),
                        {"id": vid},
                    )
                ).scalar_one_or_none()
                if found is None:
                    return None
                if watch:
                    await self._unwatch(session, found, vid)
                row = (
                    await session.execute(
                        text(
                            "UPDATE app.camera_views SET"
                            " name = coalesce(:name, name),"
                            " pan_pct = coalesce(:pan, pan_pct),"
                            " tilt_pct = coalesce(:tilt, tilt_pct),"
                            " is_watch = coalesce(:watch, is_watch),"
                            " updated_at = now()"
                            f" WHERE id = :id RETURNING {_COLUMNS}"
                        ),
                        {
                            "id": vid,
                            "name": clean,
                            "pan": None if pan_pct is None else bounded(pan_pct),
                            "tilt": None if tilt_pct is None else bounded(tilt_pct),
                            "watch": watch,
                        },
                    )
                ).one()
                return _view(row)
        except IntegrityError as exc:
            raise _conflict(exc, clean) from None

    async def delete(self, ctx: SessionContext, view_id: str) -> bool:
        vid = _uuid(view_id)
        if vid is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            gone = await session.execute(
                text("DELETE FROM app.camera_views WHERE id = :id"), {"id": vid}
            )
            return bool(gone.rowcount)  # type: ignore[attr-defined]

    async def forget_cameras(self, ctx: SessionContext, keep: Iterable[str]) -> int:
        """Drop the views of every camera not in `keep`: a camera removed in Settings takes
        its views with it rather than leaving names jerv could be told to go to."""
        async with scoped_session(self._maker, ctx) as session:
            gone = await session.execute(
                text("DELETE FROM app.camera_views WHERE NOT (camera_id = ANY(:keep))"),
                {"keep": list(keep)},
            )
            return int(gone.rowcount)  # type: ignore[attr-defined]


def _conflict(exc: IntegrityError, name: str | None) -> ViewError:
    # Two saves racing to mark the watch view trip the one-watch index, not the name one.
    if "camera_views_watch_idx" in str(exc.orig):
        return ViewError("another save just set this camera's watch view; try again")
    return ViewError(f"this camera already has a view called {name!r}")
