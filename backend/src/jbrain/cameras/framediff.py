"""Where a camera's picture changed: frame differencing on its small stream, numpy only, on
the CPU (docs/plans/LAN_CAMERAS_PLAN.md W3f).

The cheap first stage before the object detector (the Frigate pattern, research §7): a
slow running average of the picture is the background, a pixel that differs from it by more
than the camera's sensitivity allows is changed, and changed pixels are counted in coarse
cells so sensor noise and a leaf or two do not count. Neighbouring busy cells are joined into
regions and each region's box is what the rules and the detector see, in percent of the
picture. The camera's ignore zones that drop everything are a mask: nothing in them counts.

A picture that changes almost everywhere at once (the camera turned, the lights went on, the
IR cut switched) is not motion: the background is reset to it and nothing is reported.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from PIL import Image, ImageDraw

from jbrain.cameras.motion_rules import Box

# The differencer works on a quarter of a 640 x 360 substream frame: plenty to place a person.
WORK_W, WORK_H = 320, 180
CELL = 10
# How fast the background follows the picture, per frame (at ~3 fps a still scene is learnt in
# a few seconds), and how much slower where something is moving, so a person standing still
# for a moment is not absorbed into it at once.
LEARN = 0.08
LEARN_MOVING = 0.02
# A cell counts as busy once this share of its pixels changed.
CELL_SHARE = 0.2
# More than this share of the picture changed at once is a new picture, not motion.
GLOBAL_SHARE = 0.45
# Frames to learn the background from before anything is reported.
WARMUP = 3


def threshold(sensitivity: int) -> float:
    """The grey-level change (0-255) a pixel needs: 45 at sensitivity 0, 15 at 100."""
    return 45.0 - 0.3 * max(0, min(100, sensitivity))


def min_cells(sensitivity: int) -> int:
    """The smallest region, in cells (each 1/576 of the picture): 4 at 0, 1 at 100."""
    return max(1, round(4 - 3 * max(0, min(100, sensitivity)) / 100))


def to_gray(rgb: np.ndarray) -> np.ndarray:
    """An H x W x 3 uint8 frame as WORK_W x WORK_H float32 grey, by area averaging."""
    h, w = rgb.shape[:2]
    fy, fx = max(1, h // WORK_H), max(1, w // WORK_W)
    cut = rgb[: WORK_H * fy, : WORK_W * fx].astype(np.float32)
    grey = cut[..., 0] * 0.299 + cut[..., 1] * 0.587 + cut[..., 2] * 0.114
    small = grey.reshape(grey.shape[0] // fy, fy, grey.shape[1] // fx, fx).mean((1, 3))
    if small.shape != (WORK_H, WORK_W):
        # A substream that is not 16:9 at a multiple of 320 x 180: resample to the work size,
        # so boxes stay percent of the whole picture.
        pic = Image.fromarray(small.astype(np.uint8))
        pic = pic.resize((WORK_W, WORK_H), Image.Resampling.BILINEAR)
        small = np.asarray(pic, dtype=np.float32)
    return small


def mask_of(polygons: Sequence[Sequence[tuple[float, float]]]) -> np.ndarray | None:
    """True where the picture is masked out, from polygons in percent; None for no polygons."""
    if not polygons:
        return None
    pic = Image.new("1", (WORK_W, WORK_H), 0)
    draw = ImageDraw.Draw(pic)
    for poly in polygons:
        draw.polygon([(x * WORK_W / 100, y * WORK_H / 100) for x, y in poly], fill=1, outline=1)
    return np.asarray(pic, dtype=bool)


class FrameDiff:
    """One camera's background and the motion in each new frame (`detect.MotionFinder`)."""

    def __init__(self, sensitivity: int = 50, mask: np.ndarray | None = None) -> None:
        self.sensitivity = sensitivity
        self.mask = mask
        self._background: np.ndarray | None = None
        self._seen = 0
        # Whether the last frame was a settled scene: past the warm-up and not a whole-picture
        # change. A frame with no regions is only a calm one (a "before" still for a package
        # check, `packages.PackageWatch.calm`) when this holds.
        self.settled = False

    def reset(self) -> None:
        self._background = None
        self._seen = 0
        self.settled = False

    def regions(self, gray: np.ndarray) -> list[Box]:
        """The boxes where `gray` (WORK_H x WORK_W) moved against the background, biggest
        first; none while learning or for a whole-picture change."""
        self.settled = False
        if self._background is None or self._background.shape != gray.shape:
            self._background = gray.astype(np.float32, copy=True)
            self._seen = 1
            return []
        changed = np.abs(gray - self._background) > threshold(self.sensitivity)
        # The share is of the pixels that can count: with most of the picture masked, a
        # light going on still changes nearly all that is left.
        watched = changed.size
        if self.mask is not None:
            changed &= ~self.mask
            watched -= int(np.count_nonzero(self.mask))
        self._seen += 1
        if watched > 0 and np.count_nonzero(changed) > GLOBAL_SHARE * watched:
            self._background = gray.astype(np.float32, copy=True)
            return []
        rate = np.where(changed, LEARN_MOVING, LEARN).astype(np.float32)
        self._background += rate * (gray - self._background)
        if self._seen <= WARMUP:
            return []
        self.settled = True
        return _boxes(changed, min_cells(self.sensitivity))


def changed_between(
    before: np.ndarray, after: np.ndarray, sensitivity: int, area: np.ndarray | None = None
) -> tuple[float, list[Box]]:
    """Two grey frames (WORK_H x WORK_W) of the same view compared once, not against a
    background: the share of `area` (True where it counts; None, everywhere) that changed,
    and the regions, biggest first. The after frame's brightness is first matched to the
    before's by the median difference over the whole picture, so a cloud or a lamp shifts
    nothing on its own, while a box filling most of a small area still counts."""
    where = np.ones(before.shape, dtype=bool) if area is None else area
    count = int(np.count_nonzero(where))
    if count == 0:
        return 0.0, []
    shift = float(np.median(before - after))
    changed = (np.abs(before - (after + shift)) > threshold(sensitivity)) & where
    share = float(np.count_nonzero(changed)) / count
    return share, _boxes(changed, min_cells(sensitivity))


def _boxes(changed: np.ndarray, smallest: int) -> list[Box]:
    rows, cols = changed.shape[0] // CELL, changed.shape[1] // CELL
    share = changed[: rows * CELL, : cols * CELL].reshape(rows, CELL, cols, CELL).mean((1, 3))
    busy = share >= CELL_SHARE
    if not busy.any():
        return []
    out: list[tuple[int, Box]] = []
    for cells in _components(busy):
        if len(cells) < smallest:
            continue
        ys = [r for r, _ in cells]
        xs = [c for _, c in cells]
        out.append(
            (
                len(cells),
                Box(
                    x=round(100 * min(xs) / cols, 2),
                    y=round(100 * min(ys) / rows, 2),
                    w=round(100 * (max(xs) - min(xs) + 1) / cols, 2),
                    h=round(100 * (max(ys) - min(ys) + 1) / rows, 2),
                ),
            )
        )
    return [box for _, box in sorted(out, key=lambda nb: -nb[0])]


def _components(busy: np.ndarray) -> list[list[tuple[int, int]]]:
    """Busy cells grouped by 8-neighbourhood, with one idle cell of gap bridged: a person's
    legs and head are one region even when their middle matches the wall behind them."""
    rows, cols = busy.shape
    seen = np.zeros_like(busy)
    groups: list[list[tuple[int, int]]] = []
    for r0, c0 in zip(*np.nonzero(busy), strict=True):
        if seen[r0, c0]:
            continue
        stack = [(int(r0), int(c0))]
        seen[r0, c0] = True
        group: list[tuple[int, int]] = []
        while stack:
            r, c = stack.pop()
            group.append((r, c))
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < rows and 0 <= nc < cols and busy[nr, nc] and not seen[nr, nc]:
                        seen[nr, nc] = True
                        stack.append((nr, nc))
        groups.append(group)
    return groups
