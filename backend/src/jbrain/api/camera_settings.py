"""Device settings → Cameras: the owner's LAN pan/tilt cameras (docs/plans/LAN_CAMERAS_PLAN.md).

Add, edit and remove cameras from the PWA, and Test one, with no terminal (non-negotiable
#10). The list lives in one secret settings row (`cameras.config`); a camera's password is
NEVER returned — the GET says only whether one is set, and a PUT that leaves it out keeps
the stored one, matched by the camera's id. Owner-only at the router.

A camera's address must be a private-LAN IP literal (`jbrain.lan.lan_address`), checked on
save and again on Test, so the api's direct camera calls (which skip the web netguard on
purpose) can only reach the house network.
"""

import asyncio
from typing import Annotated, cast

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from jbrain.agent.chat_images import model_view
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.settings import SettingsStoreDep
from jbrain.cameras.aim import describe, pct_of
from jbrain.cameras.config import (
    MAX_CAMERAS,
    MAX_NAME_CHARS,
    MAX_PASSWORD_CHARS,
    MAX_USER_CHARS,
    CameraConfig,
    clean_name,
    load_cameras,
    new_id,
    save_cameras,
    valid_host,
)
from jbrain.cameras.thingino import CameraError, ThinginoCamera

log = structlog.get_logger()

router = APIRouter(dependencies=[Depends(owner_only)])

# The Test thumbnail's long side: enough to see the camera is pointed somewhere sensible,
# small enough to ride a JSON answer.
THUMB_SIDE = 640
_BAD_HOST = "a camera's address must be its IP on the home network, like 192.168.1.40"

Name = Annotated[str, Field(min_length=1, max_length=MAX_NAME_CHARS * 2)]
Host = Annotated[str, Field(min_length=1, max_length=64)]
User = Annotated[str, Field(min_length=1, max_length=MAX_USER_CHARS)]
Password = Annotated[str, Field(max_length=MAX_PASSWORD_CHARS)]


class CameraOut(BaseModel):
    id: str
    name: str
    host: str
    user: str
    has_password: bool


class CamerasOut(BaseModel):
    cameras: list[CameraOut]


class CameraIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A saved camera's id, to keep its password when `password` is left out; absent = new.
    id: str | None = None
    name: Name
    host: Host
    user: User
    # Absent or blank keeps the saved password; a new camera without one has none.
    password: Password | None = None


class CamerasIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cameras: list[CameraIn] = Field(max_length=MAX_CAMERAS)


class CameraTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The form as it stands, saved or not; `id` lends a saved camera's password to a test
    # that leaves it blank.
    id: str | None = None
    # The form's name rides along unread, so the PWA can send the form as it stands.
    name: str | None = Field(default=None, max_length=MAX_NAME_CHARS * 2)
    host: Host
    user: User
    password: Password | None = None


class CameraTestOut(BaseModel):
    ok: bool
    detail: str
    # The still as a data: URL, when one came back.
    image: str | None = None
    pan_pct: int | None = None
    tilt_pct: int | None = None


def _out(cameras: list[CameraConfig]) -> CamerasOut:
    return CamerasOut(
        cameras=[
            CameraOut(id=c.id, name=c.name, host=c.host, user=c.user, has_password=bool(c.password))
            for c in cameras
        ]
    )


def _host(raw: str) -> str:
    host = raw.strip()
    if not valid_host(host):
        raise HTTPException(422, _BAD_HOST)
    return host


def _transport(request: Request) -> httpx.AsyncBaseTransport | None:
    # Tests put a fake camera here; production leaves it unset and httpx dials the LAN.
    return cast(
        httpx.AsyncBaseTransport | None, getattr(request.app.state, "camera_transport", None)
    )


@router.get("/settings/cameras")
async def read_cameras(principal: PrincipalDep, store: SettingsStoreDep) -> CamerasOut:
    return _out(await load_cameras(store, ctx_for(principal)))


@router.put("/settings/cameras")
async def update_cameras(
    body: CamerasIn, request: Request, principal: PrincipalDep, store: SettingsStoreDep
) -> CamerasOut:
    ctx = ctx_for(principal)
    saved = {c.id: c for c in await load_cameras(store, ctx)}
    names: set[str] = set()
    cameras: list[CameraConfig] = []
    for item in body.cameras:
        name = clean_name(item.name)
        if not name:
            raise HTTPException(422, "every camera needs a name")
        if name.casefold() in names:
            raise HTTPException(422, f"two cameras are called {name!r}")
        names.add(name.casefold())
        previous = saved.get(item.id) if item.id else None
        password = item.password if item.password else (previous.password if previous else "")
        cameras.append(
            CameraConfig(
                id=previous.id if previous else new_id(),
                name=name,
                host=_host(item.host),
                user=item.user.strip(),
                password=password,
            )
        )
    await save_cameras(store, ctx, cameras)
    # A removed camera's saved views go with it (api/cameras.py keeps them per camera id).
    views = getattr(request.app.state, "camera_views", None)
    if views is not None:
        try:
            await views.forget_cameras(ctx, [c.id for c in cameras])
        except Exception:  # noqa: BLE001 — the cameras are saved; stale views are harmless
            log.warning("camera.forget_views_failed", exc_info=True)
    # And its detection settings and webhook token (its zones went with its views).
    motion = getattr(request.app.state, "camera_motion_settings", None)
    if motion is not None:
        try:
            await motion.forget_cameras(ctx, [c.id for c in cameras])
        except Exception:  # noqa: BLE001 — the cameras are saved; a stale row matches nothing
            log.warning("camera.forget_motion_failed", exc_info=True)
    return _out(cameras)


@router.post("/settings/cameras/test")
async def test_camera(
    body: CameraTestIn, request: Request, principal: PrincipalDep, store: SettingsStoreDep
) -> CameraTestOut:
    """Log in, take a still and read the motors — the Test button, so a camera's address
    and password are proven from the PWA before jerv relies on them."""
    host = _host(body.host)
    password = body.password or ""
    if not password and body.id:
        saved = {c.id: c for c in await load_cameras(store, ctx_for(principal))}
        password = saved[body.id].password if body.id in saved else ""
    image: str | None = None
    try:
        async with ThinginoCamera(
            host, body.user.strip(), password, transport=_transport(request)
        ) as cam:
            frame = await cam.snapshot()
            thumb = await asyncio.to_thread(model_view, frame, side=THUMB_SIDE)
            if thumb is not None:
                image = f"data:{thumb.media_type};base64,{thumb.data}"
            try:
                motors = await cam.motor_range()
                position = await cam.position()
            except CameraError as exc:
                return CameraTestOut(
                    ok=False, detail=f"Got a still, but not the motors: {exc}.", image=image
                )
    except CameraError as exc:
        return CameraTestOut(ok=False, detail=f"No still: {exc}.")
    pan, tilt = pct_of(position, motors)
    return CameraTestOut(
        ok=True,
        detail=f"Got a still and the position ({describe(position, motors)}).",
        image=image,
        pan_pct=pan,
        tilt_pct=tilt,
    )
