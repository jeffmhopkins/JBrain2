"""RapidOCR sidecar — deterministic CPU OCR (PP-OCR via ONNX Runtime).

Four routes: POST /ocr with the raw image bytes -> {text, lines, mean_score}, POST
/detect/faces -> {faces: [{box, score}]} via YuNet, POST /detect/objects -> {objects: [{cls,
score, box}]} via YOLOX-nano (objects.py), and POST /depth -> a grayscale PNG depth map
(nearer is brighter) via Depth Anything V2 Small.
The engine LAZY-loads on the first call and UNLOADS after RAPIDOCR_IDLE_TTL_SECONDS of no
calls (the JBrain residency idiom applied to a ~15 MB engine), so an idle box pays only the
process baseline, not the loaded inference sessions. /healthz NEVER touches the engine, so a
health probe can't defeat the idle-unload. Internal-only; the api (a pinned RapidOcrClient)
is the sole caller — the sidecar holds no owner data and reasons about nothing but pixels.

**Why faces live here.** OpenCV is already pinned in this image for the OCR stack, and it
ships YuNet — a ~340 KB ONNX face detector — so the capability costs no new dependency and
no new container. It is worth having because the alternative is a vision model guessing,
and VLM grounding UNDERCOUNTS faces silently: six boxes returned for fourteen people looks
exactly like a complete answer (docs/plans/AGENT_CANVAS_PLAN.md §6.5).

**Why depth lives here.** The video helpers' 2.5D parallax needs one depth map per
picture, made once at build time. onnxruntime and OpenCV are already pinned in this image,
so the ~99 MB model is the only cost, and it loads only when a video asks for depth.

**Why the cameras' objects live here.** The same reason: onnxruntime and OpenCV are pinned in
this image, and YOLOX-nano is 3.6 MB, so the cameras' detector costs one baked file and no new
container or dependency. One CPU thread, never the GPU (docs/plans/LAN_CAMERAS_PLAN.md W3f).

docs/plans/RAPIDOCR_PLAN.md · docs/plans/AGENT_CANVAS_PLAN.md W5 · docs/plans/HTML_VIDEO_PLAN.md
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
from collections.abc import AsyncIterator
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, Request, Response

_IDLE_TTL = float(os.environ.get("RAPIDOCR_IDLE_TTL_SECONDS", "300"))
_REAP_INTERVAL = 30.0


class _LazyEngine:
    """Loads RapidOCR on first use and frees it after an idle TTL. One lock serializes
    (re)load and inference so concurrent calls never double-instantiate or unload mid-run —
    OCR is CPU-bound, so serial on a small box is the right posture anyway."""

    def __init__(self) -> None:
        self._engine: Any = None
        self._last_used = 0.0
        self._lock = asyncio.Lock()

    async def run(self, data: bytes) -> dict[str, Any]:
        async with self._lock:
            if self._engine is None:
                # Import + construct only on demand so a cold process starts light.
                from rapidocr_onnxruntime import RapidOCR

                self._engine = RapidOCR()
            self._last_used = time.monotonic()
            result = await asyncio.to_thread(self._infer, data)
            self._last_used = time.monotonic()
            return result

    def _infer(self, data: bytes) -> dict[str, Any]:
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("could not decode image")
        out, _ = self._engine(img)
        lines: list[dict[str, Any]] = []
        scores: list[float] = []
        for row in out or []:
            box, text, score = row[0], str(row[1]), float(row[2])
            lines.append(
                {"text": text, "box": [[float(x), float(y)] for x, y in box], "score": score}
            )
            scores.append(score)
        text = "\n".join(line["text"] for line in lines)
        mean = sum(scores) / len(scores) if scores else 0.0
        return {"text": text, "lines": lines, "mean_score": mean}

    async def maybe_unload(self) -> None:
        async with self._lock:
            if self._engine is not None and time.monotonic() - self._last_used > _IDLE_TTL:
                self._engine = None


class _LazyFaceDetector:
    """YuNet, loaded on first use and freed after the same idle TTL as the OCR engine.

    The model file ships inside the opencv wheel, so there is nothing to download and no
    weights volume — `cv2.data.haarcascades` is NOT used (that is the old cascade); YuNet
    is a small ONNX net loaded through `cv2.FaceDetectorYN`."""

    def __init__(self) -> None:
        self._net: Any = None
        self._last_used = 0.0
        self._lock = asyncio.Lock()

    async def run(self, data: bytes, min_score: float) -> dict[str, Any]:
        async with self._lock:
            image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("not a decodable image")
            height, width = image.shape[:2]
            if self._net is None:
                self._net = cv2.FaceDetectorYN.create(
                    _yunet_path(), "", (width, height), min_score, 0.3, 5000
                )
            else:
                self._net.setInputSize((width, height))
                self._net.setScoreThreshold(min_score)
            self._last_used = time.monotonic()
            _count, raw = self._net.detect(image)
            faces = []
            for row in raw if raw is not None else []:
                x, y, w, h = (float(v) for v in row[:4])
                # Clamp: YuNet can return a box slightly outside the frame on an edge
                # face, and a negative origin would crop to nothing downstream.
                x1, y1 = max(0.0, x), max(0.0, y)
                x2, y2 = min(float(width), x + w), min(float(height), y + h)
                if x2 <= x1 or y2 <= y1:
                    continue
                faces.append(
                    {"box": [int(x1), int(y1), int(x2), int(y2)], "score": round(float(row[14]), 4)}
                )
            return {"faces": faces, "width": width, "height": height}

    async def reap(self, ttl: float) -> None:
        async with self._lock:
            if self._net is not None and time.monotonic() - self._last_used > ttl:
                self._net = None


_YUNET_PATH = os.environ.get("YUNET_MODEL_PATH", "/app/models/face_detection_yunet.onnx")


def _yunet_path() -> str:
    """The YuNet ONNX, fetched at image build time.

    It is NOT bundled in the opencv wheel — only the `cv2.FaceDetectorYN` API is — so a
    missing file means the image was built without it. Raise a clear ValueError (which
    the route turns into a 400) rather than letting OpenCV fail obscurely, so the caller
    can fall back to model grounding and SAY it fell back."""
    import pathlib

    if pathlib.Path(_YUNET_PATH).is_file():
        return _YUNET_PATH
    raise ValueError(
        f"face detection is unavailable on this box: no YuNet model at {_YUNET_PATH}"
    )


_DEPTH_PATH = os.environ.get("DEPTH_MODEL_PATH", "/app/models/depth_anything_v2_small.onnx")
_DEPTH_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_DEPTH_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
# The model was trained at 518 px and its patch size is 14, so both sides must be multiples
# of 14; 518 on the long side keeps the CPU pass near 0.3 s.
_DEPTH_SIDE = 518
_DEPTH_OUT = 768


class _LazyDepth:
    """Depth Anything V2 Small, loaded on first use and freed after the idle TTL."""

    def __init__(self) -> None:
        self._session: Any = None
        self._last_used = 0.0
        self._lock = asyncio.Lock()

    async def run(self, data: bytes) -> bytes:
        async with self._lock:
            if self._session is None:
                import pathlib

                if not pathlib.Path(_DEPTH_PATH).is_file():
                    raise ValueError(f"depth is unavailable on this box: no model at {_DEPTH_PATH}")
                import onnxruntime

                self._session = await asyncio.to_thread(
                    onnxruntime.InferenceSession, _DEPTH_PATH, providers=["CPUExecutionProvider"]
                )
            self._last_used = time.monotonic()
            png = await asyncio.to_thread(self._infer, data)
            self._last_used = time.monotonic()
            return png

    def _infer(self, data: bytes) -> bytes:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("not a decodable image")
        h, w = image.shape[:2]
        scale = _DEPTH_SIDE / max(h, w)
        nh = max(14, round(h * scale / 14) * 14)
        nw = max(14, round(w * scale / 14) * 14)
        # Shrunk before the colour swap, so a big picture is never copied at full size.
        small = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        x = ((rgb.astype(np.float32) / 255.0 - _DEPTH_MEAN) / _DEPTH_STD).transpose(2, 0, 1)
        depth = self._session.run(None, {"pixel_values": x[None]})[0][0]
        # Relative inverse depth has no fixed scale; stretching the 1st-99th percentile to
        # 0-255 lets the page's `focus` mean the same thing on every picture.
        lo, hi = np.percentile(depth, [1, 99])
        depth = np.clip((depth - lo) / max(float(hi - lo), 1e-6), 0.0, 1.0)
        out = _DEPTH_OUT / max(h, w)
        size = (max(1, round(w * out)), max(1, round(h * out)))
        depth = cv2.resize(depth, size, interpolation=cv2.INTER_LINEAR)
        # Grown a few pixels then softened, so when the camera moves it is the background
        # behind a figure that stretches, not a torn fringe of the figure's own edge.
        depth = cv2.dilate(depth, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
        depth = cv2.GaussianBlur(depth, (0, 0), 1.5)
        ok, png = cv2.imencode(".png", (depth * 255.0 + 0.5).astype(np.uint8))
        if not ok:
            raise ValueError("could not encode the depth map")
        return png.tobytes()

    async def reap(self, ttl: float) -> None:
        async with self._lock:
            if self._session is not None and time.monotonic() - self._last_used > ttl:
                self._session = None


_OBJECT_PATH = os.environ.get("OBJECT_MODEL_PATH", "/app/models/yolox_nano.onnx")
# One thread: a camera's motion is a few calls a second at most, and a whole core per call
# would take the box's CPU from everything else for a ~20 ms gain.
_OBJECT_THREADS = int(os.environ.get("OBJECT_THREADS", "1"))


def _resize(image: np.ndarray, width: int, height: int) -> np.ndarray:
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_LINEAR)


class _LazyObjects:
    """YOLOX-nano, loaded on first use and freed after the idle TTL like the other nets."""

    def __init__(self) -> None:
        self._session: Any = None
        self._last_used = 0.0
        self._lock = asyncio.Lock()

    async def run(
        self, data: bytes, crop: list[float] | None, min_score: float
    ) -> dict[str, Any]:
        async with self._lock:
            if self._session is None:
                import pathlib

                if not pathlib.Path(_OBJECT_PATH).is_file():
                    raise ValueError(
                        f"object detection is unavailable on this box: no model at {_OBJECT_PATH}"
                    )
                import onnxruntime

                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = _OBJECT_THREADS
                options.inter_op_num_threads = 1
                self._session = await asyncio.to_thread(
                    onnxruntime.InferenceSession,
                    _OBJECT_PATH,
                    options,
                    providers=["CPUExecutionProvider"],
                )
            self._last_used = time.monotonic()
            result = await asyncio.to_thread(self._infer, data, crop, min_score)
            self._last_used = time.monotonic()
            return result

    def _infer(self, data: bytes, crop: list[float] | None, min_score: float) -> dict[str, Any]:
        import objects

        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("not a decodable image")
        started = time.perf_counter()
        found = objects.detect(self._session, image, _resize, crop=crop, min_score=min_score)
        height, width = image.shape[:2]
        return {
            "objects": [f.as_json() for f in found],
            "width": width,
            "height": height,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    async def reap(self, ttl: float) -> None:
        async with self._lock:
            if self._session is not None and time.monotonic() - self._last_used > ttl:
                self._session = None


engine = _LazyEngine()
faces_engine = _LazyFaceDetector()
depth_engine = _LazyDepth()
objects_engine = _LazyObjects()


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    async def reaper() -> None:
        while True:
            await asyncio.sleep(_REAP_INTERVAL)
            await engine.maybe_unload()
            # The face net idles out on the same schedule; an image the owner never
            # asked about again must not hold a loaded net resident.
            await faces_engine.reap(_IDLE_TTL)
            # The depth net is the heaviest of the three (~99 MB of weights), so it is
            # the one that most needs to leave once a video build is done with it.
            await depth_engine.reap(_IDLE_TTL)
            await objects_engine.reap(_IDLE_TTL)

    task = asyncio.create_task(reaper())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan)


@app.post("/ocr")
async def ocr(request: Request) -> Response:
    data = await request.body()
    if not data:
        return Response(
            content=json.dumps({"error": "empty body"}),
            status_code=400,
            media_type="application/json",
        )
    try:
        result = await engine.run(data)
    except ValueError as exc:
        return Response(
            content=json.dumps({"error": str(exc)}),
            status_code=400,
            media_type="application/json",
        )
    return Response(content=json.dumps(result), media_type="application/json")


@app.post("/detect/faces")
async def detect_faces(request: Request) -> Response:
    """Deterministic face boxes for the crop lane. Returns [] honestly when there are
    none — an empty list is a real answer, unlike a model's silent undercount."""
    data = await request.body()
    if not data:
        return Response(
            content=json.dumps({"error": "empty body"}),
            status_code=400,
            media_type="application/json",
        )
    try:
        min_score = float(request.query_params.get("min_score", "0.6"))
    except ValueError:
        min_score = 0.6
    try:
        result = await faces_engine.run(data, min_score)
    except ValueError as exc:
        return Response(
            content=json.dumps({"error": str(exc)}),
            status_code=400,
            media_type="application/json",
        )
    return Response(content=json.dumps(result), media_type="application/json")


# A camera frame is a substream JPEG of tens of KB; anything near this is not one.
_OBJECTS_MAX_BODY = 4 * 1024 * 1024


def _floats(raw: str | None) -> list[float] | None:
    if not raw:
        return None
    try:
        values = [float(v) for v in raw.split(",")]
    except ValueError:
        return None
    return values if len(values) == 4 else None


@app.post("/detect/objects")
async def detect_objects(request: Request) -> Response:
    """People, vehicles and animals in one camera frame, boxes in its own pixels. `crop`
    (x,y,w,h in percent) sends only that window to the net; `min_score` is a floor."""
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    if declared > _OBJECTS_MAX_BODY:
        return Response(
            content=json.dumps({"error": "picture too large"}),
            status_code=413,
            media_type="application/json",
        )
    data = await request.body()
    if not data or len(data) > _OBJECTS_MAX_BODY:
        return Response(
            content=json.dumps({"error": "empty body" if not data else "picture too large"}),
            status_code=400 if not data else 413,
            media_type="application/json",
        )
    try:
        min_score = float(request.query_params.get("min_score", "0.25"))
    except ValueError:
        min_score = 0.25
    try:
        result = await objects_engine.run(
            data, _floats(request.query_params.get("crop")), min_score
        )
    except ValueError as exc:
        return Response(
            content=json.dumps({"error": str(exc)}),
            status_code=400,
            media_type="application/json",
        )
    return Response(content=json.dumps(result), media_type="application/json")


# The api sends pictures of at most 25 MB; refusing more before reading keeps several large
# bodies from stacking up against the container's memory cap while one map runs.
_DEPTH_MAX_BODY = 25 * 1024 * 1024


@app.post("/depth")
async def depth(request: Request) -> Response:
    """A grayscale PNG depth map for one picture, nearer brighter, long side 768."""
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    if declared > _DEPTH_MAX_BODY:
        return Response(
            content=json.dumps({"error": "picture too large"}),
            status_code=413,
            media_type="application/json",
        )
    data = await request.body()
    if not data:
        return Response(
            content=json.dumps({"error": "empty body"}),
            status_code=400,
            media_type="application/json",
        )
    try:
        png = await depth_engine.run(data)
    except ValueError as exc:
        return Response(
            content=json.dumps({"error": str(exc)}),
            status_code=400,
            media_type="application/json",
        )
    return Response(content=png, media_type="image/png")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    # Deliberately does NOT touch the engine — a health probe must not keep it resident and
    # defeat the idle-unload.
    return {"status": "ok"}
