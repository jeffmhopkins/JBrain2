"""Choosing the frames worth reading from a card scan, and flattening a card out of one.

The owner slides cards under the phone one at a time: each card is held still for a moment
between slides. Reading every frame with the vision model would cost minutes per minute of
video, so the frames are chosen here with arithmetic alone: the motion between neighbours
finds the held moments, and a sharpness score picks the crispest frame in each. Only those
frames reach the model.

All numpy and Pillow over small grayscale copies, but every frame is decoded, so a long clip
is seconds of CPU: callers run these off the event loop.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps

from jbrain.media import SampledFrame

# Motion is measured on a small copy: enough to see a card arrive, cheap enough for every
# frame. Sharpness needs more detail, since blur that hides the set number is fine-grained.
_MOTION_WIDTH = 160
_SHARP_WIDTH = 640
# The share of the gap between the clip's calm and busy frames under which a frame counts as
# held. Measured against the clip's own spread, so a dim room or a shaky hand moves both ends.
_CALM_SHARE = 0.35
# A spread this small means the clip never really moved (one card held throughout) or never
# stopped: either way the whole clip is one run.
_FLAT_SPREAD = 2.0
# Two held moments whose middles hash this close are the same card wobbling, not a new card.
# The middle only, at 16x16: a whole-frame hash is the card's outline against the table, which
# is the same for every card slid into the same spot (CARD_VALUES_PLAN W1 review).
_HASH_SIDE = 16
_SAME_CARD_DISTANCE = 24
# A flattened card: the 63×88 mm ratio, at a size that keeps the set number legible.
CARD_SIZE = (630, 880)
_CROP_QUALITY = 90
# A detected card smaller than this share of the frame is a misread, not a card.
_MIN_AREA_SHARE = 0.01


@dataclass(frozen=True)
class Still:
    """A frame chosen for reading: where it sits in the clip and how sharp it is."""

    timestamp_ms: int
    jpeg: bytes
    sharpness: float


@dataclass(frozen=True)
class _Measured:
    frame: SampledFrame
    motion_gray: np.ndarray
    sharpness: float
    dhash: int


def _gray(jpeg: bytes, width: int) -> np.ndarray | None:
    try:
        with Image.open(io.BytesIO(jpeg)) as img:
            gray = img.convert("L")
            height = max(1, round(gray.height * width / max(gray.width, 1)))
            return np.asarray(gray.resize((width, height), Image.Resampling.BILINEAR))
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def sharpness(gray: np.ndarray) -> float:
    """Variance of a 4-neighbour Laplacian over the frame's middle: motion blur flattens it.
    The middle only, because a sharp table edge should not outscore a blurred card."""
    h, w = gray.shape
    mid = gray[h // 5 : h - h // 5, w // 5 : w - w // 5].astype(np.int32)
    if mid.shape[0] < 3 or mid.shape[1] < 3:
        return 0.0
    lap = 4 * mid[1:-1, 1:-1] - mid[:-2, 1:-1] - mid[2:, 1:-1] - mid[1:-1, :-2] - mid[1:-1, 2:]
    return float(lap.var())


def _dhash(gray: np.ndarray) -> int:
    h, w = gray.shape
    middle = gray[h // 4 : h - h // 4, w // 4 : w - w // 4]
    small = np.asarray(
        Image.fromarray(middle).resize((_HASH_SIDE + 1, _HASH_SIDE), Image.Resampling.BILINEAR)
    )
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def _measure(frame: SampledFrame) -> _Measured | None:
    motion_gray = _gray(frame.jpeg, _MOTION_WIDTH)
    sharp_gray = _gray(frame.jpeg, _SHARP_WIDTH)
    if motion_gray is None or sharp_gray is None:
        return None
    return _Measured(frame, motion_gray, sharpness(sharp_gray), _dhash(motion_gray))


def _motions(measured: Sequence[_Measured]) -> list[float]:
    """Mean absolute change from the previous frame; the first frame borrows the second's."""
    out = [0.0]
    for prev, cur in zip(measured, measured[1:], strict=False):
        if prev.motion_gray.shape != cur.motion_gray.shape:
            out.append(float("inf"))
            continue
        diff = np.abs(cur.motion_gray.astype(np.int16) - prev.motion_gray.astype(np.int16))
        out.append(float(diff.mean()))
    if len(out) > 1:
        out[0] = out[1]
    return out


def _calm_runs(motions: Sequence[float], min_run: int) -> list[range]:
    finite = [m for m in motions if np.isfinite(m)]
    if not finite:
        return [range(len(motions))]
    lo, hi = float(np.percentile(finite, 10)), float(np.percentile(finite, 90))
    if hi - lo < _FLAT_SPREAD:
        return [range(len(motions))]
    threshold = lo + _CALM_SHARE * (hi - lo)
    runs: list[range] = []
    start: int | None = None
    for i, m in enumerate([*motions, float("inf")]):
        if m <= threshold:
            if start is None:
                start = i
        elif start is not None:
            if i - start >= min_run:
                runs.append(range(start, i))
            start = None
    return runs


def pick_stills(
    frames: Sequence[SampledFrame], *, min_run: int = 2, max_stills: int = 80
) -> list[Still]:
    """The sharpest frame of each held moment, in clip order.

    `min_run` frames in a row must be calm to count as held (two at 6 fps is a third of a
    second). Neighbouring picks that hash alike are one card and keep the sharper. Past
    `max_stills`, the sharpest are kept: a long clip costs a bounded number of model reads."""
    measured = [m for m in (_measure(f) for f in frames) if m is not None]
    if not measured:
        return []
    best: list[_Measured] = []
    for run in _calm_runs(_motions(measured), min_run):
        pick = max((measured[i] for i in run), key=lambda m: m.sharpness)
        if best and (best[-1].dhash ^ pick.dhash).bit_count() <= _SAME_CARD_DISTANCE:
            if pick.sharpness > best[-1].sharpness:
                best[-1] = pick
            continue
        best.append(pick)
    if len(best) > max_stills:
        keep = sorted(best, key=lambda m: m.sharpness, reverse=True)[:max_stills]
        best = sorted(keep, key=lambda m: m.frame.timestamp_ms)
    return [Still(m.frame.timestamp_ms, m.frame.jpeg, m.sharpness) for m in best]


def _cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _is_clockwise_convex(quad: Sequence[tuple[float, float]]) -> bool:
    # Image coordinates point y down, so a clockwise turn on screen is a positive cross.
    return all(_cross(quad[i], quad[(i + 1) % 4], quad[(i + 2) % 4]) > 0 for i in range(4))


def _geometric_order(quad: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Clockwise from the top-left-most corner, for when the model's own order is unusable."""
    cx = sum(p[0] for p in quad) / 4
    cy = sum(p[1] for p in quad) / 4
    ordered = sorted(quad, key=lambda p: float(np.arctan2(p[1] - cy, p[0] - cx)))
    start = min(range(4), key=lambda i: ordered[i][0] + ordered[i][1])
    return ordered[start:] + ordered[:start]


def _polygon_area(quad: Sequence[tuple[float, float]]) -> float:
    return abs(sum(_cross((0.0, 0.0), quad[i], quad[(i + 1) % 4]) for i in range(4))) / 2


def order_corners(
    corners: Sequence[Sequence[float]],
) -> list[tuple[float, float]] | None:
    """Four corners as top-left, top-right, bottom-right, bottom-left of the CARD.

    The model is asked to start at the card's own top-left (by its name bar), which keeps a
    sideways card upright; that order is kept when it forms a clockwise convex outline.
    Otherwise the corners are reordered by position, and a card lying sideways is turned to
    portrait (possibly upside down: a crop to look at, never one the model reads alone)."""
    if len(corners) != 4 or any(len(c) != 2 for c in corners):
        return None
    quad = [(float(c[0]), float(c[1])) for c in corners]
    if not _is_clockwise_convex(quad):
        quad = _geometric_order(quad)
        if not _is_clockwise_convex(quad):
            return None
        top = np.hypot(quad[1][0] - quad[0][0], quad[1][1] - quad[0][1])
        side = np.hypot(quad[3][0] - quad[0][0], quad[3][1] - quad[0][1])
        if top > side:
            quad = quad[1:] + quad[:1]
    return quad


def flatten(jpeg: bytes, corners: Sequence[Sequence[float]]) -> bytes | None:
    """The card cut out of the frame and squared to `CARD_SIZE`, as a JPEG: the card alone,
    without the hands, table or room around it. `corners` are normalized to 0..1 of the
    frame. None when the outline is not a plausible card."""
    quad = order_corners(corners)
    if quad is None or _polygon_area(quad) < _MIN_AREA_SHARE:
        return None
    try:
        with Image.open(io.BytesIO(jpeg)) as img:
            frame = ImageOps.exif_transpose(img).convert("RGB")
            w, h = frame.size
            tl, tr, br, bl = ((x * w, y * h) for x, y in quad)
            # QUAD takes the source corners as upper-left, lower-left, lower-right, upper-right.
            data = (*tl, *bl, *br, *tr)
            card = frame.transform(
                CARD_SIZE, Image.Transform.QUAD, data, resample=Image.Resampling.BICUBIC
            )
            buf = io.BytesIO()
            card.save(buf, format="JPEG", quality=_CROP_QUALITY)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return buf.getvalue()


def number_strip(card_jpeg: bytes) -> bytes | None:
    """The bottom band of a flattened card, enlarged: where the set number, set code and
    illustrator are printed, too small to read reliably from the whole frame."""
    try:
        with Image.open(io.BytesIO(card_jpeg)) as img:
            w, h = img.size
            band = img.convert("RGB").crop((0, round(h * 0.84), w, h))
            band = band.resize((band.width * 2, band.height * 2), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            band.save(buf, format="JPEG", quality=_CROP_QUALITY)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return buf.getvalue()
