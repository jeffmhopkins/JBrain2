"""A person walking past a camera, end to end over a real RTSP stream: the watcher's ffmpeg
reads it, the differencer finds the motion, the detector client asks a sidecar what moved,
and the pipeline records a person event that wakes jerv.

The camera and the camaudio relay are stood in for by a second ffmpeg pushing a short video
over RTSP to the reader (which listens, as the relay would serve). The video is made here
from the committed public-domain picture (tests/fixtures/cameras/person.jpg) sliding across
a plain background, so no footage is committed. The sidecar is a mock transport that runs
the real YOLOX-nano when onnxruntime and its weights are present
(test_object_detector_model.py), and otherwise answers "a person where you cropped", so the
stream, differencing and pipeline path is checked either way. Skipped without ffmpeg.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import shutil
import socket
import subprocess
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

from jbrain.cameras.config import CameraConfig
from jbrain.cameras.motion_rules import WatchRule
from jbrain.cameras.objects import ObjectDetectClient
from jbrain.cameras.watcher import FRAME_H, FRAME_W, FfmpegFrames, MotionWatcher
from tests.unit.test_motion_pipeline import CTX, Rig
from tests.unit.test_object_detector_model import (
    PERSON_JPG,
    WEIGHTS,
    pil_resize,
    sidecar_objects,
)

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

FPS = 10
STILL_S = 1.5
WALK_S = 3.0


def _encoder() -> list[str]:
    listed = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, check=False
    ).stdout
    if "libx264" in listed:
        # What a Thingino camera sends: H.264, a keyframe a second.
        return ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", str(FPS)]
    return ["-c:v", "mpeg4", "-q:v", "4", "-g", str(FPS)]


def make_walk(path: Path) -> None:
    """A plain yard, then the figure walking across its lower half, as a short video."""
    person = np.asarray(Image.open(PERSON_JPG).convert("RGB"))
    ph, pw = person.shape[:2]
    frames: list[bytes] = []
    for i in range(int((STILL_S + WALK_S) * FPS)):
        frame = np.full((FRAME_H, FRAME_W, 3), (96, 110, 92), np.uint8)
        t = i / FPS - STILL_S
        if t >= 0:
            x = int((FRAME_W - pw) * t / WALK_S)
            frame[FRAME_H - ph - 8 : FRAME_H - 8, x : x + pw] = person
        frames.append(frame.tobytes())
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{FRAME_W}x{FRAME_H}",
            "-r",
            str(FPS),
            "-i",
            "pipe:0",
            *_encoder(),
            str(path),
        ],
        input=b"".join(frames),
        check=True,
    )


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _real_model() -> object | None:
    try:
        # Optional: the sidecar's, not the backend venv's (test_object_detector_model.py).
        ort = importlib.import_module("onnxruntime")
    except ImportError:
        return None
    if not WEIGHTS.is_file():
        return None
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    return ort.InferenceSession(str(WEIGHTS), options, providers=["CPUExecutionProvider"])


def sidecar_transport(session: object | None) -> httpx.MockTransport:
    """The rapidocr sidecar's /detect/objects, in process."""
    mod = sidecar_objects()

    def handle(request: httpx.Request) -> httpx.Response:
        image = Image.open(io.BytesIO(request.content)).convert("RGB")
        width, height = image.size
        raw = request.url.params.get("crop")
        crop = [float(v) for v in raw.split(",")] if raw else None
        if session is not None:
            bgr = np.ascontiguousarray(np.asarray(image)[..., ::-1])
            found = [f.as_json() for f in mod.detect(session, bgr, pil_resize, crop=crop)]
        else:
            x1, y1, x2, y2 = mod.crop_box(width, height, crop)
            found = [{"cls": "person", "score": 0.9, "box": [x1, y1, x2, y2]}]
        body = {"objects": found, "width": width, "height": height}
        return httpx.Response(200, content=json.dumps(body))

    return httpx.MockTransport(handle)


@pytest.mark.parametrize("model", ["stand-in", "real"])
async def test_a_person_walking_past_wakes_jerv(tmp_path: Path, model: str) -> None:
    session = _real_model() if model == "real" else None
    if model == "real" and session is None:
        pytest.skip("no onnxruntime or YOLOX-nano weights (test_object_detector_model.py)")
    video = tmp_path / "walk.mp4"
    make_walk(video)
    detector = ObjectDetectClient("http://rapidocr:8000", transport=sidecar_transport(session))
    rig = Rig(detector)  # type: ignore[arg-type]
    await rig.arm(rule=WatchRule(classes=["person"]))
    port = _free_port()
    url = f"rtsp://127.0.0.1:{port}/live"

    async def video_url(_camera: CameraConfig, _again: bool) -> str:
        return url

    async def cameras(_ctx: object) -> list[CameraConfig]:
        return rig.cameras

    watcher = MotionWatcher(
        pipeline=rig.pipeline,
        settings=rig.settings,
        zones=rig.zones,
        views=rig.views,
        cameras=cameras,
        video_url=video_url,
        ctx=CTX,
        # The reader is the RTSP server here; on the box it is go2rtc's client.
        source=FfmpegFrames(input_args=("-rtsp_flags", "listen")),
    )
    await watcher.refresh()
    assert watcher.watching == ["porch"]
    await asyncio.sleep(1.0)
    pusher = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-loglevel",
        "error",
        "-nostdin",
        "-re",
        "-i",
        str(video),
        "-c",
        "copy",
        "-f",
        "rtsp",
        "-rtsp_transport",
        "tcp",
        url,
    )
    try:
        for _ in range(150):
            await asyncio.sleep(0.1)
            if any(e.outcome == "wake" for e in rig.events.rows):
                break
    finally:
        if pusher.returncode is None:
            pusher.kill()
        await pusher.wait()
        await watcher.stop()
    woke = [e for e in rig.events.rows if e.outcome == "wake"]
    assert woke, [(e.outcome, e.reason) for e in rig.events.rows]
    event = woke[0]
    assert event.source == "stream" and event.classes[0] == "person"
    assert event.zone_name == "Path" and event.image_id is not None
    assert event.box is not None and event.box["y"] + event.box["h"] > 60
    assert detector.available is True
    # The kept still is the stream's own frame.
    assert Image.open(io.BytesIO(rig.kept[0])).size == (FRAME_W, FRAME_H)
