"""Where a camera points, in the owner's words: percent of travel, nudges, saved views.

The model and the PWA both speak in percent of each axis's travel (0-100 pan and tilt) and
the driver in motor steps; the mapping and the clamp to the motors' ends live here, once,
so a nudge from jerv and a nudge from the PWA land on the same step. The wire stays in
`jbrain.cameras.thingino`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

from jbrain.cameras.thingino import PAN_RIGHT, TILT_UP, MotorRange, Position

ACTIONS = ("nudge", "goto", "home", "where", "view")
DIRECTIONS = {
    "left": (-PAN_RIGHT, 0),
    "right": (PAN_RIGHT, 0),
    "up": (0, TILT_UP),
    "down": (0, -TILT_UP),
}
DEFAULT_NUDGE_PCT = 10.0
# How close (percent of travel, each axis) a camera must sit to a saved view to count as
# being at it: a motor lands a step or two off where it was sent.
AT_VIEW_TOLERANCE_PCT = 2.0


class Aimable(Protocol):
    """The driver calls a move needs (`ThinginoCamera`, or a test double)."""

    async def position(self) -> Position: ...

    async def move_by(self, dx: int, dy: int) -> None: ...

    async def move_to(self, x: int, y: int) -> None: ...

    async def settle(self, target: Position | None = None) -> Position: ...

    async def home(self, motors: MotorRange) -> Position: ...


class SavedView(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def pan_pct(self) -> float: ...

    @property
    def tilt_pct(self) -> float: ...


V = TypeVar("V", bound=SavedView)


@dataclass(frozen=True)
class Aimed:
    """A move that ran (or a `where` that read): the position before and after."""

    before: Position
    after: Position


@dataclass(frozen=True)
class Refused:
    """A move that was not sent, and why, in words for the model or the owner."""

    reason: str
    # Where the camera was, when it was read before refusing (a nudge past the end).
    at: Position | None = None


def pct(steps: int, travel: int) -> int:
    return round(100 * steps / travel)


def pct_of(position: Position, motors: MotorRange) -> tuple[int, int]:
    return pct(position.x, motors.steps_pan), pct(position.y, motors.steps_tilt)


def steps(percent: float, travel: int) -> int:
    return round(max(0.0, min(100.0, percent)) / 100 * travel)


def clamp(value: int, travel: int) -> int:
    return max(0, min(travel, value))


def number(raw: object) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        return float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def describe(position: Position, motors: MotorRange) -> str:
    pan, tilt = pct_of(position, motors)
    return f"pan {pan}%, tilt {tilt}%"


def view_at(views: Sequence[V], pan: float, tilt: float) -> V | None:
    """The saved view the camera sits at, if any: the nearest within the tolerance."""
    near = [
        v
        for v in views
        if abs(v.pan_pct - pan) <= AT_VIEW_TOLERANCE_PCT
        and abs(v.tilt_pct - tilt) <= AT_VIEW_TOLERANCE_PCT
    ]
    return min(near, key=lambda v: abs(v.pan_pct - pan) + abs(v.tilt_pct - tilt), default=None)


def find_view(views: Sequence[V], want: str) -> V | None:
    want = " ".join(want.split()).casefold()
    return next((v for v in views if v.name.casefold() == want), None) if want else None


async def aim(
    cam: Aimable,
    motors: MotorRange,
    arguments: Mapping[str, object],
    action: str,
    views: Sequence[SavedView] = (),
    on_send: Callable[[], None] | None = None,
) -> Aimed | Refused:
    """Run one move (`ACTIONS`) on an open camera. The position is read first in every case,
    so the activity log can say where the camera pointed before. `on_send` hears that a move
    is going out, once the request is known good: a camera following someone gives way to
    it then (`cameras.follow`), and not for a move that is refused."""

    def sending() -> None:
        if on_send is not None:
            on_send()

    before = await cam.position()
    if action == "where":
        return Aimed(before, before)
    if action == "home":
        sending()
        return Aimed(before, await cam.home(motors))
    if action == "view":
        want = str(arguments.get("view") or "")
        view = find_view(views, want)
        if view is None:
            names = ", ".join(v.name for v in views)
            if not names:
                return Refused("This camera has no saved views yet.")
            if not want.strip():
                return Refused(f"Which view? Saved: {names}.")
            return Refused(f"There is no view called {want.strip()!r}. Saved: {names}.")
        x, y = steps(view.pan_pct, motors.steps_pan), steps(view.tilt_pct, motors.steps_tilt)
        sending()
        await cam.move_to(x, y)
        return Aimed(before, await cam.settle(Position(x, y)))
    if action == "goto":
        pan, tilt = number(arguments.get("pan_pct")), number(arguments.get("tilt_pct"))
        if pan is None and tilt is None:
            return Refused("goto needs pan_pct, tilt_pct or both (0-100).")
        # An axis left out stays where it is.
        x = before.x if pan is None else steps(pan, motors.steps_pan)
        y = before.y if tilt is None else steps(tilt, motors.steps_tilt)
        sending()
        await cam.move_to(x, y)
        return Aimed(before, await cam.settle(Position(x, y)))
    direction = str(arguments.get("direction") or "").strip().lower()
    if direction not in DIRECTIONS:
        return Refused("nudge needs a direction: left, right, up or down.")
    amount = number(arguments.get("amount_pct"))
    amount = DEFAULT_NUDGE_PCT if amount is None else max(1.0, min(100.0, amount))
    sx, sy = DIRECTIONS[direction]
    # Clamped to the ends here: the motor would grind against its stop otherwise, and the
    # caller reads "already at the edge" from a nudge that moved nothing.
    target_x = clamp(before.x + sx * round(amount / 100 * motors.steps_pan), motors.steps_pan)
    target_y = clamp(before.y + sy * round(amount / 100 * motors.steps_tilt), motors.steps_tilt)
    dx, dy = target_x - before.x, target_y - before.y
    if dx == 0 and dy == 0:
        return Refused(
            f"Already as far {direction} as it goes ({describe(before, motors)}).", at=before
        )
    sending()
    await cam.move_by(dx, dy)
    return Aimed(before, await cam.settle(Position(target_x, target_y)))
