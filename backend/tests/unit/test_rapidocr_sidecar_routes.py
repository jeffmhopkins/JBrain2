"""The rapidocr sidecar's routes (deploy/rapidocr/server.py, loaded by path): every picture
route refuses an oversized body, declared or streamed, and the object detector's
"unavailable" answer is the one the api's client (jbrain.cameras.objects) reads as the
detector being down, while an unreadable frame is not.

The backend venv has no OpenCV, so a stand-in `cv2` is put in when the real one is missing:
nothing here reaches an engine except a decode that fails, which the stand-in also does."""

from __future__ import annotations

import importlib.util
import sys
import types
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from jbrain.cameras.detect import DetectorUnavailable
from jbrain.cameras.objects import ObjectDetectClient

_DIR = Path(__file__).resolve().parents[3] / "deploy" / "rapidocr"
ROUTES = ["/ocr", "/detect/faces", "/faces/prints", "/depth", "/detect/objects"]
CAPS = ["_IMAGE_MAX_BODY", "_DEPTH_MAX_BODY", "_OBJECTS_MAX_BODY"]


def _load(monkeypatch: pytest.MonkeyPatch, name: str, path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # Registered before it runs: a dataclass looks its own module up while it is made.
    monkeypatch.setitem(sys.modules, name, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    try:
        import cv2  # noqa: F401  # pyright: ignore[reportMissingImports]
    except ImportError:
        stub = types.ModuleType("cv2")
        stub.imdecode = lambda *_a, **_k: None  # type: ignore[attr-defined]
        stub.IMREAD_COLOR = 1  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "cv2", stub)
    # The route imports its decode module by bare name, as it does from /app in the image.
    _load(monkeypatch, "objects", _DIR / "objects.py")
    mod = _load(monkeypatch, "rapidocr_server", _DIR / "server.py")
    for cap in CAPS:
        monkeypatch.setattr(mod, cap, 16)
    return mod


def _http(server: types.ModuleType) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=server.app), base_url="http://rapidocr"
    )


@pytest.mark.parametrize("route", ROUTES)
async def test_a_declared_body_past_the_cap_is_refused(
    server: types.ModuleType, route: str
) -> None:
    async with _http(server) as http:
        resp = await http.post(route, content=b"x" * 17)
    assert resp.status_code == 413 and resp.json() == {"error": "picture too large"}


@pytest.mark.parametrize("route", ROUTES)
async def test_a_streamed_body_past_the_cap_is_refused(
    server: types.ModuleType, route: str
) -> None:
    sent: list[httpx.Request] = []

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield b"xxxx"

    async with _http(server) as http:
        http.event_hooks["request"] = [lambda r: _record(sent, r)]
        resp = await http.post(route, content=chunks())
    assert "content-length" not in sent[0].headers
    assert resp.status_code == 413


async def _record(sent: list[httpx.Request], request: httpx.Request) -> None:
    sent.append(request)


@pytest.mark.parametrize("route", ROUTES)
async def test_an_empty_body_is_refused(server: types.ModuleType, route: str) -> None:
    async with _http(server) as http:
        resp = await http.post(route, content=b"")
    assert resp.status_code == 400 and resp.json() == {"error": "empty body"}


async def test_no_model_is_the_unavailable_the_client_takes_as_down(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "_OBJECT_PATH", str(tmp_path / "missing.onnx"))
    async with _http(server) as http:
        resp = await http.post("/detect/objects", content=b"jpeg")
    assert resp.status_code == 400 and "unavailable" in resp.json()["error"]
    client = ObjectDetectClient("http://rapidocr", transport=httpx.ASGITransport(app=server.app))
    with pytest.raises(DetectorUnavailable):
        await client.detect(b"jpeg")
    assert client.available is False


async def test_an_unreadable_frame_does_not_take_the_detector_down(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A loaded net, so the route reaches the decode, which fails on these bytes.
    monkeypatch.setattr(server.objects_engine, "_session", object())
    client = ObjectDetectClient("http://rapidocr", transport=httpx.ASGITransport(app=server.app))
    with pytest.raises(DetectorUnavailable, match="could not read"):
        await client.detect(b"jpeg")
    assert client.available is None


async def test_face_prints_are_unit_length_largest_face_first(
    server: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import numpy as np

    for name in ("_YUNET_PATH", "_SFACE_PATH"):
        path = tmp_path / f"{name}.onnx"
        path.write_bytes(b"onnx")
        monkeypatch.setattr(server, name, str(path))
    monkeypatch.setattr(server, "_IMAGE_MAX_BODY", 1024)

    def face(x: float, w: float) -> list[float]:
        return [x, 10.0, w, w, *([0.0] * 10), 0.9]

    class Det:
        def setInputSize(self, _size: object) -> None: ...  # noqa: N802 - OpenCV's name

        def detect(self, _img: object) -> tuple[int, object]:
            return 2, np.array([face(5.0, 20.0), face(-4.0, 60.0)])

    class Rec:
        def alignCrop(self, _img: object, row: object) -> object:  # noqa: N802
            return row

        def feature(self, row: object) -> object:
            # A face's print here is 3 along one axis per face size, so each is told apart.
            v = np.zeros((1, 128))
            v[0, int(np.asarray(row)[2]) % 128] = 3.0
            return v

    fake = types.SimpleNamespace(
        imdecode=lambda *_a, **_k: np.zeros((100, 200, 3), np.uint8),
        IMREAD_COLOR=1,
        FaceDetectorYN=types.SimpleNamespace(create=lambda *_a: Det()),
        FaceRecognizerSF=types.SimpleNamespace(create=lambda *_a: Rec()),
    )
    monkeypatch.setattr(server, "cv2", fake)
    async with _http(server) as http:
        resp = await http.post("/faces/prints", content=b"jpeg")
    body = resp.json()
    assert resp.status_code == 200 and (body["width"], body["height"]) == (200, 100)
    # The bigger face first, its box clamped into the frame, and every print unit length.
    assert [f["box"] for f in body["faces"]] == [[0, 10, 56, 70], [5, 10, 25, 30]]
    for f in body["faces"]:
        assert len(f["print"]) == 128 and abs(sum(x * x for x in f["print"]) - 1.0) < 1e-6
    # A big photo is shrunk before the nets see it, and its boxes come back at full size.
    fake.imdecode = lambda *_a, **_k: np.zeros((1280, 2560, 3), np.uint8)
    fake.resize = lambda img, size, **_k: np.zeros((size[1], size[0], 3), np.uint8)
    fake.INTER_AREA = 3
    async with _http(server) as http:
        body = (await http.post("/faces/prints", content=b"jpeg")).json()
    assert (body["width"], body["height"]) == (2560, 1280)
    assert body["faces"][1]["box"] == [10, 20, 50, 60]
    monkeypatch.setattr(server, "_SFACE_PATH", str(tmp_path / "missing.onnx"))
    monkeypatch.setattr(server.prints_engine, "_rec", None)
    async with _http(server) as http:
        resp = await http.post("/faces/prints", content=b"jpeg")
    assert resp.status_code == 400 and "unavailable" in resp.json()["error"]
