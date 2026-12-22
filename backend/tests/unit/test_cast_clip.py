"""The MP4 a TV is cast for sound or motion (cast/clip.py), made by the real ffmpeg.

What is pinned: every clip is an MP4 with H.264 video at 1920x1080 and one AAC sound track,
whatever it came from, a still held for as long as its sound runs, and a silent video given
a silent track; a source ffmpeg can't read is a ClipError, never a half-made clip.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from jbrain.cast import clip as K

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="needs ffmpeg and ffprobe",
)


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (200, 60, 40)).save(buf, format="PNG")
    return buf.getvalue()


def _wav(seconds: float = 2.0, rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(int(seconds * rate))
            )
        )
    return buf.getvalue()


def _silent_video(seconds: int = 2, rate: int = 10) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "v.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc=size=320x240:rate={rate}:duration={seconds}",
                "-pix_fmt",
                "yuv420p",
                str(out),
            ],
            check=True,
        )
        return out.read_bytes()


def _streams(mp4: bytes) -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "c.mp4"
        src.write_bytes(mp4)
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(src)],
            check=True,
            capture_output=True,
        )
    return json.loads(out.stdout)["streams"]


def _check(mp4: bytes) -> None:
    assert mp4[4:8] == b"ftyp"
    streams = _streams(mp4)
    video = [s for s in streams if s["codec_type"] == "video"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    assert [s["codec_name"] for s in video] == ["h264"]
    assert (video[0]["width"], video[0]["height"]) == (1920, 1080)
    assert [s["codec_name"] for s in audio] == ["aac"]


def test_a_still_is_up_before_its_sound_and_held_to_its_end() -> None:
    made = asyncio.run(K.still_with_sound(_png(), _wav(2.0)))
    _check(made.data)
    assert made.seconds == pytest.approx(K.LEAD_IN_S + 2.0, abs=0.1)
    assert asyncio.run(K.duration(made.data)) == pytest.approx(K.LEAD_IN_S + 2.0, abs=0.3)


def test_a_still_is_held_past_its_sound_for_the_hold_given() -> None:
    made = asyncio.run(K.still_with_sound(_png(), _wav(1.0), hold_s=9))
    _check(made.data)
    assert made.seconds == pytest.approx(9.0)
    assert asyncio.run(K.duration(made.data)) == pytest.approx(9.0, abs=0.3)


def test_a_hold_shorter_than_the_sound_never_cuts_it() -> None:
    made = asyncio.run(K.still_with_sound(_png(), _wav(2.0), hold_s=1))
    assert made.seconds == pytest.approx(K.LEAD_IN_S + 2.0, abs=0.1)


def _peak_db(mp4: bytes, start: float, length: float) -> float:
    """The loudest sample in a stretch of the clip's sound, in dB (-91 is digital silence)."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "c.mp4"
        src.write_bytes(mp4)
        out = subprocess.run(
            ["ffmpeg", "-nostdin", "-ss", str(start), "-t", str(length), "-i", str(src)]
            + ["-af", "volumedetect", "-f", "null", "-"],
            check=True,
            capture_output=True,
        )
    line = next(x for x in out.stderr.decode().splitlines() if "max_volume" in x)
    return float(line.split("max_volume:")[1].split("dB")[0])


def test_the_sound_waits_for_the_picture_and_the_hold_is_silent() -> None:
    made = asyncio.run(K.still_with_sound(_png(), _wav(1.0), hold_s=9))
    assert _peak_db(made.data, 0, K.LEAD_IN_S - 0.3) < -80
    assert _peak_db(made.data, K.LEAD_IN_S + 0.1, 0.6) > -30
    assert _peak_db(made.data, K.LEAD_IN_S + 1.3, 2.0) < -80


def test_a_silent_video_gets_a_silent_track() -> None:
    made = asyncio.run(K.video(_silent_video(2)))
    _check(made.data)
    assert made.seconds == pytest.approx(2.0, abs=0.2)


def test_a_video_keeps_its_own_sound() -> None:
    sounded = asyncio.run(K.still_with_sound(_png(), _wav(1.5)))
    again = asyncio.run(K.video(sounded.data))
    _check(again.data)


def test_a_videos_first_frame_is_the_card_picture() -> None:
    jpeg = asyncio.run(K.first_frame(_silent_video(1)))
    assert Image.open(io.BytesIO(jpeg)).size == (1920, 1080)


def test_what_ffmpeg_cannot_read_is_refused() -> None:
    with pytest.raises(K.ClipError):
        asyncio.run(K.still_with_sound(_png(), b"not a sound"))
    with pytest.raises(K.ClipError):
        asyncio.run(K.video(b"not a video"))
    with pytest.raises(K.ClipError):
        asyncio.run(K.first_frame(b"not a video"))
    assert asyncio.run(K.duration(b"nothing")) is None


def test_a_60fps_video_is_held_to_what_the_oldest_chromecast_decodes() -> None:
    made = asyncio.run(K.video(_silent_video(1, rate=60)))
    (v,) = [s for s in _streams(made.data) if s["codec_type"] == "video"]
    assert v["profile"] == "High" and int(v["level"]) <= 41
    assert v["r_frame_rate"] == "30/1"
    (a,) = [s for s in _streams(made.data) if s["codec_type"] == "audio"]
    assert (a["channels"], a["sample_rate"]) == (2, "48000")
