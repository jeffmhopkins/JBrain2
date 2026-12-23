"""The one place that knows how a Thingino camera talks (docs/plans/LAN_CAMERAS_PLAN.md).

UNVERIFIED ON REAL HARDWARE. Every path, parameter and response shape here comes from
the Thingino web UI's `preview-motors.js` and a sibling T31X pan/tilt camera, not from a
Wyze Cam Pan v3 running Thingino. The first real install is expected to correct this
module (or swap it for ONVIF PTZ) in one PR, which is why nothing outside it may know a
CGI path, a JSON key or the login shape — the tools and the settings API speak only in
the `ThinginoCamera` methods and `MotorRange` / `Position`.

What it assumes:
  login     POST /x/login.cgi, JSON {"username", "password": base64(password)}, which sets
            a session cookie. Every other call carries that cookie. A 401/403, a redirect
            to a login page, or an HTML page where a picture or JSON was expected means the
            session lapsed: log in again, once, and retry.
  snapshot  GET /x/dl0.jpg — the main stream's still.
  params    GET /x/json-motor-params.cgi — steps_pan, steps_tilt, pos_0_x, pos_0_y.
  motor     GET /x/json-motor.cgi?d=j (xpos/ypos), d=g&x=&y= (relative steps), d=x&x=&y=
            (absolute steps), d=r (home). Each answers {code, result, message}; where the
            numbers sit in that envelope is not known, so they are looked for at the top
            level and one level down.

Also unverified: which way is up. `PAN_RIGHT` / `TILT_UP` are the step signs for the
owner's words; flip one if a nudge goes the wrong way.

The camera is on the house LAN and is called directly with httpx — never through the web
tools' netguard fetchers, which exist to keep the box OFF private addresses. The caller
checks the address is a private LAN one before it gets here (`cameras.config`).
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

LOGIN_PATH = "/x/login.cgi"
SNAPSHOT_PATH = "/x/dl0.jpg"
PARAMS_PATH = "/x/json-motor-params.cgi"
MOTOR_PATH = "/x/json-motor.cgi"

PAN_RIGHT = 1
TILT_UP = 1

# Long enough for a camera on Wi-Fi to answer a 1080p still; short enough that a camera
# that is unplugged fails the tool call rather than hanging the turn.
DEFAULT_TIMEOUT_S = 10.0
# A still bigger than this is not a still: refused before it is held in memory twice.
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
# How a move is waited out: the motor CGI answers as soon as the move is queued, so the
# position is polled until two reads agree. A full sweep of a Pan v3 is a few seconds; past
# the cap the move is reported where it had got to.
SETTLE_INTERVAL_S = 0.4
SETTLE_MAX_S = 8.0
_JPEG_MAGIC = b"\xff\xd8"


class CameraError(Exception):
    """A camera call that failed in a way the owner can act on; its text says how."""


@dataclass(frozen=True)
class MotorRange:
    """The motors' travel in steps, and where home is."""

    steps_pan: int
    steps_tilt: int
    home_x: int
    home_y: int


@dataclass(frozen=True)
class Position:
    x: int
    y: int


def base_url(host: str) -> str:
    try:
        is_v6 = isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address)
    except ValueError:
        is_v6 = False
    return f"http://[{host}]" if is_v6 else f"http://{host}"


def rtsp_url(host: str, user: str, password: str, channel: str = "ch0") -> str:
    """The camera's main stream (`ch0`), whose audio track is its microphone and whose RTSP
    back channel is its speaker (docs/plans/DOOR_TALK_PLAN.md §2), or its 640 x 360 substream
    (`ch1`), which the motion detector reads. UNVERIFIED like the rest: Thingino's prudynt
    serves `/ch0` and `/ch1` on 554 on the T31 cameras its docs show."""
    if channel not in ("ch0", "ch1"):
        raise ValueError("a camera stream is ch0 or ch1")
    try:
        scoped = getattr(ipaddress.ip_address(host), "scope_id", None)
    except ValueError:
        scoped = None
    # go2rtc reads `#` in a source as its own options; a host is an address, never text.
    if scoped or any(c in host for c in "#?/@ \t%"):
        raise ValueError("a camera's host must be a bare address")
    auth = f"{quote(user, safe='')}:{quote(password, safe='')}@"
    return f"rtsp://{auth}{base_url(host).removeprefix('http://')}:554/{channel}"


def _lookup(body: Mapping[str, Any], key: str) -> Any:
    if key in body:
        return body[key]
    for nested in ("message", "result", "data"):
        inner = body.get(nested)
        if isinstance(inner, Mapping) and key in inner:
            return inner[key]
    return None


def _int(body: Mapping[str, Any], key: str) -> int:
    raw = _lookup(body, key)
    if isinstance(raw, bool):
        raise CameraError(f"the camera's {key} reads {raw!r}, not a number")
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        raise CameraError(f"the camera did not report {key}") from None


class ThinginoCamera:
    """One camera's HTTP session. Use as `async with`; the cookie lives as long as the
    object, so a move followed by a look logs in once."""

    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sleep = sleep
        self._clock = clock
        self._moved_at: float | None = None
        # How long the last move took, from its command to settle() seeing the motors stop:
        # the follow's measure of whether this camera is quick enough to track smoothly.
        self.last_move_s: float | None = None
        self._user = user
        self._password = password
        self._client = httpx.AsyncClient(
            base_url=base_url(host),
            transport=transport,
            timeout=timeout,
            # A redirect is read, not followed: one to the login page means log in.
            follow_redirects=False,
            # The camera is on the LAN; a box-wide proxy must not carry these calls.
            trust_env=False,
        )
        self._logged_in = False

    async def __aenter__(self) -> ThinginoCamera:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self._client.aclose()

    async def login(self) -> None:
        encoded = base64.b64encode(self._password.encode()).decode()
        try:
            response = await self._client.post(
                LOGIN_PATH, json={"username": self._user, "password": encoded}
            )
        except httpx.HTTPError as exc:
            raise CameraError(f"the camera did not answer ({type(exc).__name__})") from exc
        if response.status_code in (401, 403):
            raise CameraError("the camera refused the user name or password")
        if response.status_code >= 400:
            raise CameraError(f"the camera's login answered HTTP {response.status_code}")
        self._logged_in = True

    @staticmethod
    def _needs_login(response: httpx.Response, *, want_html: bool = False) -> bool:
        if response.status_code in (401, 403):
            return True
        if response.is_redirect:
            return "login" in response.headers.get("location", "").lower()
        content_type = response.headers.get("content-type", "")
        return not want_html and response.status_code == 200 and "text/html" in content_type

    async def _get(
        self, path: str, params: Mapping[str, str | int] | None = None
    ) -> httpx.Response:
        if not self._logged_in:
            await self.login()
        try:
            response = await self._client.get(path, params=params)
            if self._needs_login(response):
                await self.login()
                response = await self._client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise CameraError(f"the camera did not answer ({type(exc).__name__})") from exc
        if self._needs_login(response):
            raise CameraError("the camera keeps asking to log in; check the user name and password")
        if response.status_code >= 400:
            raise CameraError(f"the camera answered HTTP {response.status_code} for {path}")
        return response

    async def _json(self, path: str, params: Mapping[str, str | int] | None = None) -> dict:
        response = await self._get(path, params)
        try:
            body = response.json()
        except ValueError:
            raise CameraError(f"the camera's {path} did not answer JSON") from None
        if not isinstance(body, dict):
            raise CameraError(f"the camera's {path} answered something other than an object")
        failed = body.get("result") == "error" or (
            isinstance(body.get("code"), int)
            and not isinstance(body.get("code"), bool)
            and body["code"] >= 400
        )
        if failed:
            message = body.get("message")
            said = f"the camera said: {message}" if isinstance(message, str) else None
            raise CameraError(said or "the camera reported an error")
        return body

    async def snapshot(self) -> bytes:
        response = await self._get(SNAPSHOT_PATH)
        data = response.content
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise CameraError("the camera sent a still too large to be one")
        if not data.startswith(_JPEG_MAGIC):
            raise CameraError("the camera's still was not a JPEG")
        return data

    async def motor_range(self) -> MotorRange:
        body = await self._json(PARAMS_PATH)
        motors = MotorRange(
            steps_pan=_int(body, "steps_pan"),
            steps_tilt=_int(body, "steps_tilt"),
            home_x=_int(body, "pos_0_x"),
            home_y=_int(body, "pos_0_y"),
        )
        if motors.steps_pan <= 0 or motors.steps_tilt <= 0:
            raise CameraError("the camera reports no pan/tilt travel (is it a pan camera?)")
        return motors

    async def position(self) -> Position:
        body = await self._json(MOTOR_PATH, {"d": "j"})
        return Position(x=_int(body, "xpos"), y=_int(body, "ypos"))

    async def move_by(self, dx: int, dy: int) -> None:
        self._moved_at = self._clock()
        await self._json(MOTOR_PATH, {"d": "g", "x": dx, "y": dy})

    async def move_to(self, x: int, y: int) -> None:
        self._moved_at = self._clock()
        await self._json(MOTOR_PATH, {"d": "x", "x": x, "y": y})

    async def settle(self, target: Position | None = None) -> Position:
        """Where the motors stop: polled until two reads agree, or the cap runs out. With a
        `target`, two equal reads still at the start do not count — the motor may not have
        begun to move yet."""
        start = last = await self.position()
        waited = 0.0
        while waited < SETTLE_MAX_S:
            await self._sleep(SETTLE_INTERVAL_S)
            waited += SETTLE_INTERVAL_S
            now = await self.position()
            begun = target is None or now == target or now != start
            if now == last and begun:
                self._timed()
                return now
            last = now
        self._timed()
        return last

    def _timed(self) -> None:
        if self._moved_at is not None:
            self.last_move_s = self._clock() - self._moved_at
            self._moved_at = None

    async def home(self, motors: MotorRange) -> Position:
        """Recalibrate, then go to the configured home, as the web UI does: `d=r` runs the
        motors to their stops, and only once that settles does the `d=x` to pos_0 land."""
        await self._json(MOTOR_PATH, {"d": "r"})
        await self.settle()
        await self.move_to(motors.home_x, motors.home_y)
        return await self.settle(Position(motors.home_x, motors.home_y))
