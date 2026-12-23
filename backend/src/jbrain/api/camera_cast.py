"""A camera's live picture on the house's TVs, from the Cameras screen (LAN_CAMERAS_PLAN.md W3d).

Owner-only, over the same cast service as the Cast screen and jerv (`cast.service.live`), so
the TV gate (idle or off, never over a show), the Sent record and its week's keep are one
implementation. The camera's still at the moment of casting is the record's picture; a camera
that doesn't answer still casts, under a plain card, since the live stream comes from the
restream rather than from this call.

    GET  /cameras/live-casts                   what is live on a TV now, per camera
    POST /cameras/{id}/cast-live               {"tv_ids", "seconds"}: put it on those TVs
    POST /cameras/live-casts/{notice}/extend   {"seconds"}: the same TVs, a fresh time
    POST /cameras/live-casts/{notice}/stop     take it down everywhere
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.api.cameras import _camera, open_camera
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.cameras.thingino import CameraError
from jbrain.cast.service import (
    LIVE_SECONDS_MAX,
    SECONDS_MIN,
    CastRefused,
    CastService,
    LiveUp,
    meta_line,
)

router = APIRouter(prefix="/cameras", dependencies=[Depends(owner_only)])

#: The poster still is a nicety; a slow camera must not hold up the cast.
STILL_TIMEOUT_S = 4.0


def _casts(request: Request) -> CastService:
    return cast(CastService, request.app.state.cast_notices)


class LiveIn(BaseModel):
    tv_ids: list[str] = Field(min_length=1, max_length=16)
    seconds: int = Field(default=300, ge=SECONDS_MIN, le=LIVE_SECONDS_MAX)


class ExtendIn(BaseModel):
    seconds: int = Field(default=300, ge=SECONDS_MIN, le=LIVE_SECONDS_MAX)


class LiveTvOut(BaseModel):
    tv_id: str
    name: str
    outcome: str
    why: str


class LiveOut(BaseModel):
    notice_id: str
    camera_id: str
    camera_name: str
    sender: str
    until: datetime
    tvs: list[LiveTvOut]


class LiveList(BaseModel):
    live: list[LiveOut]


def _up(v: LiveUp) -> LiveOut:
    return LiveOut(
        notice_id=v.notice_id,
        camera_id=v.camera_id,
        camera_name=v.camera_name,
        sender=v.sender,
        until=v.until,
        tvs=[
            LiveTvOut(tv_id=tv, name=v.tv_names.get(tv, "TV"), outcome="shown", why="")
            for tv in v.casts
        ],
    )


def _refused(exc: CastRefused) -> HTTPException:
    return HTTPException(exc.status, detail=exc.detail())


@router.get("/live-casts")
async def live_casts(request: Request, _p: PrincipalDep) -> LiveList:
    return LiveList(live=[_up(v) for v in _casts(request).live_now()])


@router.post("/{camera_id}/cast-live")
async def cast_live(
    camera_id: str,
    body: LiveIn,
    request: Request,
    principal: PrincipalDep,
    store: SettingsStoreDep,
) -> dict[str, Any]:
    """Each TV's gate is checked at the instant of casting; the reply says how each took it,
    and `live` is what is now up (null when no TV took it)."""
    camera = await _camera(store, ctx_for(principal), camera_id)
    poster: bytes | None = None
    try:
        async with open_camera(request, camera, timeout=STILL_TIMEOUT_S) as cam:
            poster = await cam.snapshot()
    except CameraError:
        poster = None
    svc = _casts(request)
    try:
        view = await svc.live(
            sender="owner",
            camera_id=camera.id,
            camera_name=camera.name,
            poster=poster,
            seconds=body.seconds,
            tv_ids=body.tv_ids,
            meta=await meta_line(request.app.state.settings_store, "owner"),
        )
    except CastRefused as exc:
        raise _refused(exc) from None
    return _reply(svc, view.id, view.tvs)


@router.post("/live-casts/{notice_id}/extend")
async def extend_live(
    notice_id: str, body: ExtendIn, request: Request, _p: PrincipalDep
) -> dict[str, Any]:
    """`seconds` more on the TVs it is up on, recast in its own place (the TV reloads the
    stream, a second or two), never past the two-hour bound. A TV that doesn't take the
    recast (someone took it over, or it dropped off the network) stays on the old record."""
    svc = _casts(request)
    up = next((v for v in svc.live_now() if v.notice_id == notice_id), None)
    if up is None:
        raise HTTPException(404, detail={"reason": "not_live"})
    left = max(0.0, (up.until - datetime.now(UTC)).total_seconds())
    seconds = min(LIVE_SECONDS_MAX, round(left) + body.seconds)
    try:
        view = await svc.live(
            sender=up.sender,
            camera_id=up.camera_id,
            camera_name=up.camera_name,
            poster=await svc.frame(notice_id),
            seconds=seconds,
            tv_ids=list(up.casts),
            replace=notice_id,
            # Kept under its own sender, but the owner is who gave it the time.
            actor="owner",
        )
    except CastRefused as exc:
        raise _refused(exc) from None
    return _reply(svc, view.id, view.tvs)


@router.post("/live-casts/{notice_id}/stop")
async def stop_live(notice_id: str, request: Request, _p: PrincipalDep) -> dict[str, Any]:
    try:
        uuid.UUID(notice_id)
    except ValueError:
        raise HTTPException(404, detail={"reason": "not_found"}) from None
    stopped = await _casts(request).stop(notice_id)
    if stopped is None:
        raise HTTPException(404, detail={"reason": "not_found"})
    return {"stopped": stopped}


def _reply(svc: CastService, notice_id: str, tvs: list[Any]) -> dict[str, Any]:
    now = next((v for v in svc.live_now() if v.notice_id == notice_id), None)
    return {
        "notice_id": notice_id,
        "tvs": [
            LiveTvOut(tv_id=t.tv_id, name=t.name, outcome=t.outcome, why=t.why).model_dump()
            for t in tvs
        ],
        "live": _up(now).model_dump(mode="json") if now else None,
    }
