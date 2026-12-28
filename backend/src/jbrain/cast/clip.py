"""Make the one MP4 a TV is cast when a notice has sound or motion (JPANEL_CAST_PLAN.md K3).

The Default Media Receiver plays H.264 video with AAC sound in an MP4 from a link, so every
clip is made into exactly that, whatever it came from: a still frame held under a track or a
spoken announcement, or a video. A video whose picture the TV already decodes (a render from
`make_video`, most phone clips) keeps every frame as it is, only rewrapped with a fresh AAC
track; any other is re-encoded to fit a 1080p screen. `+faststart` puts the index first, so
the TV starts playing before it has the whole file.

ffmpeg needs files, as the rest of `jbrain.media` does. A still's clip is small and comes back
as bytes from a temporary folder of its own; a video's is written into the caller's folder and
comes back as that file, since a full-quality one can run to gigabytes and is streamed to the
sidecar from disk, never held in memory.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

from jbrain.media import INPUT_PROTOCOLS, probe_duration_s, run_media_proc

#: As long as the sidecar lets a clip play (deploy/cast/gate.py MAX_MEDIA_S).
MAX_SECONDS = 1800
#: Room for the encode of the longest clip on the box's CPU.
ENCODE_TIMEOUT_S = 900.0
_SCALE = (
    "scale=1920:1080:force_original_aspect_ratio=decrease,"
    "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
)
# H.264 High at level 4.1 (1080p30) is what the oldest Chromecasts decode, and AAC stereo at
# 48 kHz what every receiver plays, whatever rate a TTS or a phone recorded at.
_H264 = [
    "-c:v",
    "libx264",
    "-preset",
    "veryfast",
    "-profile:v",
    "high",
    "-level",
    "4.1",
    "-pix_fmt",
    "yuv420p",
]
_AAC_MP4 = [
    "-c:a",
    "aac",
    "-b:a",
    "192k",
    "-ac",
    "2",
    "-ar",
    "48000",
    "-movflags",
    "+faststart",
    "-f",
    "mp4",
]
_OUT = [*_H264, *_AAC_MP4]
#: What the oldest Chromecast decodes as it is (the encode above is the ceiling): a picture
#: inside all of these is copied, frame for frame, at the quality it was made at.
_COPY_CODEC = "h264"
_COPY_PROFILES = frozenset({"Constrained Baseline", "Main", "High"})
_COPY_LEVEL_MAX = 41
_COPY_PIX_FMT = "yuv420p"
_COPY_WIDTH, _COPY_HEIGHT, _COPY_FPS_MAX = 1920, 1080, 30.0


#: Inputs come from uploads too: only these demuxers may read them, so a crafted file can't
#: be an HLS or concat list that makes ffmpeg open other files on the box.
_FORMATS = [
    "-format_whitelist",
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mp3,wav,flac,ogg,aac,"
    "image2,png_pipe,jpeg_pipe,webp_pipe,gif,bmp_pipe",
]
_IN = [*INPUT_PROTOCOLS, *_FORMATS]
#: Under the sidecar's 2 GB a clip, for half an hour at most: 8 Mb/s of picture, about what
#: a streaming service sends a 1080p set. CRF 23 keeps most video well under it.
_VIDEO_RATE = ["-maxrate", "8M", "-bufsize", "16M"]


#: Silence before a still's sound. Measured on the house's sets (2026-12-22): the receiver
#: starts the sound while its screen is still black, so a spoken line began before the picture
#: was up; five seconds was the lead-in that showed the picture first.
LEAD_IN_S = 5.0


#: The pieces `cast.briefing` builds its own clip from, so both make the same kind of file.
SCALE, IN_ARGS, OUT_ARGS = _SCALE, _IN, _OUT


class ClipError(RuntimeError):
    """The clip could not be made; the message is ffmpeg's last words, never the media."""


@dataclass(frozen=True)
class Clip:
    data: bytes
    seconds: float


@dataclass(frozen=True)
class FileClip:
    """A video's clip, left in the folder the caller gave for it."""

    path: Path
    seconds: float


async def _staged(source: bytes | Path, root: Path) -> Path:
    """A source ffmpeg can open: a file as it is, bytes written under `root`."""
    if isinstance(source, Path):
        return source
    src = root / "in"
    await asyncio.to_thread(src.write_bytes, source)
    return src


async def still_with_sound(frame: bytes, sound: bytes, hold_s: float | None = None) -> Clip:
    """`frame` held on screen from LEAD_IN_S before `sound` until it ends, or for `hold_s` if
    that is longer (cut at MAX_SECONDS). The hold is silence after the sound: when the clip
    ends the TV drops to its receiver's own blank screen, so an announcement over a board
    would otherwise take the board down with its last word."""
    with tempfile.TemporaryDirectory(prefix="jbrain-castclip-") as tmp:
        root = Path(tmp)
        pic, audio, out = root / "frame", root / "sound", root / "out.mp4"
        await asyncio.to_thread(pic.write_bytes, frame)
        await asyncio.to_thread(audio.write_bytes, sound)
        seconds = await probe_duration_s(audio)
        if seconds is None:
            raise ClipError("the sound can't be read")
        seconds = min(max(LEAD_IN_S + seconds, hold_s or 0.0), MAX_SECONDS)
        lead = round(LEAD_IN_S * 1000)
        await _ffmpeg(
            [
                "-loop",
                "1",
                "-framerate",
                "2",
                *_IN,
                "-i",
                str(pic),
                *_IN,
                "-i",
                str(audio),
                "-map",
                "0:v",
                "-map",
                "1:a",
                # The track starts after the lead-in, and silence runs on past its end.
                "-af",
                f"adelay={lead}:all=1,apad",
                "-vf",
                _SCALE,
                # A still needs no more than a couple of frames a second, and the TV's
                # player keeps up with this at almost no bitrate.
                "-r",
                "2",
                "-tune",
                "stillimage",
                # Neither the looped still nor the padded track ends by itself: `-t` ends both.
                "-t",
                f"{seconds:.3f}",
                *_OUT,
                str(out),
            ]
        )
        return Clip(await asyncio.to_thread(out.read_bytes), seconds)


async def video(source: bytes | Path, root: Path) -> FileClip:
    """`source` made into the clip a TV plays, written to `root/out.mp4` (the caller's folder,
    which it removes when the clip has gone to the TVs), with a silent track added if it has
    none, so every clip plays the same way. A picture the TV decodes as it is goes out
    untouched; any other is re-encoded to 1080p30."""
    src = await _staged(source, root)
    out = root / "out.mp4"
    seconds = await probe_duration_s(src)
    if seconds is None:
        raise ClipError("the video can't be read")
    seconds = min(seconds, MAX_SECONDS)
    # The TV plays every clip the same way only if each has a sound track. The silent
    # one is endless, so `-t` is what ends the clip.
    if await _has_audio(src):
        silence: list[str] = []
        sound = "0:a:0"
    else:
        silence = ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        sound = "1:a"
    if await _tv_ready(src):
        picture = ["-c:v", "copy"]
    else:
        # At most 30 frames a second: level 4.1 holds 1080p30, and a phone's 60 fps would
        # come out at 4.2.
        picture = ["-vf", f"{_SCALE},fps=30", "-crf", "23", *_VIDEO_RATE, *_H264]
    await _ffmpeg(
        [
            *_IN,
            "-i",
            str(src),
            *silence,
            "-map",
            "0:v:0",
            "-map",
            sound,
            *picture,
            "-t",
            f"{seconds:.3f}",
            *_AAC_MP4,
            str(out),
        ]
    )
    return FileClip(out, seconds)


async def _tv_ready(path: Path) -> bool:
    """Whether the first picture stream is one the oldest Chromecast decodes as it is."""
    try:
        rc, stdout, _ = await run_media_proc(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,profile,level,pix_fmt,width,height,avg_frame_rate"
                ":stream_side_data=rotation",
                "-of",
                "json",
                *_IN,
                str(path),
            ],
            timeout_s=60,
        )
    except (OSError, TimeoutError):
        return False
    if rc != 0:
        return False
    try:
        (v,) = json.loads(stdout)["streams"]
        num, _, den = str(v["avg_frame_rate"]).partition("/")
        fps = float(num) / float(den or 1)
        # A phone's portrait clip is stored on its side with a turn to apply; a copy would
        # leave that to the receiver, so it is re-encoded upright instead.
        turned = any(int(d.get("rotation") or 0) % 360 for d in v.get("side_data_list") or [])
        return (
            not turned
            and v["codec_name"] == _COPY_CODEC
            and v["profile"] in _COPY_PROFILES
            and 0 < int(v["level"]) <= _COPY_LEVEL_MAX
            and v["pix_fmt"] == _COPY_PIX_FMT
            and 0 < int(v["width"]) <= _COPY_WIDTH
            and 0 < int(v["height"]) <= _COPY_HEIGHT
            and 0 < fps <= _COPY_FPS_MAX
        )
    except (ValueError, KeyError, TypeError, ZeroDivisionError):
        return False


async def duration(source: bytes | Path) -> float | None:
    """How long a track or video runs, held to MAX_SECONDS; None when it can't be read."""
    with tempfile.TemporaryDirectory(prefix="jbrain-castclip-") as tmp:
        seconds = await probe_duration_s(await _staged(source, Path(tmp)))
    return None if seconds is None else min(seconds, MAX_SECONDS)


async def first_frame(source: bytes | Path) -> bytes:
    """A video's opening frame as a JPEG, for the approval card."""
    with tempfile.TemporaryDirectory(prefix="jbrain-castclip-") as tmp:
        root = Path(tmp)
        src, out = await _staged(source, root), root / "poster.jpg"
        await _ffmpeg(
            [*_IN, "-i", str(src), "-frames:v", "1", "-vf", _SCALE, str(out)],
            timeout_s=60.0,
        )
        return await asyncio.to_thread(out.read_bytes)


async def _has_audio(path: Path) -> bool:
    try:
        rc, stdout, _ = await run_media_proc(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=index",
                "-of",
                "csv=p=0",
                *_IN,
                str(path),
            ],
            timeout_s=60,
        )
    except (OSError, TimeoutError):
        return False
    return rc == 0 and bool(stdout.strip())


async def _ffmpeg(args: list[str], *, timeout_s: float = ENCODE_TIMEOUT_S) -> None:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args]
    try:
        rc, _, err = await run_media_proc(cmd, timeout_s=timeout_s)
    except (OSError, TimeoutError) as exc:
        raise ClipError(type(exc).__name__) from None
    if rc != 0:
        raise ClipError(err.decode("utf-8", "replace").strip()[-300:] or f"ffmpeg exit {rc}")


ffmpeg = _ffmpeg
