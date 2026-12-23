"""YOLOX-nano object detection for the cameras' motion (docs/plans/LAN_CAMERAS_PLAN.md W3f).

The api's frame differencer finds where a camera's picture changed; this says what is
there. YOLOX-nano (Megvii, Apache-2.0) is a 3.6 MB COCO model with a 416 px input that runs
in a few tens of milliseconds on one CPU core through ONNX Runtime, which this image already
pins for OCR, so the box's GPU (Gufo's, ComfyUI's) is never touched. Its 80 COCO classes are
folded here into the motion rules' own three: person, vehicle and animal. COCO has no
package, so "package" stays a jerv look (docs/mocks/camera-screens/motion-research.md §10).

Pure numpy apart from the session, so the api's test suite can drive the decode and the
class fold on scripted network output, and run the real model where onnxruntime and the
weights are present (backend/tests/unit/test_object_detector_model.py).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

SIDE = 416
STRIDES = (8, 16, 32)
# The letterbox fill YOLOX was trained with.
PAD = 114
NMS_IOU = 0.45
# Below this nothing is returned at all; the api's rules apply the camera's own threshold.
FLOOR_SCORE = 0.25

_VEHICLE = {1, 2, 3, 5, 7, 8}  # bicycle, car, motorcycle, bus, truck, boat
_ANIMAL = set(range(14, 24))  # bird, cat, dog, horse, sheep, cow, elephant, bear, zebra, giraffe


def fold(coco: int) -> str | None:
    """A COCO class id as the rules' class, or None for one no rule can name."""
    if coco == 0:
        return "person"
    if coco in _VEHICLE:
        return "vehicle"
    if coco in _ANIMAL:
        return "animal"
    return None


_FOLDED = np.array([fold(i) or "" for i in range(80)], dtype=object)


@dataclass(frozen=True)
class Found:
    """One object in the ORIGINAL picture's pixels, corners."""

    cls: str
    score: float
    x1: float
    y1: float
    x2: float
    y2: float

    def as_json(self) -> dict[str, Any]:
        return {
            "cls": self.cls,
            "score": round(self.score, 4),
            "box": [round(v, 1) for v in (self.x1, self.y1, self.x2, self.y2)],
        }


Resize = Callable[[np.ndarray, int, int], np.ndarray]


def letterbox(image: np.ndarray, resize: Resize) -> tuple[np.ndarray, float]:
    """The network's input for an HxWx3 BGR picture: scaled to fit SIDE, padded bottom and
    right with PAD, CHW float32 of raw 0-255 values (the 0.1.1 export takes no mean or std).
    Answers the scale, to map boxes back."""
    h, w = image.shape[:2]
    ratio = min(SIDE / h, SIDE / w)
    nh, nw = max(1, int(h * ratio)), max(1, int(w * ratio))
    canvas = np.full((SIDE, SIDE, 3), PAD, dtype=np.uint8)
    canvas[:nh, :nw] = resize(image, nw, nh)
    return np.ascontiguousarray(canvas.transpose(2, 0, 1), dtype=np.float32)[None], ratio


def _grids() -> tuple[np.ndarray, np.ndarray]:
    grids, strides = [], []
    for stride in STRIDES:
        n = SIDE // stride
        xs, ys = np.meshgrid(np.arange(n), np.arange(n))
        grids.append(np.stack((xs, ys), 2).reshape(-1, 2))
        strides.append(np.full((n * n, 1), stride))
    return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)


_GRID, _STRIDE = _grids()


def decode(raw: np.ndarray) -> np.ndarray:
    """The export's anchor-relative rows (N x 85: cx, cy, w, h, objectness, 80 classes) as
    centre and size in input pixels; the scores are left as they are."""
    out = raw.astype(np.float32, copy=True)
    out[:, :2] = (out[:, :2] + _GRID) * _STRIDE
    out[:, 2:4] = np.exp(out[:, 2:4]) * _STRIDE
    return out


def nms(boxes: np.ndarray, scores: np.ndarray, iou: float = NMS_IOU) -> list[int]:
    order = scores.argsort()[::-1]
    keep: list[int] = []
    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    while order.size:
        i = int(order[0])
        keep.append(i)
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        overlap = inter / (areas[i] + areas[rest] - inter + 1e-9)
        order = rest[overlap <= iou]
    return keep


def postprocess(
    raw: np.ndarray, ratio: float, width: int, height: int, min_score: float = FLOOR_SCORE
) -> list[Found]:
    """The network's one output (1 x N x 85) as folded objects, strongest first: decoded,
    scored (objectness x class), held to the classes a rule can name, de-duplicated per
    folded class (a car and a truck on the same box are one vehicle) and clipped."""
    rows = decode(raw.reshape(-1, raw.shape[-1]))
    cls_ids = rows[:, 5:].argmax(1)
    scores = rows[:, 4] * rows[np.arange(len(rows)), 5 + cls_ids]
    names = _FOLDED[cls_ids]
    keep = (scores >= max(min_score, FLOOR_SCORE)) & (names != "")
    if not keep.any():
        return []
    rows, scores, names = rows[keep], scores[keep], names[keep]
    half = rows[:, 2:4] / 2
    boxes = np.concatenate((rows[:, :2] - half, rows[:, :2] + half), 1) / ratio
    boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, width)
    boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, height)
    found: list[Found] = []
    for name in sorted(set(names)):
        idx = np.flatnonzero(names == name)
        for i in nms(boxes[idx], scores[idx]):
            x1, y1, x2, y2 = (float(v) for v in boxes[idx[i]])
            if x2 > x1 and y2 > y1:
                found.append(Found(str(name), float(scores[idx[i]]), x1, y1, x2, y2))
    return sorted(found, key=lambda f: -f.score)


def crop_box(
    width: int, height: int, crop: Sequence[float] | None
) -> tuple[int, int, int, int]:
    """The pixel window a percent `crop` (x, y, w, h) names, clamped to the picture; the whole
    picture for None or a crop with no area."""
    if crop is None or len(crop) != 4:
        return 0, 0, width, height
    x, y, w, h = (max(0.0, min(100.0, float(v))) for v in crop)
    x1, y1 = int(width * x / 100), int(height * y / 100)
    x2 = min(width, int(round(width * (x + w) / 100)))
    y2 = min(height, int(round(height * (y + h) / 100)))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return 0, 0, width, height
    return x1, y1, x2, y2


def detect(
    session: Any,
    image: np.ndarray,
    resize: Resize,
    *,
    crop: Sequence[float] | None = None,
    min_score: float = FLOOR_SCORE,
) -> list[Found]:
    """Objects in a BGR picture, in its own pixels. With `crop`, only that window goes to the
    network (a small far figure is then bigger in its input) and the boxes are moved back."""
    height, width = image.shape[:2]
    x1, y1, x2, y2 = crop_box(width, height, crop)
    window = image[y1:y2, x1:x2]
    tensor, ratio = letterbox(window, resize)
    name = session.get_inputs()[0].name
    raw = session.run(None, {name: tensor})[0]
    found = postprocess(raw, ratio, x2 - x1, y2 - y1, min_score)
    return [
        Found(f.cls, f.score, f.x1 + x1, f.y1 + y1, f.x2 + x1, f.y2 + y1) for f in found
    ]
