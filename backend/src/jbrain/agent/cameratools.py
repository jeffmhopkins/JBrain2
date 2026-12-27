"""jerv's LAN camera tools: `camera_look` takes a still, `camera_move` steers the camera
(docs/plans/LAN_CAMERAS_PLAN.md).

The cameras are read from owner-only app.settings on every call, so one the owner adds
in Device settings → Cameras is usable in the next turn with no restart, and with none set up
both tools say where to add one rather than vanishing.

Moving is run directly, without an approval card, under the `web` permission jerv's
other on-box device tools use: a camera move changes nothing but where the lens points,
is undone by the next move, and is bounded to the motors' own travel here. What the
camera sees is the owner's house, so neither tool is a helper's (`crewroles`).

The model speaks in percent of travel (0-100 pan and tilt) or a saved view's name, and the
driver in motor steps; the mapping and the clamp live in `jbrain.cameras.aim` (shared with
the PWA's camera routes), the wire protocol only in `jbrain.cameras.thingino`. Every look
and move is written to the camera activity log (`jbrain.cameras.activity`).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from functools import partial

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.camerachat import ChatCameraGate
from jbrain.agent.chat_images import (
    PICTURE_LIFETIME,
    PROVENANCE_CAMERA,
    ImageTooLarge,
    UndecodableImage,
    chat_image_view,
    look_hint,
    model_view,
    persist_chat_image,
)
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.session import CAMERA_ALERT_ORIGIN, INTERACTIVE_ORIGINS, AgentSessionRepo
from jbrain.cameras.activity import ActivityEntry, ActivityLog
from jbrain.cameras.aim import ACTIONS, Aimed, aim, describe, pct_of, view_at
from jbrain.cameras.config import CameraConfig, CameraStore, find_camera, load_cameras
from jbrain.cameras.thingino import CameraError, ThinginoCamera
from jbrain.cameras.views import CameraView, CameraViewStore, ViewError
from jbrain.db.session import SessionContext
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import BlobStore

log = structlog.get_logger()

# The move actions, and saving where the camera points as a named view, so the owner can name
# views by asking jerv before the PWA has a screen for them.
TOOL_ACTIONS = (*ACTIONS, "save_view")

NO_CAMERAS = (
    "No cameras are set up yet. The owner adds one in Device settings → Cameras"
    " (its name, LAN address, user and password)."
)

CameraFactory = Callable[[CameraConfig], ThinginoCamera]
# A chat's origin ("task" for a scheduled task's run), by its id.
ChatOrigin = Callable[[SessionContext, str], Awaitable[str | None]]


def _default_factory(camera: CameraConfig) -> ThinginoCamera:
    return ThinginoCamera(camera.host, camera.user, camera.password)


def _which(cameras: list[CameraConfig], want: str) -> CameraConfig | str:
    if not cameras:
        return NO_CAMERAS
    found = find_camera(cameras, want)
    if found is not None:
        return found
    names = ", ".join(c.name for c in cameras)
    if not want.strip():
        return f"Which camera? Set up: {names}."
    return f"There is no camera called {want.strip()!r}. Set up: {names}."


async def record_activity(
    activity: ActivityLog | None, ctx: SessionContext, entry: ActivityEntry
) -> None:
    """Write one log row; a failure is logged, never raised into the look or move."""
    if activity is None:
        return
    try:
        await activity.record(ctx, entry)
    except Exception:  # noqa: BLE001 — the log is a record of the call, not part of it
        log.warning("camera.activity_write_failed", camera_id=entry.camera_id, exc_info=True)


def build_camera_handlers(
    store: Callable[[], CameraStore],
    blobs: BlobStore,
    repo: GeneratedImageRepo,
    maker: async_sessionmaker[AsyncSession],
    *,
    views: CameraViewStore | None = None,
    activity: ActivityLog | None = None,
    camera_factory: CameraFactory = _default_factory,
    chat_origin: ChatOrigin | None = None,
    gate: ChatCameraGate | None = None,
    on_aim: Callable[[str], None] | None = None,
) -> dict[str, ToolHandler]:
    """The camera tools. `store` is read at call time (main.py swaps app.state's store
    after startup); `camera_factory` lets tests hand in a driver on a fake camera, and
    `chat_origin` a stand-in for the chat lookup. `on_aim` hears a camera id as a move goes
    out (once `aim` has found it good), so a camera following someone gives way at once
    (`cameras.follow`). `gate` is the chat's per-camera switch (`agent.camerachat`): a
    camera switched off asks first."""

    async def _origin(ctx: ToolContext) -> str | None:
        if not ctx.agent_session_id:
            return None
        if chat_origin is not None:
            return await chat_origin(ctx.session, ctx.agent_session_id)
        info = await AgentSessionRepo(maker).get(ctx.session, ctx.agent_session_id)
        return info.origin if info is not None else None

    async def _camera(arguments: dict, ctx: ToolContext) -> CameraConfig | ToolOutput | str:
        cameras = await load_cameras(store(), ctx.session)
        camera = _which(cameras, str(arguments.get("camera") or ""))
        if isinstance(camera, str) or gate is None:
            return camera
        # The Camera alerts chat runs unattended on the owner's own motion rules, with only
        # the alert tools (`agents.CAMERA_ALERT_TOOLS`): a card there would wait on nobody.
        if await _origin(ctx) == CAMERA_ALERT_ORIGIN:
            return camera
        return await gate.check(camera, ctx) or camera

    async def _views(ctx: ToolContext, camera: CameraConfig) -> list[CameraView]:
        return await views.list(ctx.session, camera.id) if views is not None else []

    def _entry(camera: CameraConfig, ctx: ToolContext, **kw: object) -> ActivityEntry:
        return ActivityEntry(
            camera_id=camera.id,
            camera_name=camera.name,
            actor="jerv",
            session_id=ctx.agent_session_id,
            **kw,  # type: ignore[arg-type]
        )

    async def _look(
        cam: ThinginoCamera, camera: CameraConfig, ctx: ToolContext, lead: str, show: bool = True
    ) -> tuple[ToolOutput | str, str | None]:
        """The still as a tool answer, and its image id once kept."""
        frame = await cam.snapshot()
        try:
            row = await persist_chat_image(
                maker,
                ctx.session,
                blobs,
                repo,
                data=frame,
                provenance=PROVENANCE_CAMERA,
                model="thingino",
                prompt=f"still from camera {camera.name}",
                # No chat stamp: a stamped image goes when its chat does (chat_media), and the
                # camera log keeps the stills a task's run chats would take with them.
                camera_id=camera.id,
            )
        except (UndecodableImage, ImageTooLarge) as exc:
            return str(exc), None
        image_id = str(row.id)
        picture = await asyncio.to_thread(model_view, frame) if ctx.can_see_images else None
        if picture is not None:
            summary = (
                f"{lead}Took a still from camera {camera.name} (image_id {image_id}). It is"
                " attached: look at it yourself." + PICTURE_LIFETIME
            )
            out = ToolOutput(
                summary,
                view=chat_image_view(row) if show else None,
                result_brief=f"image_id {image_id}",
                images=(picture,),
            )
            return out, image_id
        summary = (
            f"{lead}Took a still from camera {camera.name} (image_id {image_id}). Use"
            f" {look_hint(image_id, can_see=ctx.can_see_images)} to look at it."
        )
        out = ToolOutput(
            summary,
            view=chat_image_view(row) if show else None,
            result_brief=f"image_id {image_id}",
        )
        return out, image_id

    async def _save_view(camera: CameraConfig, arguments: dict, ctx: ToolContext) -> str:
        name = str(arguments.get("view") or "").strip()
        if not name:
            return "save_view needs a view name."
        if views is None:
            return "Saved views are not available here."
        watch = arguments.get("watch") is True
        # The motion zones hang off the watch view, so moving the mark re-aims every alert;
        # the owner does that, or jerv in a chat the owner opened, never a chat the box
        # opened itself (a scheduled task, a camera alert) or one with no origin to tell by.
        if watch and await _origin(ctx) not in INTERACTIVE_ORIGINS:
            return (
                "Only a chat the owner started can move a camera's watch view: its motion zones"
                " are drawn on it. Save the view without watch, and ask the owner to make it"
                " the watch view."
            )
        try:
            async with camera_factory(camera) as cam:
                motors = await cam.motor_range()
                position = await cam.position()
            pan, tilt = pct_of(position, motors)
            saved = await views.create(ctx.session, camera.id, name, pan, tilt, watch=watch)
        except CameraError as exc:
            return f"Couldn't read camera {camera.name}: {exc}."
        except ViewError as exc:
            return f"Couldn't save the view: {exc}."
        mark = " as its watch view" if saved.is_watch else ""
        return (
            f"Saved view {saved.name!r} for camera {camera.name}{mark}, at"
            f" {describe(position, motors)}."
        )

    async def camera_look_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        camera = await _camera(arguments, ctx)
        if not isinstance(camera, CameraConfig):
            return camera
        try:
            async with camera_factory(camera) as cam:
                answer, image_id = await _look(
                    cam, camera, ctx, "", show=arguments.get("show", True) is not False
                )
                # Where it looked, for the log; a camera with no motors still gives a still.
                pan = tilt = None
                with contextlib.suppress(CameraError):
                    pan, tilt = pct_of(await cam.position(), await cam.motor_range())
        except CameraError as exc:
            await record_activity(
                activity, ctx.session, _entry(camera, ctx, kind="look", ok=False, detail=str(exc))
            )
            return f"Couldn't get a still from camera {camera.name}: {exc}."
        await record_activity(
            activity,
            ctx.session,
            _entry(
                camera,
                ctx,
                kind="look",
                to_pan=pan,
                to_tilt=tilt,
                image_id=image_id,
                ok=image_id is not None,
                detail="" if image_id else str(answer),
            ),
        )
        return answer

    async def camera_move_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        action = str(arguments.get("action") or "").strip().lower()
        if action not in TOOL_ACTIONS:
            return f"action must be one of: {', '.join(TOOL_ACTIONS)}."
        camera = await _camera(arguments, ctx)
        if not isinstance(camera, CameraConfig):
            return camera
        if action == "save_view":
            return await _save_view(camera, arguments, ctx)
        look_after = arguments.get("look_after") is True and action != "where"
        saved = await _views(ctx, camera)
        try:
            async with camera_factory(camera) as cam:
                motors = await cam.motor_range()
                moved = await aim(
                    cam,
                    motors,
                    arguments,
                    action,
                    saved,
                    on_send=partial(on_aim, camera.id) if on_aim is not None else None,
                )
                if not isinstance(moved, Aimed):
                    return moved.reason
                where = describe(moved.after, motors)
                at = view_at(saved, *pct_of(moved.after, motors))
                if at is not None:
                    where += f", at the saved view {at.name!r}"
                lead = (
                    f"Camera {camera.name} is at {where}."
                    if action == "where"
                    else f"Moved camera {camera.name}; it is now at {where}."
                )
                if action == "where":
                    return ToolOutput(lead, result_brief=where)
                answer: ToolOutput | str = ToolOutput(lead, result_brief=where)
                image_id = None
                if look_after:
                    # The move has landed: a still that fails now is the still's failure,
                    # not the move's.
                    try:
                        answer, image_id = await _look(
                            cam,
                            camera,
                            ctx,
                            lead + " ",
                            show=arguments.get("show", True) is not False,
                        )
                    except CameraError as exc:
                        answer = f"{lead} Couldn't get a still afterwards: {exc}."
                (from_pan, from_tilt), (to_pan, to_tilt) = (
                    pct_of(moved.before, motors),
                    pct_of(moved.after, motors),
                )
                done = _entry(
                    camera,
                    ctx,
                    kind="move",
                    action=action,
                    from_pan=from_pan,
                    from_tilt=from_tilt,
                    to_pan=to_pan,
                    to_tilt=to_tilt,
                    view_name=at.name if at is not None else None,
                    image_id=image_id,
                )
        except CameraError as exc:
            if action != "where":
                await record_activity(
                    activity,
                    ctx.session,
                    _entry(camera, ctx, kind="move", action=action, ok=False, detail=str(exc)),
                )
            verb = "read" if action == "where" else "move"
            return f"Couldn't {verb} camera {camera.name}: {exc}."
        await record_activity(activity, ctx.session, done)
        return answer

    return {"camera_look": camera_look_tool, "camera_move": camera_move_tool}
