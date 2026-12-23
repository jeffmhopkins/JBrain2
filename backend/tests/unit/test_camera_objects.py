"""The cameras' object detector: the api's client (jbrain.cameras.objects) against a mock
sidecar, and the sidecar's decode and class fold (deploy/rapidocr/objects.py, loaded by path)
on scripted network output. The real model is test_object_detector_model.py."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import httpx
import numpy as np
import pytest

from jbrain.cameras.detect import DetectorUnavailable
from jbrain.cameras.motion_rules import Box
from jbrain.cameras.objects import RETRY_AFTER_S, ObjectDetectClient, crop_for

_SIDECAR = Path(__file__).resolve().parents[3] / "deploy" / "rapidocr" / "objects.py"


def _sidecar() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("rapidocr_objects", _SIDECAR)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["rapidocr_objects"] = mod
    spec.loader.exec_module(mod)
    return mod


class Sidecar:
    def __init__(self, status: int = 200, body: object | None = None) -> None:
        self.status = status
        self.body = body if body is not None else {"objects": [], "width": 640, "height": 360}
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if isinstance(self.body, (bytes, str)):
                return httpx.Response(self.status, content=self.body)
            return httpx.Response(self.status, json=self.body)

        return httpx.MockTransport(handle)


def _client(side: Sidecar, now: list[float] | None = None) -> ObjectDetectClient:
    clock = now if now is not None else [0.0]
    return ObjectDetectClient(
        "http://rapidocr:8000/", transport=side.transport(), clock=lambda: clock[0]
    )


PERSON = {"cls": "person", "score": 0.9, "box": [256, 108, 320, 324]}


async def test_objects_come_back_in_percent_of_the_picture() -> None:
    side = Sidecar(body={"objects": [PERSON], "width": 640, "height": 360, "ms": 21.5})
    client = _client(side)
    assert client.available is None
    found = await client.detect(b"jpeg")
    assert len(found) == 1
    det = found[0]
    assert det.cls == "person" and det.confidence == 0.9
    assert det.box == Box(40.0, 30.0, 10.0, 60.0)
    assert client.available is True and client.last_ms == 21.5
    request = side.requests[0]
    assert request.url.path == "/detect/objects" and request.content == b"jpeg"
    assert "crop" not in request.url.params


async def test_only_what_touches_the_motion_counts() -> None:
    parked = {"cls": "vehicle", "score": 0.95, "box": [0, 300, 100, 360]}
    side = Sidecar(body={"objects": [PERSON, parked], "width": 640, "height": 360})
    found = await _client(side).detect(b"jpeg", [Box(38, 50, 8, 30)])
    assert [d.cls for d in found] == ["person"]
    assert "crop" in side.requests[0].url.params


async def test_odd_rows_are_skipped_and_scores_clamped() -> None:
    rows = [
        {"cls": "package", "score": 0.9, "box": [0, 0, 10, 10]},
        {"cls": "person", "score": "high", "box": [0, 0, 10, 10]},
        {"cls": "person", "score": 0.9, "box": [0, 0, 10]},
        {"cls": "person", "score": 0.9, "box": ["a", 0, 10, 10]},
        {"cls": "person", "score": 0.9, "box": [10, 10, 5, 5]},
        "nonsense",
        {"cls": "animal", "score": 1.7, "box": [0, 0, 64, 36]},
    ]
    found = await _client(Sidecar(body={"objects": rows, "width": 640, "height": 360})).detect(b"j")
    assert [(d.cls, d.confidence) for d in found] == [("animal", 1.0)]


async def test_boxes_and_scores_that_are_not_finite_are_skipped() -> None:
    # Python's json reads NaN and Infinity, so a broken net's output parses; it must not
    # become a box (NaN passes no comparison, inf passes them all) or a score of 1.
    body = (
        '{"width": 640, "height": 360, "objects": ['
        '{"cls": "person", "score": 0.9, "box": [NaN, 0, 10, 10]},'
        '{"cls": "person", "score": 0.9, "box": [0, 0, Infinity, 10]},'
        '{"cls": "person", "score": 0.9, "box": [-Infinity, 0, 10, 10]},'
        '{"cls": "person", "score": NaN, "box": [0, 0, 10, 10]},'
        '{"cls": "vehicle", "score": 0.8, "box": [0, 0, 64, 36]}]}'
    )
    found = await _client(Sidecar(body=body)).detect(b"j")
    assert [(d.cls, d.confidence) for d in found] == [("vehicle", 0.8)]


@pytest.mark.parametrize(
    "side",
    [
        Sidecar(404, {"detail": "Not Found"}),
        Sidecar(400, {"error": "object detection is unavailable on this box: no model"}),
        Sidecar(500, b"boom"),
        Sidecar(200, b"not json"),
        Sidecar(200, {"objects": "x", "width": 640, "height": 360}),
        Sidecar(200, {"objects": [], "width": 0, "height": 360}),
        Sidecar(200, ["a list"]),
    ],
)
async def test_a_sidecar_that_cannot_answer_is_left_alone_for_a_while(side: Sidecar) -> None:
    now = [100.0]
    client = _client(side, now)
    with pytest.raises(DetectorUnavailable):
        await client.detect(b"jpeg")
    assert client.available is False
    with pytest.raises(DetectorUnavailable):
        await client.detect(b"jpeg")
    assert len(side.requests) == 1
    now[0] += RETRY_AFTER_S + 1
    with pytest.raises(DetectorUnavailable):
        await client.detect(b"jpeg")
    assert len(side.requests) == 2


async def test_a_frame_it_could_not_read_does_not_take_the_detector_down() -> None:
    side = Sidecar(400, {"error": "not a decodable image"})
    client = _client(side)
    with pytest.raises(DetectorUnavailable):
        await client.detect(b"jpeg")
    with pytest.raises(DetectorUnavailable):
        await client.detect(b"jpeg")
    assert len(side.requests) == 2 and client.available is None


async def test_no_answer_and_no_url() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = ObjectDetectClient("http://rapidocr:8000", transport=httpx.MockTransport(refuse))
    with pytest.raises(DetectorUnavailable, match="no answer"):
        await client.detect(b"jpeg")
    empty = ObjectDetectClient("")
    assert empty.available is False
    with pytest.raises(DetectorUnavailable):
        await empty.detect(b"jpeg")


def test_the_crop_is_a_square_around_the_motion() -> None:
    assert crop_for([]) is None
    crop = crop_for([Box(40, 40, 5, 20)])
    assert crop is not None
    # Square on a 16:9 picture: as wide in pixels as it is tall.
    assert crop.w * 16 / 9 == pytest.approx(crop.h, rel=0.01)
    assert crop.x <= 40 and crop.x + crop.w >= 45 and crop.y <= 40 and crop.y + crop.h >= 60
    # Held inside the picture at an edge.
    edge = crop_for([Box(95, 90, 5, 10)])
    assert edge is not None and edge.x + edge.w <= 100.01 and edge.y + edge.h <= 100.01
    # Motion over most of the picture: the whole picture goes.
    assert crop_for([Box(0, 0, 80, 90)]) is None


def test_coco_folds_into_the_rules_classes() -> None:
    mod = _sidecar()
    assert mod.fold(0) == "person"
    assert {mod.fold(i) for i in (1, 2, 3, 5, 7, 8)} == {"vehicle"}
    assert {mod.fold(i) for i in range(14, 24)} == {"animal"}
    assert mod.fold(4) is None and mod.fold(24) is None and mod.fold(79) is None


def _raw(rows: list[tuple[int, float, float, float, float, float, int, float]]) -> np.ndarray:
    """Network rows for anchors: (anchor index, cx, cy, w, h offsets, objectness, class, p)."""
    mod = _sidecar()
    raw = np.zeros((1, len(mod._GRID), 85), np.float32)
    for index, dx, dy, lw, lh, obj, cls, p in rows:
        raw[0, index, :4] = (dx, dy, lw, lh)
        raw[0, index, 4] = obj
        raw[0, index, 5 + cls] = p
    return raw


def test_decode_places_an_anchor_on_its_grid() -> None:
    mod = _sidecar()
    # Anchor 53 on the stride-8 grid (52 cells a row) is cell (1, 1): centre 8 + 0.5 * 8.
    rows = mod.decode(_raw([(53, 0.5, 0.5, 0.0, 0.0, 1.0, 0, 1.0)])[0])
    assert rows[53, :4].tolist() == pytest.approx([12.0, 12.0, 8.0, 8.0])
    assert len(mod._GRID) == 3549


def test_postprocess_scores_folds_merges_and_maps_back() -> None:
    mod = _sidecar()
    # Two overlapping anchors on one person, a car and a truck on one box (one vehicle), a
    # weak dog, and a class no rule names (a chair).
    big = 52 * 52 + 26 * 26 + 5 * 13 + 6  # a stride-32 anchor, cell (6, 5)
    raw = _raw(
        [
            (big, 0.5, 0.5, 1.0, 1.5, 0.9, 0, 0.95),
            (big + 1, -0.5, 0.5, 1.0, 1.5, 0.8, 0, 0.9),
            (200, 0.5, 0.5, 1.0, 1.0, 0.9, 2, 0.9),
            (201, -0.5, 0.5, 1.0, 1.0, 0.9, 7, 0.8),
            (400, 0.5, 0.5, 1.0, 1.0, 0.3, 16, 0.3),
            (600, 0.5, 0.5, 1.0, 1.0, 0.9, 56, 0.9),
        ]
    )
    found = mod.postprocess(raw, ratio=0.65, width=640, height=360)
    assert [f.cls for f in found] == ["person", "vehicle"]
    person = found[0]
    assert person.score == pytest.approx(0.855)
    assert person.x1 >= 0 and person.x2 <= 640 and person.y2 <= 360
    cx = (person.x1 + person.x2) / 2
    assert cx == pytest.approx((6.5 * 32) / 0.65, rel=0.01)
    assert mod.postprocess(raw, 0.65, 640, 360, min_score=0.99) == []
    assert person.as_json()["cls"] == "person" and len(person.as_json()["box"]) == 4


def test_the_letterbox_and_crop_window() -> None:
    mod = _sidecar()
    image = np.zeros((360, 640, 3), np.uint8)
    seen: list[tuple[int, int]] = []

    def resize(img: np.ndarray, w: int, h: int) -> np.ndarray:
        seen.append((w, h))
        return np.ones((h, w, 3), np.uint8)

    tensor, ratio = mod.letterbox(image, resize)
    assert tensor.shape == (1, 3, 416, 416) and tensor.dtype == np.float32
    assert ratio == pytest.approx(0.65) and seen == [(416, 234)]
    assert tensor[0, 0, 0, 0] == 1 and tensor[0, 0, 300, 0] == mod.PAD
    assert mod.crop_box(640, 360, None) == (0, 0, 640, 360)
    assert mod.crop_box(640, 360, [25, 50, 50, 50]) == (160, 180, 480, 360)
    assert mod.crop_box(640, 360, [50, 50, 0.1, 0.1]) == (0, 0, 640, 360)
    assert mod.crop_box(640, 360, [1, 2]) == (0, 0, 640, 360)


def test_detect_moves_a_cropped_box_back() -> None:
    mod = _sidecar()

    class Session:
        def get_inputs(self) -> list[types.SimpleNamespace]:
            return [types.SimpleNamespace(name="images")]

        def run(self, _out: object, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
            assert feeds["images"].shape == (1, 3, 416, 416)
            return [_raw([(53, 0.5, 0.5, 1.0, 1.0, 1.0, 0, 1.0)])]

    def resize(img: np.ndarray, w: int, h: int) -> np.ndarray:
        return np.zeros((h, w, 3), np.uint8)

    image = np.zeros((360, 640, 3), np.uint8)
    whole = mod.detect(Session(), image, resize)
    cropped = mod.detect(Session(), image, resize, crop=[50, 50, 50, 50])
    assert len(whole) == len(cropped) == 1
    assert cropped[0].x1 > whole[0].x1 and cropped[0].y1 > whole[0].y1
    assert json.dumps(cropped[0].as_json())
