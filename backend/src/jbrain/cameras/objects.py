"""The cameras' object detector: the rapidocr sidecar's YOLOX-nano, asked over HTTP
(deploy/rapidocr/objects.py, docs/plans/LAN_CAMERAS_PLAN.md W3f).

Only frames where something moved are sent, cropped to the square around the motion so a
far figure fills more of the network's 416 px input. A detection that touches no motion
region is dropped: a parked car or a garden statue is in every frame, and only what moved
may raise an alert. The sidecar's base URL is pinned config, never model-supplied.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence

import httpx
import structlog

from jbrain.cameras.detect import DetectorUnavailable
from jbrain.cameras.motion_rules import Box, Detection, ObjectClass

log = structlog.get_logger()

# A cold sidecar loads the net on its first call (well under a second for 3.6 MB).
_TIMEOUT = httpx.Timeout(10.0)
# After a failure the sidecar is not asked again for this long, so a box without it pays one
# refused connection per minute, not one per frame.
RETRY_AFTER_S = 60.0
# Room kept around the motion when cropping, as a share of its size: a region is where pixels
# changed, which can be only the moving half of a person.
CROP_MARGIN = 0.6
# A crop never shrinks below this share of the picture's short side.
MIN_CROP_SHARE = 0.5
_CLASSES: dict[str, ObjectClass] = {"person": "person", "vehicle": "vehicle", "animal": "animal"}


def crop_for(regions: Sequence[Box], aspect: float = 16 / 9) -> Box | None:
    """The square window (in percent of a picture `aspect` wide per unit high) around every
    region plus a margin, or None when that is most of the picture anyway."""
    if not regions:
        return None
    left = min(r.x for r in regions)
    top = min(r.y for r in regions)
    right = max(r.x + r.w for r in regions)
    bottom = max(r.y + r.h for r in regions)
    # In units of the picture's height, so the window is square on the picture itself.
    w_h = (right - left) * aspect
    h_h = bottom - top
    side = max(w_h, h_h) * (1 + CROP_MARGIN)
    side = max(side, 100 * MIN_CROP_SHARE)
    if side >= 100:
        return None
    cx, cy = (left + right) / 2, (top + bottom) / 2
    w_pct, h_pct = side / aspect, side
    x = min(max(cx - w_pct / 2, 0.0), 100 - w_pct)
    y = min(max(cy - h_pct / 2, 0.0), 100 - h_pct)
    return Box(round(x, 2), round(y, 2), round(w_pct, 2), round(h_pct, 2))


def _overlaps(a: Box, b: Box) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


class ObjectDetectClient:
    """`detect.ObjectDetector` over the sidecar's `POST /detect/objects`. `available` is what
    the last call learned (None before any), for the settings screen."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._transport = transport
        self._clock = clock
        self._down_until = 0.0
        self.available: bool | None = None if self._base else False
        self.last_ms: float | None = None

    def _down(self, why: str) -> DetectorUnavailable:
        self.available = False
        self._down_until = self._clock() + RETRY_AFTER_S
        log.info("camera.detector_unavailable", reason=why)
        return DetectorUnavailable(why)

    async def detect(
        self, frame: bytes, regions: Sequence[Box] | None = None
    ) -> Sequence[Detection]:
        if not self._base:
            raise DetectorUnavailable("this box has no object detector configured")
        if self._clock() < self._down_until:
            raise DetectorUnavailable("the object detector failed a moment ago")
        params: dict[str, str] = {"min_score": "0.25"}
        crop = crop_for(regions or [])
        if crop is not None:
            params["crop"] = f"{crop.x},{crop.y},{crop.w},{crop.h}"
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as http:
                resp = await http.post(
                    f"{self._base}/detect/objects",
                    content=frame,
                    params=params,
                    headers={"Content-Type": "image/jpeg"},
                )
        except httpx.HTTPError as exc:
            raise self._down(f"no answer ({type(exc).__name__})") from None
        if resp.status_code == 400 and "unavailable" not in resp.text:
            # A frame it could not read: this frame's problem, not the detector's.
            raise DetectorUnavailable("the object detector could not read that frame")
        if resp.status_code != 200:
            # 404: an image built before the route; 400 "unavailable": no model baked in.
            raise self._down(f"answered {resp.status_code}")
        try:
            body = resp.json()
        except ValueError:
            raise self._down("answered garbage") from None
        found = _parse(body)
        if found is None:
            raise self._down("answered garbage")
        self.available = True
        ms = body.get("ms") if isinstance(body, dict) else None
        self.last_ms = float(ms) if isinstance(ms, (int, float)) else None
        if regions:
            found = [
                d for d in found if d.box is not None and any(_overlaps(d.box, r) for r in regions)
            ]
        return found


def _parse(body: object) -> list[Detection] | None:
    if not isinstance(body, dict):
        return None
    width, height, rows = body.get("width"), body.get("height"), body.get("objects")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        return None
    if not isinstance(rows, list):
        return None
    out: list[Detection] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cls = _CLASSES.get(str(row.get("cls")))
        box = row.get("box")
        score = row.get("score")
        if cls is None or not isinstance(score, (int, float)):
            continue
        if not (isinstance(box, list) and len(box) == 4):
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in box)
        except (TypeError, ValueError):
            continue
        # NaN fails every comparison below and inf survives them, so neither is caught there
        # (and a NaN score would clamp to 1).
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2, float(score))):
            continue
        if x2 <= x1 or y2 <= y1:
            continue
        out.append(
            Detection(
                cls,
                max(0.0, min(1.0, float(score))),
                Box(
                    x=round(100 * x1 / width, 2),
                    y=round(100 * y1 / height, 2),
                    w=round(100 * (x2 - x1) / width, 2),
                    h=round(100 * (y2 - y1) / height, 2),
                ),
            )
        )
    return out
