"""`watcher.FfmpegFrames` against a fake `ffmpeg` on PATH (a small Python script), so the
reader's own handling is checked without a real stream: stderr drained while frames flow,
its redacted tail logged on exit, a stalled stream killed and read again, and the argv it
builds."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from jbrain.cameras import watcher as watcher_mod
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.watcher import FRAME_H, FRAME_W, RETRY_S, FfmpegFrames, MotionWatcher
from tests.unit.test_motion_pipeline import CTX, Rig

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a fake ffmpeg is a script")

FRAME = FRAME_W * FRAME_H * 3

# The fake's behaviour by mode: it records its argv, then either floods stderr past any pipe
# buffer before and between its frames, or gives one frame and hangs like a stalled stream.
_FAKE = """#!{python}
import json, os, sys, time
with open({log!r}, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
mode = {mode!r}
frame = bytes({frame})
if mode == "flood":
    err = sys.stderr.buffer
    err.write(b"x" * 100_000)  # one line past the reader's limit, then many more
    err.write(b"\\n")
    for i in range(20_000):
        err.write(b"[rtsp] rtsp://camaudio:SECRET@go2rtc:8554/porch_sub: drop %d\\n" % i)
    err.flush()
    for _ in range(3):
        sys.stdout.buffer.write(frame)
        sys.stdout.buffer.flush()
        err.write(b"[rtsp] rtsp://camaudio:SECRET@go2rtc:8554/porch_sub: more\\n" * 5000)
        err.flush()
    err.write(b"the last line\\n")
elif mode == "stall":
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()
    time.sleep(60)
"""


def _fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "argv.log"
    script = bin_dir / "ffmpeg"
    script.write_text(_FAKE.format(python=sys.executable, log=str(log), mode=mode, frame=FRAME))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


def _runs(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


async def test_a_flooded_stderr_is_drained_and_its_redacted_tail_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(tmp_path, monkeypatch, "flood")
    # Undrained, the fake blocks on stderr before its first frame and this stalls instead.
    monkeypatch.setattr(watcher_mod, "STALL_S", 5.0)
    with capture_logs() as logs:
        got = [f async for f in FfmpegFrames().frames("rtsp://camaudio:SECRET@go2rtc/x")]
    assert len(got) == 3 and got[0].shape == (FRAME_H, FRAME_W, 3)
    assert not any(e["event"] == "camera.stream_stalled" for e in logs)
    ended = [e for e in logs if e["event"] == "camera.stream_ended"]
    assert len(ended) == 1
    err = ended[0]["err"]
    assert err.endswith(b"the last line\n") and len(err) <= 300
    assert b"SECRET" not in err and b"://***@go2rtc" in err


async def test_a_stalled_stream_is_killed_and_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = _fake(tmp_path, monkeypatch, "stall")
    monkeypatch.setattr(watcher_mod, "STALL_S", 0.5)
    rig = Rig()
    await rig.arm()
    asked: list[bool] = []
    slept: list[float] = []
    again = asyncio.Event()

    async def video_url(_camera: CameraConfig, put_again: bool) -> str:
        asked.append(put_again)
        return "rtsp://relay/porch_sub"

    async def sleep(s: float) -> None:
        slept.append(s)
        if len(slept) >= 2:
            again.set()
            await asyncio.Event().wait()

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
        source=FfmpegFrames(),
        sleep=sleep,
    )
    started = time.monotonic()
    with capture_logs() as logs:
        await watcher.refresh()
        await asyncio.wait_for(again.wait(), 10)
        await watcher.stop()
    # Each stall is cut at STALL_S, not at the fake's 60 s sleep.
    assert time.monotonic() - started < 10
    assert len(_runs(log)) == 2
    assert sum(e["event"] == "camera.stream_stalled" for e in logs) == 2
    # The stream gave a frame each time, so it is not put again and waits only RETRY_S.
    assert asked == [False, False] and slept == [RETRY_S, RETRY_S]


async def test_ffmpeg_decodes_on_one_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = _fake(tmp_path, monkeypatch, "none")
    assert [f async for f in FfmpegFrames().frames("rtsp://relay/x")] == []
    (argv,) = _runs(log)
    at = argv.index("-threads")
    assert argv[at + 1] == "1" and at < argv.index("-i")
