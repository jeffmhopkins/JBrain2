"""jerv's LAN camera tools: `camera_look` takes a still, `camera_move` steers the camera
(docs/plans/LAN_CAMERAS_PLAN.md).

The cameras are read from owner-only app.settings on every call, so one the owner adds
in Settings → Cameras is usable in the next turn with no restart, and with none set up
both tools say where to add one rather than vanishing.

Moving is run directly, without an approval card, under the `web` permission jerv's
other on-box device tools use: a camera move changes nothing but where the lens points,
is undone by the next move, and is bounded to the motors' own travel here. What the
camera sees is the owner's house, so neither tool is a helper's (`crewroles`).

The model speaks in percent of travel (0-100 pan and tilt) and the driver in motor
steps; the mapping and the clamp to the ends live here, the wire protocol only in
`jbrain.cameras.thingino`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
from jbrain.cameras.config import CameraConfig, CameraStore, find_camera, load_cameras
from jbrain.cameras.thingino import (
    PAN_RIGHT,
    TILT_UP,
    CameraError,
    MotorRange,
    Position,
    ThinginoCamera,
)
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import BlobStore

log = structlog.get_logger()

NO_CAMERAS = (
    "No cameras are set up yet. The owner adds one in Settings → Devices → Cameras"
    " (its name, LAN address, user and password)."
)
ACTIONS = ("nudge", "goto", "home", "where")
DIRECTIONS = {
    "left": (-PAN_RIGHT, 0),
    "right": (PAN_RIGHT, 0),
    "up": (0, TILT_UP),
    "down": (0, -TILT_UP),
}
DEFAULT_NUDGE_PCT = 10.0

CameraFactory = Callable[[CameraConfig], ThinginoCamera]


def _default_factory(camera: CameraConfig) -> ThinginoCamera:
    return ThinginoCamera(camera.host, camera.user, camera.password)


def _pct(steps: int, travel: int) -> int:
    return round(100 * steps / travel)


def _steps(pct: float, travel: int) -> int:
    return round(max(0.0, min(100.0, pct)) / 100 * travel)


def _clamp(value: int, travel: int) -> int:
    return max(0, min(travel, value))


def _number(raw: object) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        return float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def describe(position: Position, motors: MotorRange) -> str:
    pan = _pct(position.x, motors.steps_pan)
    tilt = _pct(position.y, motors.steps_tilt)
    return f"pan {pan}%, tilt {tilt}%"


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


def build_camera_handlers(
    store: Callable[[], CameraStore],
    blobs: BlobStore,
    repo: GeneratedImageRepo,
    maker: async_sessionmaker[AsyncSession],
    *,
    camera_factory: CameraFactory = _default_factory,
) -> dict[str, ToolHandler]:
    """The camera tools. `store` is read at call time (main.py swaps app.state's store
    after startup); `camera_factory` lets tests hand in a driver on a fake camera."""

    async def _camera(arguments: dict, ctx: ToolContext) -> CameraConfig | str:
        cameras = await load_cameras(store(), ctx.session)
        return _which(cameras, str(arguments.get("camera") or ""))

    async def _look(cam: ThinginoCamera, camera: CameraConfig, ctx: ToolContext, lead: str) -> str:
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
            )
        except (UndecodableImage, ImageTooLarge) as exc:
            return str(exc)
        image_id = str(row.id)
        picture = await asyncio.to_thread(model_view, frame) if ctx.can_see_images else None
        if picture is not None:
            summary = (
                f"{lead}Took a still from camera {camera.name} (image_id {image_id}). It is"
                " attached: look at it yourself." + PICTURE_LIFETIME
            )
            return ToolOutput(
                summary,
                view=chat_image_view(row),
                result_brief=f"image_id {image_id}",
                images=(picture,),
            )
        summary = (
            f"{lead}Took a still from camera {camera.name} (image_id {image_id}). Use"
            f" {look_hint(image_id, can_see=ctx.can_see_images)} to look at it."
        )
        return ToolOutput(summary, view=chat_image_view(row), result_brief=f"image_id {image_id}")

    async def camera_look_tool(arguments: dict, ctx: ToolContext) -> str:
        camera = await _camera(arguments, ctx)
        if isinstance(camera, str):
            return camera
        try:
            async with camera_factory(camera) as cam:
                return await _look(cam, camera, ctx, "")
        except CameraError as exc:
            return f"Couldn't get a still from camera {camera.name}: {exc}."

    async def _move(
        cam: ThinginoCamera, motors: MotorRange, arguments: dict, action: str
    ) -> str | Position:
        if action == "where":
            return await cam.position()
        if action == "home":
            return await cam.home(motors)
        if action == "goto":
            pan, tilt = _number(arguments.get("pan_pct")), _number(arguments.get("tilt_pct"))
            if pan is None and tilt is None:
                return "goto needs pan_pct, tilt_pct or both (0-100)."
            # An axis left out stays where it is.
            now = await cam.position() if pan is None or tilt is None else Position(0, 0)
            x = now.x if pan is None else _steps(pan, motors.steps_pan)
            y = now.y if tilt is None else _steps(tilt, motors.steps_tilt)
            await cam.move_to(x, y)
            return await cam.settle(Position(x, y))
        direction = str(arguments.get("direction") or "").strip().lower()
        if direction not in DIRECTIONS:
            return "nudge needs a direction: left, right, up or down."
        amount = _number(arguments.get("amount_pct"))
        amount = DEFAULT_NUDGE_PCT if amount is None else max(1.0, min(100.0, amount))
        sx, sy = DIRECTIONS[direction]
        now = await cam.position()
        # Clamped to the ends here: the motor would grind against its stop otherwise, and
        # the model reads "already at the edge" from a nudge that moved nothing.
        target_x = _clamp(now.x + sx * round(amount / 100 * motors.steps_pan), motors.steps_pan)
        target_y = _clamp(now.y + sy * round(amount / 100 * motors.steps_tilt), motors.steps_tilt)
        dx, dy = target_x - now.x, target_y - now.y
        if dx == 0 and dy == 0:
            return f"Already as far {direction} as it goes ({describe(now, motors)})."
        await cam.move_by(dx, dy)
        return await cam.settle(Position(target_x, target_y))

    async def camera_move_tool(arguments: dict, ctx: ToolContext) -> str:
        action = str(arguments.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return "action must be one of: nudge, goto, home, where."
        camera = await _camera(arguments, ctx)
        if isinstance(camera, str):
            return camera
        look_after = arguments.get("look_after") is True and action != "where"
        try:
            async with camera_factory(camera) as cam:
                motors = await cam.motor_range()
                moved = await _move(cam, motors, arguments, action)
                if isinstance(moved, str):
                    return moved
                where = describe(moved, motors)
                lead = (
                    f"Camera {camera.name} is at {where}."
                    if action == "where"
                    else f"Moved camera {camera.name}; it is now at {where}."
                )
                if look_after:
                    return await _look(cam, camera, ctx, lead + " ")
                return ToolOutput(lead, result_brief=where)
        except CameraError as exc:
            verb = "read" if action == "where" else "move"
            return f"Couldn't {verb} camera {camera.name}: {exc}."

    return {"camera_look": camera_look_tool, "camera_move": camera_move_tool}
