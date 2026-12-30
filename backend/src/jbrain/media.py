"""Video frame sampling for `analyze_video` (docs/archive/VIDEO_ANALYSIS_PLAN.md).

The video sibling of `jbrain.transcribe`: turn a video's bytes into a short,
bounded set of still frames to hand the vision LLM, plus a probe of the clip's
duration. We shell out to the system **ffmpeg/ffprobe** (added to the worker image
and `scripts/dev-setup.sh`) rather than pull a heavyweight decode library — ffmpeg
does the decoding/scaling, and Pillow only computes the cheap dedup hash.

Sampling (owner decision, docs/archive/VIDEO_ANALYSIS_PLAN.md): K evenly-spaced frames
(≈ every 100/K percent of the clip), capped at `max_frames`, each downscaled so its
longest edge is `longest_edge`, then near-duplicate frames are dropped by a
perceptual (difference) hash so a static stretch doesn't spend the budget on
identical stills. Each kept frame carries its millisecond offset into the clip so a
later stage can align it to the transcript timeline.

Nothing here calls the LLM or touches storage — it is pure media work, run off the
event loop by the caller (a worker job).
"""

import asyncio
import contextlib
import io
import shutil
import tempfile
from collections.abc import AsyncIterator, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import structlog
from PIL import Image, ImageOps

log = structlog.get_logger()


# Input options for every ffmpeg/ffprobe read of an uploaded clip. The bytes are untrusted: a
# crafted playlist (HLS/concat) would otherwise make ffmpeg open URLs or other protocols it
# names. Local files and pipes are all these reads ever need.
INPUT_PROTOCOLS = ["-protocol_whitelist", "file,pipe"]
# The demuxers an audio or video input may be read with: a crafted upload can't then be an HLS
# or concat list that makes ffmpeg open other files on the box (as `cast/clip.py` guards).
AV_FORMATS = ["-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mp3,wav,flac,ogg,aac"]


async def run_media_proc(cmd: list[str], *, timeout_s: float) -> tuple[int | None, bytes, bytes]:
    """Run one media subprocess (ffmpeg/ffprobe) on the event loop, bounded by `timeout_s`
    and **cancel-safe**: a timeout OR a canceled turn/job `kill()`s the child promptly
    and reaps it, so no ffmpeg orphan outlives the work. This is the property the old
    blocking `subprocess.run` in a thread could not offer — a thread can't be canceled,
    so a Stop left ffmpeg running to its own timeout (DEFERRED_TOOL_CALLS_PLAN.md P1).
    Every command is still an argv-list, never a shell string (the URL/path is data).
    Returns `(returncode, stdout, stderr)`; raises `OSError` on a spawn failure and
    `TimeoutError` on the wall-clock bound (both a clean "no frames" for the caller)."""
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout_s)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode, stdout, stderr


class TranscodeError(RuntimeError):
    """ffmpeg could not produce the native-video clip. Carries ffmpeg's stderr tail, never the
    clip itself."""


# The container the native path sends. llama.cpp's server sniffs it with its own ffmpeg, and
# the engine image's Fedora ffmpeg-free carries no H.264 decoder it can be trusted to have, so
# the clip is Motion-JPEG (always in ffmpeg-free) inside Matroska.
NATIVE_VIDEO_MEDIA_TYPE = "video/x-matroska"
_TRANSCODE_TIMEOUT_S = 300.0


def _native_video_scale(max_edge: int) -> str:
    # Longest edge capped, never upscaled (the engine resizes each frame pair to its own token
    # floor, so extra pixels buy nothing), both sides even for the 4:2:0 encoder.
    keep = f"trunc(min(iw,{max_edge})/2)*2"
    keep_h = f"trunc(min(ih,{max_edge})/2)*2"
    return f"scale=w='if(gte(iw,ih),{keep},-2)':h='if(gte(iw,ih),-2,{keep_h})'"


@dataclass(frozen=True)
class NativeClip:
    """A probed clip and, when it is short enough to send whole, its transcoded body.
    `data` is None for a clip over the limit or of unknown length (the caller reads stills)."""

    seconds: float | None
    data: bytes | None


async def transcode_for_native_video(
    src: Path | str,
    *,
    max_seconds: float = 60.0,
    fps: float,
    max_edge: int = 1280,
    input_args: Sequence[str] = INPUT_PROTOCOLS,
) -> bytes:
    """The first `max_seconds` of `src` as silent Motion-JPEG in Matroska at `fps`, ready for
    an `input_video` part. Sampling here at the engine's own rate keeps the upload to the
    frames it would keep anyway. `src` is a local file, or a remote media URL whose caller
    passes that URL's own guard and header args as `input_args` (the stream path). Raises
    `TranscodeError` on any failure or timeout."""
    with tempfile.TemporaryDirectory(prefix="jbrain-nvid-") as tmp:
        out = Path(tmp) / "clip.mkv"
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            *input_args,
            "-i",
            str(src),
            "-t",
            f"{max_seconds:g}",
            "-an",
            "-vf",
            f"fps={fps:g},{_native_video_scale(max_edge)}",
            "-c:v",
            "mjpeg",
            "-q:v",
            "4",
            "-f",
            "matroska",
            str(out),
        ]
        return await _transcode(cmd, out)


async def _run_transcode(cmd: list[str]) -> None:
    try:
        rc, _, stderr = await run_media_proc(cmd, timeout_s=_TRANSCODE_TIMEOUT_S)
    except TimeoutError as exc:
        raise TranscodeError(f"transcode timed out after {_TRANSCODE_TIMEOUT_S:g}s") from exc
    except OSError as exc:
        raise TranscodeError(f"ffmpeg could not start: {exc}") from exc
    if rc != 0:
        tail = stderr.decode("utf-8", "replace")[-500:]
        raise TranscodeError(f"ffmpeg exited {rc}: {tail}")


async def _transcode(cmd: list[str], out: Path) -> bytes:
    await _run_transcode(cmd)
    data = _read_if_present(out)
    if not data:
        raise TranscodeError("ffmpeg produced no output")
    return data


def watch_clip_command(
    src: Path | str,
    out: Path | str,
    *,
    start_s: float,
    seconds: float,
    fps: int,
    max_edge: int,
    grid: int,
    max_frames: int,
    stills: bool = False,
) -> list[str]:
    """The ffmpeg argv for `watch_video`'s clip of `src`: `seconds` from `start_s`, sampled at
    `fps`, each frame capped to `max_edge`, then `grid` x `grid` consecutive frames tiled into
    one picture (1 = untiled), every output frame stretched to one second, and no more than
    `max_frames` of them, the count the caller budgeted.

    The engine samples every clip at its server-wide 1 fps (`slot_roles.VIDEO_FPS`), so a
    one-frame-per-second copy is how any other rate reaches it: the engine lands on each frame
    we chose. Tiling is what makes a small size cheaper: the engine sizes each frame pair up to
    its image token floor, so a 480 px frame alone costs what a 1080p one does, while sixteen of
    them in one 1920x1080 tile cost one frame's share. The seek and length are input options,
    so they count source time, not the stretched output's. No audio: the model cannot hear.

    `stills` writes the same pictures as numbered JPEG files (`out` is then an image2 pattern)
    for a model that takes pictures but no clip: one chain, so both see the same moments.

    `round=up` puts sample k at exactly start + k/fps, the time the model is told it shows; the
    default rounds to nearest and lands half a sample late. The times are fixed-point because
    `:g` writes 1e-05 (which ffmpeg misreads) and drops a long video's milliseconds."""
    tile = f",tile={grid}x{grid}" if grid > 1 else ""
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        *INPUT_PROTOCOLS,
        "-ss",
        f"{start_s:.3f}",
        "-t",
        f"{seconds:.3f}",
        "-i",
        str(src),
        "-an",
        "-vf",
        f"fps={fps}:round=up,{_native_video_scale(max_edge)}{tile},setpts=N/TB",
        "-r",
        "1",
        "-frames:v",
        str(max_frames),
        "-c:v",
        "mjpeg",
        "-q:v",
        "4",
        "-f",
        "image2" if stills else "matroska",
        str(out),
    ]


async def transcode_watch_clip(
    src: Path,
    *,
    start_s: float,
    seconds: float,
    fps: int,
    max_edge: int,
    grid: int,
    max_frames: int,
) -> NativeClip:
    """`watch_clip_command`'s clip of the local file `src`, with its length as sent: its frame
    count, since every frame is one second of it. Raises `TranscodeError` on any failure."""
    with tempfile.TemporaryDirectory(prefix="jbrain-watch-") as tmp:
        out = Path(tmp) / "clip.mkv"
        cmd = watch_clip_command(
            src,
            out,
            start_s=start_s,
            seconds=seconds,
            fps=fps,
            max_edge=max_edge,
            grid=grid,
            max_frames=max_frames,
        )
        data = await _transcode(cmd, out)
        frames = await probe_duration_s(out)
    return NativeClip(seconds=frames, data=data)


async def watch_stills(
    src: Path,
    *,
    start_s: float,
    seconds: float,
    fps: int,
    max_edge: int,
    grid: int,
    max_frames: int,
) -> list[bytes]:
    """`watch_clip_command`'s pictures of the local file `src` as JPEGs, in order: what
    `transcode_watch_clip` puts in a clip, for a model that takes pictures but no clip. Raises
    `TranscodeError` on any failure."""
    with tempfile.TemporaryDirectory(prefix="jbrain-watch-") as tmp:
        cmd = watch_clip_command(
            src,
            Path(tmp) / "tile_%05d.jpg",
            start_s=start_s,
            seconds=seconds,
            fps=fps,
            max_edge=max_edge,
            grid=grid,
            max_frames=max_frames,
            stills=True,
        )
        await _run_transcode(cmd)
        tiles = await asyncio.to_thread(_read_jpegs, Path(tmp), "tile_*.jpg")
    if not tiles:
        raise TranscodeError("ffmpeg produced no output")
    return tiles


@contextlib.asynccontextmanager
async def staged_video(video: bytes) -> AsyncIterator[Path]:
    """`video` as a temporary local file for ffprobe and ffmpeg, removed on exit. Written off
    the event loop: a source may be hundreds of megabytes."""
    with tempfile.TemporaryDirectory(prefix="jbrain-stage-") as tmp:
        src = Path(tmp) / "in"
        await asyncio.to_thread(src.write_bytes, video)
        yield src


async def native_clip(video: bytes, *, max_seconds: float, fps: float) -> NativeClip:
    """Probe `video` and transcode it for an `input_video` part only when its length is known
    and at most `max_seconds`. Raises `TranscodeError` when a clip that qualifies fails to
    transcode; never transcodes one that does not."""
    with tempfile.TemporaryDirectory(prefix="jbrain-nclip-") as tmp:
        src = Path(tmp) / "in"
        src.write_bytes(video)
        seconds = await probe_duration_s(src)
        if seconds is None or seconds <= 0 or seconds > max_seconds:
            return NativeClip(seconds=seconds, data=None)
        data = await transcode_for_native_video(src, max_seconds=max_seconds, fps=fps)
    return NativeClip(seconds=seconds, data=data)


def _read_if_present(path: Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _read_jpegs(tmpdir: Path, pattern: str) -> list[bytes]:
    return [path.read_bytes() for path in _sorted_jpegs(tmpdir, pattern)]


def _sorted_jpegs(tmpdir: Path, pattern: str = "frame_*.jpg") -> list[Path]:
    """The sampled JPEG output paths in order — a sync helper so the async samplers
    keep their (blocking) directory glob off an `async def` body (ruff ASYNC240)."""
    return sorted(tmpdir.glob(pattern))


# Owner-chosen defaults (docs/archive/VIDEO_ANALYSIS_PLAN.md): a bounded frame budget keeps
# the VLM cost flat regardless of clip length; 768px is the VLM-friendly longest
# edge from the research; the hash distance is the near-duplicate threshold.
DEFAULT_MAX_FRAMES = 24
DEFAULT_LONGEST_EDGE = 768
# Two 64-bit dHashes within this Hamming distance are "the same shot" → drop the
# later one. 6/64 tolerates compression noise/tiny motion without dropping real cuts.
DEFAULT_DEDUP_DISTANCE = 6
# A hard ceiling on the probed duration we trust (a corrupt header can report
# absurd values); clamps the per-frame timestamp math.
_MAX_REASONABLE_DURATION_S = 24 * 60 * 60


@dataclass(frozen=True)
class SampledFrame:
    """One sampled still: its offset into the clip and the JPEG bytes (downscaled)."""

    timestamp_ms: int
    jpeg: bytes


def ffmpeg_available() -> bool:
    """Whether both ffmpeg and ffprobe are on PATH. The feature degrades gracefully
    when they aren't (the tool/job is simply not offered), like the whisper gate."""
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


async def probe_duration_s(path: Path) -> float | None:
    """The clip's duration in seconds via ffprobe, or None if it can't be read
    (a streamed container without a header duration; the caller falls back to a
    fixed sampling rate)."""
    try:
        rc, stdout, _ = await run_media_proc(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                *INPUT_PROTOCOLS,
                str(path),
            ],
            timeout_s=60,
        )
    except (OSError, TimeoutError) as exc:
        log.info("video.probe_failed", error=str(exc))
        return None
    if rc != 0:
        return None
    try:
        seconds = float(stdout.decode("utf-8", "replace").strip())
    except ValueError:
        return None
    if seconds <= 0 or seconds > _MAX_REASONABLE_DURATION_S:
        return None
    return seconds


async def sample_frames(
    video: bytes,
    *,
    max_frames: int = DEFAULT_MAX_FRAMES,
    longest_edge: int = DEFAULT_LONGEST_EDGE,
    dedup_distance: int = DEFAULT_DEDUP_DISTANCE,
) -> list[SampledFrame]:
    """Sample up to `max_frames` evenly-spaced, downscaled, deduped JPEG frames.

    The bytes are written to a temp file (ffmpeg/ffprobe need a seekable input to
    read the duration and seek evenly). With a known duration the sampler asks
    ffmpeg for `fps = max_frames / duration` so the kept frames are one-per-bucket;
    without it (no header duration) it falls back to 1 fps capped at `max_frames`.
    Near-duplicate frames are then dropped by dHash. Returns [] when ffmpeg is
    unavailable or the clip yields no decodable frames (never raises for empty).

    Async so the ffmpeg/ffprobe legs run as cancel-safe subprocesses on the event
    loop — a canceled turn or job kills them promptly (DEFERRED_TOOL_CALLS_PLAN.md
    P1), where the old thread-offloaded blocking call left ffmpeg orphaned."""
    if not ffmpeg_available():
        log.info("video.sample_skipped", reason="ffmpeg unavailable")
        return []
    with tempfile.TemporaryDirectory(prefix="jbrain-vid-") as tmp:
        tmpdir = Path(tmp)
        src = tmpdir / "in"
        src.write_bytes(video)
        duration = await probe_duration_s(src)
        fps = _sampling_fps(duration, max_frames)
        frames = await _extract(
            src, tmpdir, fps=fps, longest_edge=longest_edge, max_frames=max_frames
        )
        if not frames:
            return []
        stamped = _stamp(frames, duration=duration, fps=fps)
        return dedup_frames(stamped, distance=dedup_distance)


async def sample_frames_at(
    video: bytes | Path, *, fps: float, longest_edge: int, max_frames: int
) -> list[SampledFrame]:
    """Every frame at a fixed rate, with no dedup: for a caller that chooses its own frames
    from the motion between them (the card scan), where even sampling would land on blur.
    A path (a stored blob's, from `BlobStore.path_for`) is read by ffmpeg in place, so a
    long clip is never held in memory. Returns [] when ffmpeg is unavailable or nothing
    decodes."""
    if not ffmpeg_available():
        log.info("video.sample_skipped", reason="ffmpeg unavailable")
        return []
    with tempfile.TemporaryDirectory(prefix="jbrain-vid-") as tmp:
        tmpdir = Path(tmp)
        if isinstance(video, Path):
            src = video
        else:
            src = tmpdir / "in"
            src.write_bytes(video)
        duration = await probe_duration_s(src)
        frames = await _extract(
            src, tmpdir, fps=fps, longest_edge=longest_edge, max_frames=max_frames
        )
        return _stamp(frames, duration=duration, fps=fps)


def _sampling_fps(duration: float | None, max_frames: int) -> float:
    """Frames/second so the whole clip yields ≈ `max_frames`. Unknown duration →
    1 fps (the `-frames:v` cap still bounds the count). Floored so a very long clip
    doesn't ask ffmpeg for an absurdly tiny, rounding-fragile rate."""
    if duration is None or duration <= 0:
        return 1.0
    return max(max_frames / duration, 0.05)


async def _extract(
    src: Path, tmpdir: Path, *, fps: float, longest_edge: int, max_frames: int
) -> list[Path]:
    """Run ffmpeg to write ≤ max_frames downscaled JPEGs; return their sorted paths.
    `scale='min(LE,iw)':-2` never upscales and keeps an even height (codec-safe)."""
    pattern = tmpdir / "frame_%05d.jpg"
    vf = f"fps={fps:.6f},scale='min({longest_edge},iw)':-2"
    try:
        rc, _, stderr = await run_media_proc(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                *INPUT_PROTOCOLS,
                "-i",
                str(src),
                "-vf",
                vf,
                "-vsync",
                "vfr",
                "-frames:v",
                str(max_frames),
                "-q:v",
                "3",
                str(pattern),
            ],
            timeout_s=600,
        )
    except (OSError, TimeoutError) as exc:
        log.warning("video.extract_failed", error=str(exc))
        return []
    if rc != 0:
        log.warning("video.extract_failed", stderr=stderr.decode("utf-8", "replace")[-500:])
        return []
    return _sorted_jpegs(tmpdir)


def _stamp(paths: list[Path], *, duration: float | None, fps: float) -> list[SampledFrame]:
    """Attach each kept frame's offset. With the fps filter, output frame i sits at
    ≈ i / fps seconds; when the duration is known we clamp the last frame to it."""
    out: list[SampledFrame] = []
    for i, p in enumerate(paths):
        seconds = i / fps if fps > 0 else 0.0
        if duration is not None:
            seconds = min(seconds, duration)
        out.append(SampledFrame(timestamp_ms=int(seconds * 1000), jpeg=p.read_bytes()))
    return out


def dedup_frames(
    frames: list[SampledFrame], *, distance: int = DEFAULT_DEDUP_DISTANCE
) -> list[SampledFrame]:
    """Drop frames whose dHash is within `distance` of the last KEPT frame — a static
    stretch collapses to one still while real cuts survive. The first frame is always
    kept. `distance <= 0` disables dedup. Public so the URL-sourced stream sampler
    (jbrain.stream) reuses the exact same perceptual dedup as the attachment path."""
    if distance <= 0 or len(frames) < 2:
        return frames
    kept: list[SampledFrame] = []
    last_hash: int | None = None
    for frame in frames:
        h = _dhash(frame.jpeg)
        if h is None:  # unreadable frame — keep it rather than guess
            kept.append(frame)
            last_hash = None
            continue
        if last_hash is not None and _hamming(h, last_hash) <= distance:
            continue
        kept.append(frame)
        last_hash = h
    return kept


def _dhash(jpeg: bytes, *, size: int = 8) -> int | None:
    """A 64-bit difference hash: grayscale → (size+1)×size, then each pixel-vs-its-
    right-neighbor comparison is one bit. Robust to scaling/compression, cheap."""
    try:
        with Image.open(io.BytesIO(jpeg)) as img:
            small = img.convert("L").resize((size + 1, size), Image.Resampling.BILINEAR)
            px = small.tobytes()  # one byte per pixel in "L" mode, row-major
    except (OSError, ValueError):
        return None
    bits = 0
    for row in range(size):
        base = row * (size + 1)
        for col in range(size):
            bits = (bits << 1) | int(px[base + col] > px[base + col + 1])
    return bits


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def total_jpeg_bytes(frames: Iterable[SampledFrame]) -> int:
    """Sum of the kept frames' JPEG sizes — for the caller's budget logging."""
    return sum(len(f.jpeg) for f in frames)


# A filmstrip cell is small, so a card thumbnail needs far less than the VLM-facing
# 768px frame; 320px keeps an inline data-URI a few KB rather than tens.
DEFAULT_THUMB_EDGE = 320


def jpeg_thumbnail(jpeg: bytes, *, max_edge: int = DEFAULT_THUMB_EDGE, quality: int = 70) -> bytes:
    """A smaller re-encoded JPEG for display — downscale so the longest edge is
    `max_edge` (never upscale). Used to inline a card thumbnail as a compact data URI
    for a source with no served thumbnail route (a stream frame). Returns the input
    unchanged if it can't be decoded (the caller still gets *some* bytes)."""
    try:
        with Image.open(io.BytesIO(jpeg)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality)
            return buf.getvalue()
    except (OSError, ValueError):
        return jpeg


#: A gallery tile is half a phone's width, about 1,100 device pixels on a dense screen, so
#: 640 wide stays sharp enough while a 20-megapixel web photo shrinks to tens of KB.
GALLERY_THUMB_WIDTH = 640
#: A tile is at most three times as tall as it is wide; a taller render (a scrolled page
#: capture) shows its top, so one tile can't fill the screen.
GALLERY_THUMB_MAX_RATIO = 3
#: Refused before decoding: Pillow only raises above ~179 MP, and a 170 MP RGBA convert is
#: ~680 MB. The same ceiling `chat_images` stores pictures under, kept here so media stays
#: free of the agent package.
GALLERY_THUMB_MAX_PIXELS = 40_000_000
#: An uncropped small version fits in this many widths: a long screenshot stays whole, only
#: narrower, and the full file is a tap away.
SMALL_MAX_RATIO = 6


class FrameUnavailable(Exception):
    """No frame this time (ffmpeg missing, slow or out of resources), so ask again later:
    unlike a None from `first_frame`, which means the file itself has none."""


# The video demuxers a first frame is read with: `AV_FORMATS` less the audio-only ones, plus
# MPEG, which the chat's upload allowlist takes (`video/mpeg`).
_VIDEO_FORMATS = ["-format_whitelist", "mov,mp4,3gp,3g2,mj2,matroska,webm,mpeg,mpegts"]


async def first_frame(src: Path) -> bytes | None:
    """A representative early frame of the local video `src` as a JPEG at most 1280 wide, for
    a tile that would otherwise fetch the video to draw one frame. None when the file yields
    no frame; raises `FrameUnavailable` when the box couldn't try. ffmpeg's `thumbnail`
    filter picks the most typical of the first 50 frames, so a fade-in from black doesn't
    become the tile; it holds all 50 decoded, so they are scaled down first (an 8K clip's
    would be gigabytes)."""
    if not ffmpeg_available():
        raise FrameUnavailable("ffmpeg unavailable")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", *INPUT_PROTOCOLS, *_VIDEO_FORMATS]
    cmd += ["-i", str(src), "-an", "-sn", "-dn"]
    cmd += ["-vf", "scale='min(1280,iw)':-2,thumbnail=50", "-frames:v", "1"]
    cmd += ["-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "pipe:1"]
    try:
        rc, out, stderr = await run_media_proc(cmd, timeout_s=30)
    except (OSError, TimeoutError) as exc:
        log.warning("video.first_frame_failed", error=str(exc))
        raise FrameUnavailable(str(exc)) from exc
    if rc != 0 or not out:
        log.info("video.first_frame_none", stderr=stderr.decode("utf-8", "replace")[-300:])
        return None
    return out


def gallery_thumbnail(
    data: bytes,
    *,
    width: int = GALLERY_THUMB_WIDTH,
    max_pixels: int = GALLERY_THUMB_MAX_PIXELS,
    crop: bool = True,
    formats: tuple[str, ...] | None = None,
) -> bytes | None:
    """A WebP tile for the image gallery, `width` wide at most (never upscaled) and cropped
    to its top `GALLERY_THUMB_MAX_RATIO` widths, or None when the bytes don't decode or are
    too big to — the caller then serves the original rather than nothing. With `crop` off
    (a chat card or a list tile, which crops with CSS) the whole picture is kept, fitted in
    `SMALL_MAX_RATIO` widths. `formats` limits which of Pillow's decoders may read it."""
    try:
        with Image.open(io.BytesIO(data), formats=formats) as img:
            if img.width * img.height > max_pixels:
                return None
            # JPEG can decode straight at a fraction of its size, which is most of the cost
            # for a multi-megapixel photo; other formats ignore the hint. Square, so both raw
            # sides stay at least `width` and a rotated photo is still wide enough upright.
            img.draft("RGB", (width, width))
            # The browser honors EXIF orientation on the full image, so the tile must too.
            upright = ImageOps.exif_transpose(img)
            out = upright.convert("RGBA" if upright.mode in ("RGBA", "LA", "P") else "RGB")
            ratio = GALLERY_THUMB_MAX_RATIO if crop else SMALL_MAX_RATIO
            if crop and out.height > out.width * ratio:
                out = out.crop((0, 0, out.width, out.width * ratio))
            out.thumbnail((width, width * ratio), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            out.save(buf, format="WEBP", quality=80, method=4)
            return buf.getvalue()
    except MemoryError:
        # A box short of memory is not a broken file: the caller must not remember it as one.
        raise
    except Exception:  # noqa: BLE001 — Pillow's plugins raise SyntaxError, struct.error,
        # EOFError and more on a malformed file; any of them means "serve the original".
        return None


# The time-lapse's encoder: H.264 in MP4, which every browser and phone plays inline.
_TIMELAPSE_TIMEOUT_S = 300.0


async def frames_to_mp4(
    jpegs: list[bytes], *, fps: int, timeout_s: float = _TIMELAPSE_TIMEOUT_S
) -> bytes:
    """Still JPEGs, in order, as one MP4 at `fps` (the Minecraft bot's time-lapse,
    MINECRAFT_BOT_PLAN §B3). The frames are the box's own renders, but they are read the
    way any picture is: an image2 input of numbered files in a temp directory, local files
    only, at `nice`, under a wall-clock cap. Raises `TranscodeError` when no video comes."""
    if not jpegs:
        raise TranscodeError("no frames")
    with tempfile.TemporaryDirectory(prefix="jbrain-lapse-") as tmp:
        root = Path(tmp)

        def stage() -> None:
            for i, data in enumerate(jpegs):
                (root / f"f_{i:05d}.jpg").write_bytes(data)

        await asyncio.to_thread(stage)
        out = root / "out.mp4"
        cmd = [
            "nice",
            "-n",
            "10",
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            *INPUT_PROTOCOLS,
            "-f",
            "image2",
            "-framerate",
            str(fps),
            "-i",
            str(root / "f_%05d.jpg"),
            "-an",
            # Even sides, which yuv420p needs; the renders already are.
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "26",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out),
        ]
        try:
            code, _out, err = await run_media_proc(cmd, timeout_s=timeout_s)
        except (OSError, TimeoutError) as exc:
            raise TranscodeError(f"ffmpeg: {type(exc).__name__}") from exc
        if code != 0 or not out.exists():
            raise TranscodeError(err.decode(errors="replace")[-300:] or "ffmpeg failed")
        return await asyncio.to_thread(out.read_bytes)
