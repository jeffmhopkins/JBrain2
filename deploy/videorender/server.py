"""The `videorender` sidecar: an HTML project in, an MP4 out (docs/plans/HTML_VIDEO_PLAN.md).

Jerv writes a video as an animated page; HyperFrames (pinned in `package.json`) seeks every
animation to each frame's time, captures it in headless Chrome and encodes with FFmpeg. This
server is the thin, fenced wrapper the api talks to: it unpacks a project tarball into
scratch, runs the CLI one job at a time, reads the CLI's own `@hf-progress` lines for
progress, and serves the result.

**The fence is the network.** Compose puts this container on a network declared
`internal: true` that only the api shares, so it has no route off the box. HyperFrames' own
`PRODUCER_RESTRICT_PAGE_NETWORK` is a second layer: the render page reaches its own file
server and nothing private (loopback and link-local were refused when tried, so the page
cannot call this API either). The api refuses any http(s) reference before it builds a
project, so the compiler never tries to download one.

**Owner pictures and sound do reach it**, as they reach `htmlrender` through `render_html`.
What makes that acceptable is that the container can send them nowhere and forgets each job:
scratch is wiped when a new job starts, when a job is deleted, and at boot.
"""

from __future__ import annotations

import asyncio
import base64
import codecs
import contextlib
import json
import logging
import math
import os
import re
import shutil
import signal
import tarfile
import time
import uuid
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from fractions import Fraction
from html import unescape as html_unescape
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

SCRATCH = Path(os.environ.get("VIDEORENDER_SCRATCH", "/scratch"))
CLI = os.environ.get("VIDEORENDER_CLI", "/app/node_modules/.bin/hyperframes")
# A caller may ask for more or fewer capture workers per job (the debug probe measures them
# on the box without a .env edit); bounded so one job cannot start dozens of Chromes, nor more
# than the container has cores. 12 is mirrored in jbrain.api.debug_video.ProbeRequest.
MAX_WORKERS = min(12, os.cpu_count() or 4)
# 8, measured on the box (2026-12-23, 85 W): a 60 s draft took 25 s on 4 workers, 14 s on 8
# and no less on 12.
WORKERS = min(MAX_WORKERS, int(os.environ.get("VIDEORENDER_WORKERS", "8")))
# The project as uploaded: pictures, audio and clips included.
MAX_PROJECT_BYTES = int(os.environ.get("VIDEORENDER_MAX_PROJECT_MB", "1024")) * 1024 * 1024
MAX_PROJECT_FILES = 2000
# A render gets this long per second of video, plus a fixed allowance for compile and setup.
# Generous: a page this box cannot render in 20x real time has a bug, not a slow frame.
SECONDS_PER_VIDEO_SECOND = float(os.environ.get("VIDEORENDER_SECONDS_PER_VIDEO_SECOND", "20"))
BASE_TIMEOUT_S = 300.0
LINT_TIMEOUT_S = 120.0
# /lint runs `lint`, then `check` for one load of the page in Chrome, which reports a script
# that throws (`lint_report`). Contrast, the craft pass and the extra samples are left off,
# and the budget ends it well inside LINT_TIMEOUT_S: the 11-minute briefing page took 12 s.
CHECK_ARGS = [
    "check", "--json", "--no-cache", "--no-contrast", "--no-craft", "--samples", "1",
    "--budget", "90s",
]  # fmt: skip
# The runtime findings `check` raises because of the page itself; the rest of its errors are
# its own stops, not the page's (`lint_report`).
PAGE_RUNTIME_ERRORS = frozenset({"page_error"})
JBFX_ISSUE = "JBFX issue: "
SNAPSHOT_TIMEOUT_S = 240.0
MAX_SNAPSHOTS = 8
# The page declares its own length, so the sidecar bounds it: a page saying ten hours would
# otherwise get a ten-hour timeout and fill the scratch volume with frames. A length this
# cannot read (none, or set from script) counts as a minute; the disk watchdog and the
# timeout still bound that page.
MAX_VIDEO_SECONDS = float(os.environ.get("VIDEORENDER_MAX_VIDEO_SECONDS", "900"))
# Scratch shares the host's disk with the database. A render that leaves less than this free
# is stopped rather than allowed to fill it.
MIN_FREE_BYTES = int(os.environ.get("VIDEORENDER_MIN_FREE_GB", "8")) * 1024**3
# Each lint or snapshot starts its own Chrome beside a render, under one mem_limit.
MAX_ONE_SHOTS = 2
DISK_CHECK_SECONDS = 2.0
QUALITIES = {"draft": "draft", "standard": "looks"}
# A draft paints the page at a third of its size each way (640x360 for 1080p), for the owner
# to review a long video before its full render. Measured on a 60 s 1080p lyrics page: 76 s
# at standard, 29 s as a draft. The layout is the full render's exactly (`draft_scale`).
DRAFT_DIVISOR = 3
# Read by the image's patch of HyperFrames' device-scale resolver (Dockerfile.videorender).
DRAFT_SCALE_ENV = "JB_DRAFT_SCALE"
# Libraries every project gets at fixed paths, so a page loads `vendor/gsap.min.js` (and
# whichever plugins it wants) and the api never ships a copy. GSAP and d3 are pinned in our
# own package.json so core and plugins are always one version; GSAP is the release
# HyperFrames vendors, and its vendored copy is the fallback if ours is ever missing.
GSAP_PATH = "vendor/gsap.min.js"
GSAP_PLUGINS = (
    "SplitText",
    "DrawSVGPlugin",
    "MorphSVGPlugin",
    "MotionPathPlugin",
    "CustomEase",
    "CustomWiggle",
    "Physics2DPlugin",
    "TextPlugin",
    "ScrambleTextPlugin",
)
D3_PATH = "vendor/d3.min.js"
# The delivery pass (`_deliver`). HyperFrames' `looks` quality is CRF 16 with no bitrate
# ceiling: a kaleidoscope page, every pixel moving, came out 371 MB for 48 s of 1080p
# (~65 Mbps) and the owner's phone could not stream it, while a still-heavy video was ~4
# Mbps. A file over 14 Mbps at 1080p is re-encoded under a 12 Mbps peak, which phones stream
# on wifi or good LTE; CRF 20 keeps the quality where the content is easy and the peak only
# bites where it is not. Other frame sizes scale by pixel count.
DELIVERY_PIXELS = 1920 * 1080
DELIVERY_CAP_BPS = 14_000_000
DELIVERY_CRF = 20
DELIVERY_MAXRATE_BPS = 12_000_000
DELIVERY_BUFSIZE_BPS = 24_000_000
# veryfast measured 0.5-0.9 s per second of noisy 1080p30 on 4 cores (faster 0.8-1.3, medium
# 1.2-1.9) at the same size, because the peak, not the preset, sets it.
DELIVERY_PRESET = "veryfast"
# The pass may run past the render's own timeout by this much. The api follows a job for
# that timeout plus 300 s (jbrain.video.render FOLLOW_MARGIN_S), and the poster takes up to
# 60 s of the rest. A pass cut short keeps the render's own file.
DELIVERY_GRACE_S = 180.0
DELIVERY_MIN_S = 120.0
PROBE_TIMEOUT_S = 30.0
# How long a killed process group gets to be reaped before cleanup moves on without it.
KILL_WAIT_S = 10.0
FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
_GSAP_OWN = "gsap/dist/gsap.min.js"
_GSAP_GLOB = "hyperframes/dist/vendor/npm/gsap@*/dist/gsap.min.js"
_D3_OWN = "d3/dist/d3.min.js"


def _node_modules() -> Path:
    return Path(CLI).parent.parent  # node_modules/.bin/hyperframes -> node_modules


def _gsap_source() -> Path | None:
    modules = _node_modules()
    own = modules / _GSAP_OWN
    if own.is_file():
        return own
    return next(iter(sorted(modules.glob(_GSAP_GLOB))), None)


def bundled_files() -> dict[str, Path]:
    """Each bundled file present in the image, by its path in a project. Plugins come from
    beside whichever core was found, so a page can never mix two GSAP versions."""
    files: dict[str, Path] = {}
    gsap = _gsap_source()
    if gsap is not None:
        files[GSAP_PATH] = gsap
        for name in GSAP_PLUGINS:
            plugin = gsap.parent / f"{name}.min.js"
            if plugin.is_file():
                files[f"vendor/gsap/{name}.min.js"] = plugin
    d3 = _node_modules() / _D3_OWN
    if d3.is_file():
        files[D3_PATH] = d3
    return files


def _package_version(file: Path) -> str | None:
    """`<pkg>/dist/x.js` -> the package's version: HyperFrames' vendored copies carry it in the
    directory name (`gsap@3.14.2`), npm packages in their package.json."""
    package = file.parent.parent
    if "@" in package.name:
        return package.name.rpartition("@")[2]
    try:
        return str(json.loads((package / "package.json").read_text())["version"])
    except (OSError, ValueError, KeyError):
        return None


def bundled_libs() -> dict[str, object]:
    files = bundled_files()
    gsap, d3 = files.get(GSAP_PATH), files.get(D3_PATH)
    return {
        "gsap": _package_version(gsap) if gsap else None,
        "d3": _package_version(d3) if d3 else None,
        "plugins": [name for name in GSAP_PLUGINS if f"vendor/gsap/{name}.min.js" in files],
    }


# Only what the CLI needs, so nothing of ours leaks into a page's environment. Telemetry,
# update checks and optional installs off: the box is offline by design and must not try.
_CHILD_ENV_KEEP = ("PATH", "LANG", "LC_ALL", "TZ", "HYPERFRAMES_BROWSER_PATH")
_CHILD_ENV_FIXED = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "HYPERFRAMES_SKIP_SKILLS": "1",
    "HYPERFRAMES_NO_OPTIONAL_INSTALL": "1",
    "HYPERFRAMES_NO_CAPTURE_DOTENV": "1",
    "PRODUCER_RESTRICT_PAGE_NETWORK": "true",
    "PUPPETEER_SKIP_DOWNLOAD": "1",
}


@dataclass
class Job:
    id: str
    dir: Path
    fps: int
    quality: str
    workers: int = WORKERS
    state: str = "running"  # running | done | failed | cancelled
    stage: str = "starting"
    done: int = 0
    total: int = 0
    error: str = ""
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    proc: asyncio.subprocess.Process | None = None
    log_tail: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    stage_since: float = field(default_factory=time.monotonic)
    # A span render (`_plan_span`): the seconds asked for, the seconds rendered once snapped
    # to the base video's keyframes, whether they were spliced into it, and why not.
    span_ask: tuple[float, float] | None = None
    span: tuple[float, float] | None = None
    splice: SpliceBase | None = None
    span_note: str = ""

    def enter(self, stage: str) -> None:
        """Move to `stage`, adding the time since the last move to the stage being left. A
        stage the CLI comes back to (capture and encode overlap) accumulates."""
        now = time.monotonic()
        self.timings[self.stage] = self.timings.get(self.stage, 0.0) + now - self.stage_since
        self.stage, self.stage_since = stage, now

    @property
    def output(self) -> Path:
        return self.dir / "out.mp4"

    @property
    def source(self) -> Path:
        """The render's own file, kept when the delivery pass re-encoded `output` for
        streaming: the download is the full quality the owner asked for."""
        return self.dir / "source.mp4"

    @property
    def poster(self) -> Path:
        return self.dir / "poster.jpg"

    @property
    def base(self) -> Path:
        """The earlier render a span is spliced into, moved out of the project on arrival."""
        return self.dir / "base.mp4"


class JobOut(BaseModel):
    id: str
    state: str
    stage: str
    done: int
    total: int
    error: str
    elapsed_s: float
    size_bytes: int | None = None
    # Set only when a full-quality original sits beside the streaming file.
    source_bytes: int | None = None
    has_source: bool = False
    # Wall seconds in each stage so far, so a slow render says which part was slow: the frame
    # capture and its encode run together, the delivery pass after them.
    timings: dict[str, float] = {}
    # The seconds a span job rendered, whether it spliced them into the base video, and why
    # it rendered the whole page or only the clip instead.
    span: list[float] | None = None
    spliced: bool = False
    span_note: str = ""


log = logging.getLogger("videorender")
_jobs: dict[str, Job] = {}
_lock = asyncio.Lock()
_one_shots = 0


def _child_env(work: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in _CHILD_ENV_KEEP if k in os.environ}
    env.update(_CHILD_ENV_FIXED)
    # The root is read-only and /tmp a small tmpfs the CLI refuses to start on (it wants
    # ~1 GB free for frames), so HOME (its caches) is on scratch and TMPDIR is inside the
    # job's own directory, which goes when the job's files do.
    home, tmp = work / "home", work / "tmp"
    for path in (home, tmp):
        path.mkdir(parents=True, exist_ok=True)
    env["HOME"], env["TMPDIR"] = str(home), str(tmp)
    return env


async def _spawn(
    cmd: list[str], work: Path, *, extra_env: dict[str, str] | None = None, **kwargs: object
) -> asyncio.subprocess.Process:
    """The CLI in its own process group: node starts Chrome workers and ffmpeg, and a kill
    has to reach all of them, not leave them rendering into a deleted directory."""
    return await asyncio.create_subprocess_exec(
        *cmd,
        env={**_child_env(work), **(extra_env or {})},
        cwd=str(work),
        start_new_session=True,
        **kwargs,  # type: ignore[arg-type]
    )


async def _kill_group(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None:
        return
    # Even when node has exited: a Chrome or ffmpeg it started may still hold the group.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    # Bounded: a child stuck in the kernel (a dead mount) must not hang the job's cleanup.
    with contextlib.suppress(Exception):
        await asyncio.wait_for(proc.wait(), timeout=KILL_WAIT_S)


def _wipe(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def wipe_scratch() -> None:
    """Forget every job's files. Boot calls this: a job the last container was rendering is
    gone with it, and its pictures must not outlive it."""
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for child in SCRATCH.iterdir():
        if child.is_dir():
            _wipe(child)
        else:
            child.unlink(missing_ok=True)


@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    wipe_scratch()
    yield


app = FastAPI(lifespan=_lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, object]:
    busy = _busy()
    return {
        "ok": True,
        "cli": Path(CLI).exists(),
        "gsap": _gsap_source() is not None,
        "libs": bundled_libs(),
        "busy": busy is not None,
        # So a caller that lost track of a render (an api restart) can still stop it.
        "busy_job": busy.id if busy else None,
    }


def _busy() -> Job | None:
    return next((j for j in _jobs.values() if j.state == "running"), None)


async def _receive(request: Request, dest: Path) -> None:
    """Stream the request body to a tarball, refusing past the cap rather than buffering it."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with dest.open("wb") as out:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_PROJECT_BYTES:
                raise HTTPException(413, f"project over {MAX_PROJECT_BYTES // (1024 * 1024)} MB")
            out.write(chunk)
    if size == 0:
        raise HTTPException(400, "empty project")


def unpack(tar_path: Path, dest: Path) -> None:
    """Extract a project, refusing anything that is not a plain file or directory inside it.

    Python's `data` filter already rejects absolute paths, `..`, links out of the tree and
    device files; the count and size checks bound a tarball that is small on the wire but
    huge unpacked."""
    try:
        with tarfile.open(tar_path) as tar:
            members = tar.getmembers()
            if len(members) > MAX_PROJECT_FILES:
                raise HTTPException(413, f"project has over {MAX_PROJECT_FILES} files")
            if sum(m.size for m in members) > MAX_PROJECT_BYTES:
                raise HTTPException(413, "project unpacks too large")
            for m in members:
                if not (m.isfile() or m.isdir()):
                    raise HTTPException(400, f"project entry {m.name!r} is not a file")
            tar.extractall(dest, filter="data")
    except (tarfile.TarError, OSError) as exc:
        raise HTTPException(400, f"not a readable project tarball: {exc}") from exc
    index = dest / "index.html"
    if not index.is_file():
        raise HTTPException(400, "project has no index.html")
    seconds = video_seconds(index.read_text(errors="replace"))
    if seconds > MAX_VIDEO_SECONDS:
        raise HTTPException(413, f"video is {seconds:g} s; the most is {MAX_VIDEO_SECONDS:g} s")
    # The project's own file at a bundled path is never used: the image's copy replaces it,
    # and a project that blocks the path (a file where `vendor/` goes) is refused.
    for rel, source in bundled_files().items():
        target = dest / rel
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_dir():
                shutil.rmtree(target)
            target.unlink(missing_ok=True)
            shutil.copyfile(source, target)
        except OSError as exc:
            raise HTTPException(400, f"project's {rel} cannot be replaced") from exc


# The CLI's progress stages that count video frames (hyperframes 0.10.44: capture and encode;
# extract_video counts a source clip's frames and assemble seconds of audio).
FRAME_STAGES = frozenset({"capture", "encode"})


def parse_progress(line: str) -> tuple[str, int, int] | None:
    """The CLI prints `@hf-progress {"code": ..., "done": n, "total": n}` as it goes; that is a
    machine contract, unlike the bar it draws beside it."""
    if not line.startswith("@hf-progress "):
        return None
    try:
        data = json.loads(line[len("@hf-progress ") :])
        return str(data.get("code", "")), int(data.get("done", 0)), int(data.get("total", 0))
    except (ValueError, TypeError):
        return None


def video_seconds(index_html: str) -> float:
    """The root's declared `data-duration`, for the timeout. Missing or unreadable reads as a
    minute: the CLI decides the real length, this only bounds how long we wait for it."""
    match = re.search(r'data-composition-id="[^"]*"[^>]*?data-duration="([\d.]+)"', index_html)
    if match is None:
        match = re.search(r'data-duration="([\d.]+)"[^>]*?data-composition-id=', index_html)
    try:
        return float(match.group(1)) if match else 60.0
    except ValueError:
        return 60.0


_ROOT_TAG = re.compile(r"<[A-Za-z][\w-]*\b[^>]*\bdata-composition-id=[^>]*>")


def _dimension(tag: str, name: str) -> int | None:
    found = re.search(rf"""\s{name}\s*=\s*(["']?)(\d+)\1""", tag)
    return int(found.group(2)) if found else None


def draft_scale(html: str) -> float | None:
    """The device scale a draft renders at, or None for a page whose root declares no size.

    The page itself is not touched: Chrome lays it out at its own size, so `vw`, `vh`,
    `innerWidth` and every pixel come out exactly as in the full render, and only paints it
    at this scale. HyperFrames has no flag for a scale under 1 (its `--resolution` presets
    only supersample up), so the image patches its resolver to read `JB_DRAFT_SCALE`."""
    match = _ROOT_TAG.search(html)
    if match is None:
        return None
    width, height = (
        _dimension(match.group(0), "data-width"),
        _dimension(match.group(0), "data-height"),
    )
    if width is None or height is None or min(width, height) < DRAFT_DIVISOR * 2:
        return None
    # Even sides, as x264's 4:2:0 needs; half up, as the PWA's Math.round does, so the card
    # shows this very size. HyperFrames multiplies both sides by one scale and rounds, so the
    # scale is the middle of the range that rounds each side onto its own; a page shaped so
    # that no one scale lands both renders its draft full size.
    small = [max(2, math.floor(side / DRAFT_DIVISOR / 2 + 0.5) * 2) for side in (width, height)]
    low = max((small[0] - 0.5) / width, (small[1] - 0.5) / height)
    high = min((small[0] + 0.5) / width, (small[1] + 0.5) / height)
    return (low + high) / 2 if low < high else None


# ---------------------------------------------------------------------------------------------
# The finish: a grade, a vignette and grain the page declares on its root as
# `data-finish='{"grade": "warm", "grain": 0.3, "vignette": 0.4}'` and FFmpeg applies as the
# frames are encoded. Drawn in the page, Chrome's software renderer pays for them on every
# frame (a grade, vignette and grain took a 1080p capture from 117 to 198 ms a frame); here
# they run in each worker's encoder, the one encode every frame already goes through, drafts
# too, beside the capture (~20 ms a frame on one thread). The image's patch of HyperFrames
# (Dockerfile.videorender) puts FINISH_RGB_ENV ahead of its RGB->BT.709 conversion and
# FINISH_YUV_ENV after it. Read from the page text, never by running it; every filter is built
# here from clamped numbers and fixed names, so nothing a page writes reaches a filtergraph.
FINISH_RGB_ENV = "JB_FINISH_RGB"
FINISH_YUV_ENV = "JB_FINISH_YUV"
FINISH_KEYS = ("grade", "grain", "vignette")
# name -> (low, high, neutral). lift, gamma and gain also take [r, g, b], for split toning.
GRADE_RANGES: dict[str, tuple[float, float, float]] = {
    "contrast": (0.0, 3.0, 1.0),
    "saturation": (0.0, 3.0, 1.0),
    "brightness": (-1.0, 1.0, 0.0),
    "warmth": (-1.0, 1.0, 0.0),
    "tint": (-1.0, 1.0, 0.0),
    "lift": (-0.5, 0.5, 0.0),
    "gamma": (0.2, 5.0, 1.0),
    "gain": (0.2, 3.0, 1.0),
}
GRADE_CHANNELS = frozenset({"lift", "gamma", "gain"})
# A grade's `strength` takes every param that far from neutral toward its value, so a preset
# can be dialled down ("warm" at 0.4) without spelling out its params.
GRADE_STRENGTH_RANGE = (0.0, 1.0)
GRADE_PRESETS: dict[str, dict[str, object]] = {
    "neutral": {},
    "warm": {"warmth": 0.45, "saturation": 1.08, "lift": 0.02},
    "cool": {"warmth": -0.4, "saturation": 0.95, "gain": 0.98},
    # Teal shadows and warm highlights, the blockbuster look.
    "teal-orange": {
        "contrast": 1.1, "saturation": 1.15, "lift": [-0.03, 0.01, 0.06],
        "gain": [1.06, 0.99, 0.88],
    },
    "mono": {"saturation": 0.0, "contrast": 1.15},
    # Lifted blacks, softened whites and muted colour, as an old print.
    "faded": {"lift": [0.1, 0.08, 0.1], "gain": [0.95, 0.92, 0.85], "saturation": 0.78,
              "contrast": 0.92},
    "punchy": {"contrast": 1.2, "saturation": 1.35},
}  # fmt: skip
# The names JBFX.grade already uses, so a page moving its grade here keeps its word.
GRADE_ALIASES = {"noir": "mono", "vintage": "faded", "vivid": "punchy"}
# Luma noise at grain 1; the full-size render's strength, which a draft scales down (below).
GRAIN_STRENGTH = 30
GRAIN_SEED = 1847
STILL_FINISH_TIMEOUT_S = 30.0
_FINISH_ATTR = re.compile(r"""\sdata-finish\s*=\s*(?:"([^"]*)"|'([^']*)')""")


class FinishError(ValueError):
    """A page's finish that cannot be applied; the message says what to write instead."""


def _amount(value: object, name: str, low: float, high: float) -> float:
    number = None
    if isinstance(value, int | float) and not isinstance(value, bool):
        with contextlib.suppress(OverflowError):  # a 400-digit JSON integer
            number = float(value)
    if number is None or not math.isfinite(number):
        raise FinishError(f"finish {name} must be a number from {low:g} to {high:g}")
    return min(high, max(low, number))


def _grade_value(name: str, value: object) -> float | tuple[float, float, float]:
    low, high, _ = GRADE_RANGES[name]
    if name in GRADE_CHANNELS and isinstance(value, list):
        if len(value) != 3:
            raise FinishError(f"finish grade {name} takes one number or three, [r, g, b]")
        r, g, b = (_amount(v, f"grade {name}", low, high) for v in value)
        return r, g, b
    return _amount(value, f"grade {name}", low, high)


def parse_grade(value: object) -> dict[str, float | tuple[float, float, float]]:
    """A grade preset's name, or its params as an object (optionally on top of a `preset`),
    clamped into range."""
    if isinstance(value, str):
        value = {"preset": value}
    if not isinstance(value, dict):
        raise FinishError("finish grade must be a preset name or an object of grade params")
    params = dict(value)
    preset = params.pop("preset", None)
    strength = _amount(params.pop("strength", 1.0), "grade strength", *GRADE_STRENGTH_RANGE)
    if preset is not None:
        name = GRADE_ALIASES.get(str(preset), str(preset))
        if not isinstance(preset, str) or name not in GRADE_PRESETS:
            raise FinishError(
                f"finish grade preset {preset!r} is unknown; the presets are "
                + ", ".join(GRADE_PRESETS)
            )
        params = {**GRADE_PRESETS[name], **params}
    unknown = sorted(str(k) for k in params if k not in GRADE_RANGES)
    if unknown:
        raise FinishError(
            f"finish grade does not take {', '.join(unknown)}; it takes preset, strength, "
            + ", ".join(GRADE_RANGES)
        )
    return {k: _toward(k, _grade_value(k, v), strength) for k, v in params.items()}


def _toward(
    name: str, value: float | tuple[float, float, float], strength: float
) -> float | tuple[float, float, float]:
    """`value` `strength` of the way from the param's neutral."""
    if strength == 1.0:
        return value
    n = GRADE_RANGES[name][2]
    if isinstance(value, tuple):
        r, g, b = (n + (c - n) * strength for c in value)
        return r, g, b
    return n + (value - n) * strength


@dataclass(frozen=True)
class Finish:
    grade: dict[str, float | tuple[float, float, float]]
    grain: float = 0.0
    vignette: float = 0.0


def parse_finish(value: object) -> Finish | None:
    """The finish an object declares, or None when it changes nothing."""
    if not isinstance(value, dict):
        raise FinishError('data-finish must be a JSON object, e.g. {"grade": "warm"}')
    unknown = sorted(str(k) for k in value if k not in FINISH_KEYS)
    if unknown:
        raise FinishError(
            f"data-finish does not take {', '.join(unknown)}; it takes {', '.join(FINISH_KEYS)}"
        )
    grade = parse_grade(value["grade"]) if value.get("grade") is not None else {}
    finish = Finish(
        grade=grade,
        grain=_amount(value.get("grain", 0), "grain", 0.0, 1.0),
        vignette=_amount(value.get("vignette", 0), "vignette", 0.0, 1.0),
    )
    neutral = all(_channels(k, v) == (GRADE_RANGES[k][2],) * 3 for k, v in grade.items())
    return None if neutral and not finish.grain and not finish.vignette else finish


def page_finish(index_html: str) -> Finish | None:
    """The root's `data-finish`; the api writes it double-quoted (page_root.canonical_root)."""
    root = _ROOT_TAG.search(index_html)
    found = _FINISH_ATTR.search(root.group(0)) if root else None
    if found is None:
        return None
    text = html_unescape(found.group(1) if found.group(1) is not None else found.group(2))
    try:
        value = json.loads(text)
    except (ValueError, RecursionError) as exc:
        # Nesting deep enough to exhaust the parser is no finish either.
        raise FinishError(f"data-finish is not JSON: {exc}") from None
    return parse_finish(value)


def _channels(name: str, value: float | tuple[float, float, float]) -> tuple[float, ...]:
    return tuple(value) if isinstance(value, tuple) else (value,) * 3


def _n(x: float) -> str:
    return f"{x:.5f}".rstrip("0").rstrip(".") or "0"


def tone_curve(grade: dict[str, float | tuple[float, float, float]]) -> str:
    """The grade's per-channel tone curve: lutrgb, 256 entries a channel, so free per frame.
    Lift and gain set where black and white land, gamma bends the mids, contrast turns about
    mid grey, brightness offsets, and warmth and tint lean red against blue and green against
    magenta. '' when the curve is a straight line."""
    p = {k: _channels(k, grade[k]) if k in grade else (v[2],) * 3 for k, v in GRADE_RANGES.items()}
    if all(p[k] == (GRADE_RANGES[k][2],) * 3 for k in GRADE_RANGES if k != "saturation"):
        return ""
    warmth, tint = p["warmth"][0], p["tint"][0]
    lean = (1 + 0.12 * warmth + 0.05 * tint, 1 - 0.1 * tint, 1 - 0.12 * warmth + 0.05 * tint)
    curves = []
    for c, name in enumerate("rgb"):
        lift, gain, gamma = p["lift"][c], p["gain"][c], p["gamma"][c]
        x = f"max(val/255*{_n(gain - lift)}+{_n(lift)},0)"
        y = f"(pow({x},{_n(1 / gamma)})-0.5)*{_n(p['contrast'][0])}+0.5+{_n(p['brightness'][0])}"
        curves.append(f"{name}='clip(255*({y})*{_n(lean[c])},0,255)'")
    return "lutrgb=" + ":".join(curves)


def finish_filters(finish: Finish | None, scale: float = 1.0) -> tuple[str, str]:
    """(RGB part, YUV part) of the finish's filter chain, each '' when it has none.

    Only the tone curve needs RGB. The rest runs on the encoder's BT.709 YUV, where it is
    cheapest (measured at 1080p on one thread: a saturation matrix in RGB 10 ms a frame, the
    same as a chroma LUT ~0; a vignette 22 ms in RGB, 9 in 4:2:0): saturation scales the
    chroma about neutral, which is the Rec. 709 luma-keeping saturation exactly; the
    vignette; and grain on luma alone. `scale` is a draft's: each of its pixels stands for
    1/scale^2 of the full frame's, so its grain is the full render's averaged down, 1/scale
    weaker, rather than grains three times as big."""
    if finish is None:
        return "", ""
    yuv = []
    sat = finish.grade.get("saturation", 1.0)
    if isinstance(sat, float) and sat != 1.0:
        # Luma as it is: lutyuv's default clips it to TV range, greying a full-range still.
        chroma = f"'clip((val-128)*{_n(sat)}+128,0,255)'"
        yuv.append(f"lutyuv=y=val:u={chroma}:v={chroma}")
    if finish.vignette:
        # The corners darken by `vignette`: FFmpeg's falls off as cos^4 of the angle out.
        angle = math.acos(max(0.0, 1 - finish.vignette) ** 0.25)
        yuv.append(f"vignette=angle={_n(angle)}")
    if finish.grain and (strength := round(finish.grain * GRAIN_STRENGTH * scale)) > 0:
        # Seeded, so the same page makes the same grain: each encoder's stretch starts the
        # sequence again, which is invisible in moving noise and the same on every render.
        yuv.append(f"noise=c0s={strength}:c0f=t:c0_seed={GRAIN_SEED}")
    return tone_curve(finish.grade), ",".join(yuv)


def finish_env(index_html: str, scale: float | None) -> dict[str, str]:
    """The render's environment for the page's finish; raises FinishError for a bad one."""
    rgb, yuv = finish_filters(page_finish(index_html), scale or 1.0)
    return {k: v for k, v in ((FINISH_RGB_ENV, rgb), (FINISH_YUV_ENV, yuv)) if v}


def still_finish_filter(finish: Finish | None) -> str | None:
    """The same finish over a PNG still, so check_video's stills look as the render will."""
    rgb, yuv = finish_filters(finish)
    if not rgb and not yuv:
        return None
    chain = ["format=gbrp", *([rgb] if rgb else [])]
    if yuv:
        chain += [
            "scale=out_color_matrix=bt709:out_range=pc", "format=yuv444p", yuv,
            "scale=in_color_matrix=bt709:in_range=pc",
        ]  # fmt: skip
    return ",".join([*chain, "format=rgb24"])


def _still_look(index_html: Path) -> str | None:
    try:
        return still_finish_filter(page_finish(index_html.read_text(errors="replace")))
    except (OSError, FinishError, RecursionError):
        return None  # a still without its finish beats none; the render refuses a bad one


async def finish_still(png: bytes, look: str | None, work: Path) -> bytes:
    """`png` with the page's finish on it, or as it was when there is none or FFmpeg fails."""
    if look is None:
        return png
    proc = await _spawn(
        [
            FFMPEG, "-nostdin", "-loglevel", "error", "-f", "png_pipe", "-i", "-", "-vf", look,
            "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-",
        ],
        work,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        out, err = await asyncio.wait_for(proc.communicate(png), timeout=STILL_FINISH_TIMEOUT_S)
    except TimeoutError:
        await _kill_group(proc)
        return png
    if proc.returncode != 0 or not out:
        log.warning("videorender.still_finish_failed: %s", _brief(err.decode(errors="replace")))
        return png
    return out


async def _run_job(job: Job) -> None:
    project = job.dir / "project"
    html = (project / "index.html").read_text(errors="replace")
    scale = draft_scale(html) if job.quality == "draft" else None
    seconds = min(video_seconds(html), MAX_VIDEO_SECONDS)
    timeout = BASE_TIMEOUT_S + SECONDS_PER_VIDEO_SECOND * seconds
    cmd = [
        "nice", "-n", "10", CLI, "render", str(project),
        "-o", str(job.output),
        "--fps", str(job.fps),
        "--quality", QUALITIES[job.quality],
        "--workers", str(job.workers),
        "--no-wait",
        # A lint error fails the job in a second instead of a render that cannot succeed.
        "--strict",
    ]  # fmt: skip
    if scale:
        # HyperFrames' HDR compositor refuses any scale but 1, so a page holding an HDR clip
        # (an iPhone video) would fail as a draft; a review copy in SDR is the same frames.
        cmd.append("--sdr")
    watchdog: asyncio.Task[None] | None = None
    try:
        env = finish_env(html, scale)
        if env and not scale:
            # The finish rides the SDR conversion; HDR output would leave it off.
            cmd.append("--sdr")
        if scale:
            env[DRAFT_SCALE_ENV] = f"{scale:.9f}"
        if job.span_ask is not None:
            # A span renders SDR too, so a finish's `--sdr` may already be there.
            cmd += [a for a in await _plan_span(job, html) if not (a == "--sdr" and a in cmd)]
            if job.state == "cancelled":
                return
        job.proc = await _spawn(
            cmd,
            job.dir,
            extra_env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        if job.state == "cancelled":  # deleted while it was starting: _kill had no process
            await _kill(job)
            return
        watchdog = asyncio.create_task(_watch_disk(job))
        await asyncio.wait_for(_follow(job), timeout=timeout)
        code = await job.proc.wait()
        if job.state == "cancelled":
            return
        if job.error:  # stopped by the disk watchdog
            job.state = "failed"
            return
        if code != 0 or not job.output.is_file():
            job.state = "failed"
            job.error = _brief("\n".join(job.log_tail[-12:])) or f"render exited {code}"
            return
        if job.splice is not None:
            await _splice(job)
            if job.state != "running":
                return
        await _deliver(job, deadline=job.started + timeout + DELIVERY_GRACE_S)
        if job.state == "cancelled":
            return
        # The poster is a nicety; a video without one is still the video.
        try:
            await asyncio.wait_for(_make_poster(job), timeout=60)
        except (OSError, TimeoutError):
            await _kill(job)
        if job.state == "cancelled":
            return
        job.state = "done"
        job.enter("done")
    except TimeoutError:
        await _kill(job)
        if job.state != "cancelled":
            job.state = "failed"
            job.error = f"render took over {int(timeout)} s and was stopped"
    except FinishError as exc:  # the api refuses these first; this is the sidecar's own word
        job.state = "failed"
        job.error = str(exc)
    except Exception as exc:  # noqa: BLE001 - a job's failure is reported, never the server's
        await _kill(job)
        if job.state != "cancelled":
            job.state = "failed"
            job.error = repr(exc)
    finally:
        if watchdog is not None:
            watchdog.cancel()
        job.finished = time.monotonic()
        for name in ("project", "tmp", "home"):
            # Not in a thread: the state above already says the job ended, and awaiting here
            # would let a caller see that while the owner's files are still on disk.
            _wipe(job.dir / name)
        for name in SPAN_SCRATCH:
            (job.dir / name).unlink(missing_ok=True)
        if job.state == "cancelled":
            # The delete wiped it already, but it raced the dying group; this runs after.
            _wipe(job.dir)


async def _follow(job: Job) -> None:
    """Read the CLI's output in chunks, not lines: its progress bar redraws with `\r` and no
    newline, and a long render's redraws would overrun asyncio's line limit."""
    assert job.proc and job.proc.stdout
    decode = codecs.getincrementaldecoder("utf-8")(errors="replace").decode
    pending = ""
    while chunk := await job.proc.stdout.read(65536):
        pending += decode(chunk)
        *lines, pending = re.split(r"[\r\n]", pending)
        for line in lines:
            _take_line(job, line.rstrip())
        pending = pending[-65536:]
    _take_line(job, pending.rstrip())


async def _watch_disk(job: Job) -> None:
    """On a clock, not on output: ffmpeg's encode and a quiet Chrome write without printing.
    It follows the process it started beside, so the render's watch ends with the render
    rather than running on beside the delivery pass's own."""
    proc = job.proc
    while proc is not None and proc.returncode is None:
        try:
            free = shutil.disk_usage(SCRATCH).free
        except OSError:  # a failed read must not end the watch for the rest of the render
            free = MIN_FREE_BYTES
        if free < MIN_FREE_BYTES:
            job.error = f"stopped: under {MIN_FREE_BYTES // 1024**3} GB of disk left"
            await _kill_group(proc)
            return
        await asyncio.sleep(DISK_CHECK_SECONDS)


def _take_line(job: Job, line: str) -> None:
    progress = parse_progress(line)
    if progress is not None:
        job.enter(progress[0])
        # The api reads done and total as frames and the video's length from them; the last
        # stage, "assemble", counts seconds of audio instead, which made a 40 s video 40 frames.
        if progress[0] in FRAME_STAGES and progress[2] > 0:
            job.done, job.total = progress[1], progress[2]
    elif line and "█" not in line:
        job.log_tail.append(line)
        del job.log_tail[:-40]


def _brief(text: str) -> str:
    lines = [ln for ln in text.splitlines() if "error" in ln.lower() or "fail" in ln.lower()]
    return "\n".join(lines[-4:] or text.splitlines()[-4:])[:2000]


async def _kill(job: Job) -> None:
    await _kill_group(job.proc)


@dataclass(frozen=True)
class MediaInfo:
    bitrate: int
    video_codec: str
    audio_codec: str | None
    width: int
    height: int
    faststart: bool


def moov_first(path: Path) -> bool:
    """Whether the index (`moov`) comes before the media (`mdat`) among the file's top-level
    boxes: a player can only start a stream before the download ends if it does."""
    with path.open("rb") as f:
        while header := f.read(8):
            if len(header) < 8:
                return False
            size, kind = int.from_bytes(header[:4], "big"), header[4:]
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if size == 1:  # a 64-bit size follows the type
                size = int.from_bytes(f.read(8), "big")
                f.seek(size - 16, os.SEEK_CUR)
            elif size >= 8:
                f.seek(size - 8, os.SEEK_CUR)
            else:  # 0 runs to the end of the file; below 8 is corrupt
                return False
    return False


async def probe_media(path: Path, job: Job | None = None) -> MediaInfo | None:
    """The overall bitrate and codecs of an MP4, or None when ffprobe cannot read it. In its
    own process group, as every child here is, so the timeout's kill reaches it; and as the
    job's current process, so a cancel does too."""
    cmd = [
        FFPROBE, "-v", "error", "-of", "json",
        "-show_entries", "format=bit_rate,duration:stream=codec_type,codec_name,width,height",
        str(path),
    ]  # fmt: skip
    proc = await _spawn(
        cmd,
        job.dir if job is not None else path.parent,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    if job is not None:
        job.proc = proc
        if job.state == "cancelled":  # deleted while it was starting: _kill had no process
            await _kill_group(proc)
            return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=PROBE_TIMEOUT_S)
    except TimeoutError:
        await _kill_group(proc)
        return None
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(out)
        streams = data.get("streams", [])
        video = next(s for s in streams if s.get("codec_type") == "video")
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        fmt = data.get("format", {})
        bitrate = int(fmt.get("bit_rate") or 0)
        if not bitrate:
            bitrate = int(path.stat().st_size * 8 / float(fmt["duration"]))
        return MediaInfo(
            bitrate=bitrate,
            video_codec=str(video.get("codec_name", "")),
            audio_codec=str(audio["codec_name"]) if audio else None,
            width=int(video["width"]),
            height=int(video["height"]),
            faststart=moov_first(path),
        )
    except (ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError, OSError):
        return None


def delivery_command(info: MediaInfo, source: Path, target: Path) -> list[str] | None:
    """The ffmpeg command that makes `source` streamable, or None when it already is."""
    scale = info.width * info.height / DELIVERY_PIXELS
    if info.bitrate <= DELIVERY_CAP_BPS * scale and info.video_codec == "h264":
        if info.faststart:
            return None
        # Only the index moves to the front: the same bytes, a quick copy.
        codecs_args = ["-c", "copy"]
    else:
        audio = ["-c:a", "copy"] if info.audio_codec == "aac" else ["-c:a", "aac", "-b:a", "192k"]
        codecs_args = [
            "-c:v", "libx264", "-preset", DELIVERY_PRESET, "-crf", str(DELIVERY_CRF),
            "-maxrate", str(int(DELIVERY_MAXRATE_BPS * scale)),
            "-bufsize", str(int(DELIVERY_BUFSIZE_BPS * scale)),
            "-pix_fmt", "yuv420p", *audio,
        ]  # fmt: skip
    return [
        "nice", "-n", "10", FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0?", *codecs_args, "-movflags", "+faststart",
        str(target),
    ]  # fmt: skip


async def _deliver(job: Job, *, deadline: float) -> None:
    """Re-encode a render too heavy to stream, keeping its own file as `source` for the
    download, or move a light one's index to the front in place. Any failure keeps the
    render's own file as the only one: a working video beats none."""
    info = await probe_media(job.output, job)
    if job.state == "cancelled":
        return
    if info is None:
        log.warning("videorender.deliver_unprobed job=%s", job.id)
        return
    target = job.dir / "deliver.mp4"
    cmd = delivery_command(info, job.output, target)
    if cmd is None:
        return
    job.enter("deliver")
    watchdog: asyncio.Task[None] | None = None
    why = ""
    try:
        job.proc = await _spawn(
            cmd, job.dir, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        if job.state == "cancelled":
            await _kill(job)
            return
        watchdog = asyncio.create_task(_watch_disk(job))
        limit = max(DELIVERY_MIN_S, deadline - time.monotonic())
        try:
            _, err = await asyncio.wait_for(job.proc.communicate(), timeout=limit)
        except TimeoutError:
            why = f"took over {int(limit)} s"
            return
        if job.state == "cancelled":
            return
        if job.error:  # the disk watchdog stopped it
            why, job.error = job.error, ""
            return
        if job.proc.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            why = _brief(err.decode(errors="replace")) or f"ffmpeg exited {job.proc.returncode}"
            return
        if "-c:v" in cmd:
            os.replace(job.output, job.source)
        try:
            os.replace(target, job.output)
        except OSError:
            if job.source.is_file():
                os.replace(job.source, job.output)
            raise
    except Exception as exc:  # noqa: BLE001 - the render's file still stands
        if job.state != "cancelled":
            why = repr(exc)
    finally:
        if watchdog is not None:
            watchdog.cancel()
        await _kill(job)
        target.unlink(missing_ok=True)
        if why:
            log.warning("videorender.deliver_failed job=%s: %s", job.id, why)
            job.log_tail.append(f"delivery pass skipped: {why}")


async def _make_poster(job: Job) -> None:
    """A still a third of the way in: past any fade from black, before any fade out."""
    # Each is the job's current process, in its own group, so a cancel or the timeout ends it.
    job.proc = await _spawn(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
            str(job.output),
        ],
        job.dir,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    out, _ = await job.proc.communicate()
    if job.state == "cancelled":
        return
    try:
        at = max(0.0, float(out.decode().strip()) / 3)
    except ValueError:
        at = 0.0
    job.proc = await _spawn(
        [
            "ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{at:.3f}",
            "-i", str(job.output), "-frames:v", "1", "-q:v", "3", str(job.poster),
        ],
        job.dir,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    if job.state == "cancelled":  # deleted while it was starting
        await _kill(job)
        return
    await job.proc.wait()


# --- Span renders -----------------------------------------------------------------------
#
# A page's frames are a function of time alone, so after a revision that changed only part
# of a video, only that part is rendered again and spliced into the earlier render. The api
# sends the earlier render's own file inside the project tarball (SPLICE_BASE) with the span
# in seconds; with no base, the span is rendered alone, as a short clip to review. The span
# is widened to the base's keyframes on either side, so the base is cut by copy and every
# frame outside the span is the base's own, bit for bit. The sound is cut at the same frame
# times and encoded once over the whole video (seconds of work), so no AAC frame straddles
# a seam.

SPLICE_BASE = "_jb_base.mp4"
SPAN_SCRATCH = ("base.mp4", "span.mp4", "splice.txt", "spliced.mp4")
SPLICE_TIMEOUT_S = 300.0
_SPLICE_AUDIO = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
SPLICE_MISMATCH = (
    "the span came out encoded unlike the earlier video, so it could not be spliced into it;"
    " render the page whole"
)


@dataclass(frozen=True)
class SpliceBase:
    """The earlier render, as much of it as a splice needs: its frames, which of them are
    keyframes and at what exact time, and what its stream looks like."""

    frames: int
    # Frame index -> the keyframe's presentation and decoding times in seconds, exactly.
    keyframes: dict[int, tuple[Fraction, Fraction]]
    width: int
    height: int
    fps: Fraction
    pix_fmt: str
    codec: str
    extradata: str
    has_audio: bool


async def _probe_output(cmd: list[str], job: Job, path: Path) -> bytes | None:
    """An ffprobe as the job's current process, so a cancel or the timeout ends it."""
    proc = await _spawn(
        cmd, job.dir, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    job.proc = proc
    if job.state == "cancelled":
        await _kill_group(proc)
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=PROBE_TIMEOUT_S)
    except TimeoutError:
        await _kill_group(proc)
        return None
    return out if proc.returncode == 0 else None


def _streams_cmd(path: Path) -> list[str]:
    return [
        FFPROBE, "-v", "error", "-of", "json", "-show_data", "-show_entries",
        "stream=codec_type,codec_name,width,height,r_frame_rate,time_base,pix_fmt,extradata",
        str(path),
    ]  # fmt: skip


def _packets_cmd(path: Path) -> list[str]:
    return [
        FFPROBE, "-v", "error", "-select_streams", "v:0", "-of", "csv=p=0",
        "-show_entries", "packet=pts,dts,flags", str(path),
    ]  # fmt: skip


def read_streams(out: bytes) -> dict[str, object] | None:
    """The video stream's shape and whether there is sound, from `_streams_cmd`'s JSON."""
    try:
        streams = json.loads(out).get("streams", [])
        video = next(s for s in streams if s.get("codec_type") == "video")
        return {
            "codec": str(video.get("codec_name", "")),
            "width": int(video["width"]),
            "height": int(video["height"]),
            "fps": Fraction(str(video["r_frame_rate"])),
            "time_base": Fraction(str(video["time_base"])),
            "pix_fmt": str(video.get("pix_fmt", "")),
            "extradata": str(video.get("extradata", "")),
            "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        }
    except (ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError):
        return None


def read_keyframes(
    out: bytes, time_base: Fraction, fps: Fraction
) -> tuple[int, dict[int, tuple[Fraction, Fraction]]] | None:
    """The frame count and each keyframe's index and exact times, from `_packets_cmd`. One
    packet per frame; an index is its time in frames, since packets come in decode order."""
    keys: dict[int, tuple[Fraction, Fraction]] = {}
    frames = 0
    try:
        for row in out.decode().split():
            pts, dts, flags = row.split(",")[:3]
            frames += 1
            if "K" in flags:
                at = int(pts) * time_base
                keys[round(at * fps)] = (at, int(dts) * time_base)
    except ValueError:
        return None
    return (frames, keys) if frames and 0 in keys else None


async def probe_base(path: Path, job: Job) -> SpliceBase | None:
    streams = await _probe_output(_streams_cmd(path), job, path)
    info = read_streams(streams) if streams is not None else None
    if info is None or job.state == "cancelled":
        return None
    fps, time_base = info["fps"], info["time_base"]
    assert isinstance(fps, Fraction) and isinstance(time_base, Fraction)
    packets = await _probe_output(_packets_cmd(path), job, path)
    counted = read_keyframes(packets, time_base, fps) if packets is not None else None
    if counted is None:
        return None
    return SpliceBase(
        frames=counted[0],
        keyframes=counted[1],
        width=int(str(info["width"])),
        height=int(str(info["height"])),
        fps=fps,
        pix_fmt=str(info["pix_fmt"]),
        codec=str(info["codec"]),
        extradata=str(info["extradata"]),
        has_audio=bool(info["has_audio"]),
    )


def base_mismatch(base: SpliceBase, html: str, fps: int) -> str:
    """Why `base` cannot be the earlier render of this page at this frame rate, or "" when
    it can: a splice into a video of another size, rate or length would be a broken file."""
    match = _ROOT_TAG.search(html)
    size = (
        (_dimension(match.group(0), "data-width"), _dimension(match.group(0), "data-height"))
        if match
        else (None, None)
    )
    if base.codec != "h264" or base.pix_fmt != "yuv420p":
        return f"the earlier video is {base.codec} {base.pix_fmt}, not 8-bit H.264"
    if size != (base.width, base.height):
        return f"the earlier video is {base.width}x{base.height} and the page is not"
    if base.fps != fps:
        return f"the earlier video runs at {base.fps} fps, this render at {fps}"
    frames = round(video_seconds(html) * fps)
    if base.frames != frames:
        return f"the earlier video has {base.frames} frames and the page {frames}"
    return ""


def snap_span(keyframes: Iterable[int], frames: int, first: int, last: int) -> tuple[int, int]:
    """Frames [first, last) widened to the base's keyframes: a cut by copy can only begin a
    stretch of the base at a keyframe, and the span's own encode begins with one."""
    keys = sorted(keyframes)
    start = max(k for k in keys if k <= first)
    end = min((k for k in keys if k >= last), default=frames)
    return start, min(end, frames)


def span_args(first: int, last: int, fps: int) -> list[str]:
    # HyperFrames rounds a time to its nearest frame, so six places land on the frame meant.
    return ["--start", f"{first / fps:.6f}", "--end", f"{last / fps:.6f}"]


def _us(at: Fraction, *, up: bool) -> str:
    """A time in whole microseconds, the concat demuxer's resolution, rounded to the side
    that keeps the keyframe at `at` out of the stretch before it and in the one after."""
    micros = max(0, math.ceil(at * 1_000_000) if up else math.floor(at * 1_000_000))
    return f"{micros // 1_000_000}.{micros % 1_000_000:06d}"


def concat_list(base: SpliceBase, first: int, last: int) -> str:
    """The concat demuxer's script: the base up to the span, the span, the base after it.

    The demuxer ends a file at a decoding time, and with B-frames a keyframe decodes before
    it shows, so the base's first stretch ends at the keyframe's decoding time. Each stretch
    states its length in frames, or the demuxer would take it from those cut points and
    shift what follows by the B-frame delay."""
    lines = ["ffconcat version 1.0"]
    if first > 0:
        lines += [
            "file base.mp4",
            f"outpoint {_us(base.keyframes[first][1], up=False)}",
            f"duration {_us(first / base.fps, up=False)}",
        ]
    lines += ["file span.mp4", f"duration {_us((last - first) / base.fps, up=False)}"]
    if last < base.frames:
        lines += ["file base.mp4", f"inpoint {_us(base.keyframes[last][0], up=True)}"]
    return "\n".join(lines) + "\n"


def _seconds(at: Fraction) -> str:
    return f"{float(at):.6f}"


def splice_audio_graph(
    base: SpliceBase, span_has_audio: bool, first: int, last: int
) -> str | None:
    """The sound of the spliced video as a filter graph over inputs 1 (base) and 2 (span),
    cut at the frame times the picture is cut at; None when neither has any. A side without
    sound is silence for its stretch, so a page that gained or lost its track still lines up."""
    if not base.has_audio and not span_has_audio:
        return None
    fps = base.fps
    pieces: list[tuple[str | None, Fraction, Fraction]] = []
    if first > 0:
        pieces.append(("1:a" if base.has_audio else None, Fraction(0), first / fps))
    pieces.append(("2:a" if span_has_audio else None, Fraction(0), (last - first) / fps))
    if last < base.frames:
        pieces.append(("1:a" if base.has_audio else None, last / fps, base.frames / fps))
    chains = []
    for n, (source, start, end) in enumerate(pieces):
        length = _seconds(end - start)
        head = (
            f"[{source}]atrim=start={_seconds(start)}:end={_seconds(end)},asetpts=PTS-STARTPTS"
            if source
            else f"anullsrc=r=48000:cl=stereo,atrim=duration={length}"
        )
        chains.append(f"{head},{_SPLICE_AUDIO},apad=whole_dur={length}[s{n}]")
    joined = "".join(f"[s{n}]" for n in range(len(pieces)))
    return ";".join(chains) + f";{joined}concat=n={len(pieces)}:v=0:a=1[a]"


def splice_command(job_dir: Path, graph: str | None, target: Path) -> list[str]:
    audio = (
        ["-filter_complex", graph, "-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
        if graph
        else ["-an"]
    )
    return [
        "nice", "-n", "10", FFMPEG, "-nostdin", "-loglevel", "error", "-y",
        "-f", "concat", "-i", str(job_dir / "splice.txt"),
        "-i", str(job_dir / "base.mp4"), "-i", str(job_dir / "span.mp4"),
        "-map", "0:v:0", "-c:v", "copy", *audio, "-movflags", "+faststart", str(target),
    ]  # fmt: skip


def span_query(start_s: object, end_s: object) -> tuple[float, float] | None:
    given = [float(t) for t in (start_s, end_s) if isinstance(t, int | float)]
    if not given:
        return None
    if len(given) == 1 or given[1] <= given[0]:
        raise HTTPException(422, "a span is start_s and end_s, end after start")
    return given[0], given[1]


def _take_base(job: Job) -> None:
    """Move a sent base video out of the project, where the page's file server would serve it
    and the CLI would count it as the page's own."""
    sent = job.dir / "project" / SPLICE_BASE
    if not sent.exists():
        return
    if not sent.is_file() or job.span_ask is None or job.quality != "standard":
        raise HTTPException(422, "a base video comes with a span, at standard quality")
    os.replace(sent, job.base)


async def _plan_span(job: Job, html: str) -> list[str]:
    """The CLI's range flags for a span job, and whether it splices. A base that cannot take
    the span renders the whole page instead, saying why in `span_note`."""
    assert job.span_ask is not None
    fps = job.fps
    first, last = (round(t * fps) for t in job.span_ask)
    last = min(max(last, first + 1), round(video_seconds(html) * fps))
    if not job.base.is_file():
        job.span = (first / fps, last / fps)
        return span_args(first, last, fps)
    job.enter("probe")
    base = await probe_base(job.base, job)
    why = "the earlier video could not be read" if base is None else base_mismatch(base, html, fps)
    if base is None or why:
        job.span_note = f"rendered whole: {why}"
        return []
    first, last = snap_span(base.keyframes, base.frames, first, last)
    if first == 0 and last >= base.frames:
        job.span_note = "rendered whole: the span reached the video's first and last keyframes"
        return []
    job.splice, job.span = base, (first / fps, last / fps)
    # The base was checked as SDR; the span must be too, or the two will not join.
    return [*span_args(first, last, fps), "--sdr"]


async def _splice(job: Job) -> None:
    """Join the rendered span into the base, or fail the job: the span alone is not the
    video that was asked for."""
    base = job.splice
    assert base is not None and job.span is not None
    job.enter("splice")
    span, target = job.dir / "span.mp4", job.dir / "spliced.mp4"
    first, last = (round(t * job.fps) for t in job.span)
    os.replace(job.output, span)
    streams = await _probe_output(_streams_cmd(span), job, span)
    if job.state == "cancelled":
        return
    info = read_streams(streams) if streams is not None else None
    if info is None or info["extradata"] != base.extradata or info["fps"] != base.fps:
        job.state, job.error = "failed", SPLICE_MISMATCH
        return
    (job.dir / "splice.txt").write_text(concat_list(base, first, last))
    graph = splice_audio_graph(base, bool(info["has_audio"]), first, last)
    job.proc = await _spawn(
        splice_command(job.dir, graph, target),
        job.dir,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    if job.state == "cancelled":
        await _kill(job)
        return
    try:
        _, err = await asyncio.wait_for(job.proc.communicate(), timeout=SPLICE_TIMEOUT_S)
    except TimeoutError:
        await _kill(job)
        job.state, job.error = "failed", f"the splice took over {int(SPLICE_TIMEOUT_S)} s"
        return
    if job.state == "cancelled":
        return
    if job.proc.returncode != 0 or not target.is_file():
        job.state = "failed"
        job.error = _brief(err.decode(errors="replace")) or "the splice failed"
        return
    # Every frame of the base's length, or a seam dropped or doubled one.
    packets = await _probe_output(_packets_cmd(target), job, target)
    if job.state == "cancelled":
        return
    if packets is None or len(packets.split()) != base.frames:
        job.state, job.error = "failed", SPLICE_MISMATCH
        return
    os.replace(target, job.output)
    job.done = job.total = base.frames


def _timings(job: Job, end: float) -> dict[str, float]:
    spent = dict(job.timings)
    if job.stage != "done":  # the stage it is in, or the one it stopped in
        spent[job.stage] = spent.get(job.stage, 0.0) + max(0.0, end - job.stage_since)
    return {stage: round(seconds, 1) for stage, seconds in spent.items()}


def _out(job: Job) -> JobOut:
    end = job.finished or time.monotonic()
    size = job.output.stat().st_size if job.state == "done" and job.output.is_file() else None
    source = job.source.stat().st_size if size is not None and job.source.is_file() else None
    return JobOut(
        id=job.id,
        state=job.state,
        stage=job.stage,
        done=job.done,
        total=job.total,
        error=job.error,
        elapsed_s=round(end - job.started, 1),
        size_bytes=size,
        source_bytes=source,
        has_source=source is not None,
        timings=_timings(job, end),
        span=list(job.span) if job.span else None,
        spliced=job.splice is not None and job.span is not None,
        span_note=job.span_note,
    )


def _forget_finished() -> None:
    """One job's files at a time: starting a new job drops every finished one."""
    for job_id, job in list(_jobs.items()):
        if job.state != "running":
            _wipe(job.dir)
            del _jobs[job_id]


@app.post("/jobs", status_code=202)
async def start_job(
    request: Request,
    fps: int = Query(30, ge=1, le=60),
    quality: str = Query("standard"),
    workers: int | None = Query(None, ge=1, le=MAX_WORKERS),
    start_s: float | None = Query(None, ge=0, le=MAX_VIDEO_SECONDS),
    end_s: float | None = Query(None, gt=0, le=MAX_VIDEO_SECONDS),
) -> JobOut:
    if quality not in QUALITIES:
        raise HTTPException(422, f"quality must be one of {sorted(QUALITIES)}")
    span = span_query(start_s, end_s)
    async with _lock:
        if _busy() is not None:
            raise HTTPException(409, "a render is already running")
        _forget_finished()
        job_id = uuid.uuid4().hex
        job = Job(
            id=job_id, dir=SCRATCH / job_id, fps=fps, quality=quality, workers=workers or WORKERS
        )
        job.span_ask = span
        try:
            await _receive(request, job.dir / "project.tar")
            # Off the event loop: a project can be 1 GB, and the loop is what drains a
            # running CLI's output and answers its status.
            await asyncio.to_thread(unpack, job.dir / "project.tar", job.dir / "project")
            _take_base(job)
        except BaseException:
            # A refusal, a dropped upload or a full disk: none may leave the files behind.
            _wipe(job.dir)
            raise
        (job.dir / "project.tar").unlink(missing_ok=True)
        _jobs[job_id] = job
    task = asyncio.create_task(_run_job(job))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return _out(job)


_tasks: set[asyncio.Task[None]] = set()


def _job(job_id: str) -> Job:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "no such job")
    return job


@app.get("/jobs/{job_id}")
async def job_status(job_id: str) -> JobOut:
    return _out(_job(job_id))


@app.get("/jobs/{job_id}/output")
async def job_output(job_id: str) -> FileResponse:
    job = _job(job_id)
    if job.state != "done":
        raise HTTPException(409, f"job is {job.state}")
    return FileResponse(job.output, media_type="video/mp4")


@app.get("/jobs/{job_id}/source")
async def job_source(job_id: str) -> FileResponse:
    job = _job(job_id)
    if job.state != "done":
        raise HTTPException(409, f"job is {job.state}")
    if not job.source.is_file():
        raise HTTPException(404, "no original: the output is the render's own file")
    return FileResponse(job.source, media_type="video/mp4")


@app.get("/jobs/{job_id}/poster")
async def job_poster(job_id: str) -> FileResponse:
    job = _job(job_id)
    if job.state != "done" or not job.poster.is_file():
        raise HTTPException(409, f"job is {job.state}")
    return FileResponse(job.poster, media_type="image/jpeg")


@app.delete("/jobs/{job_id}")
async def delete_job(job_id: str) -> JobOut:
    job = _job(job_id)
    if job.state == "running":
        job.state = "cancelled"
        await _kill(job)
    out = _out(job)
    _wipe(job.dir)
    del _jobs[job_id]
    return out


async def _one_shot(
    request: Request, cmd_tails: list[list[str]], timeout: float, *, keep_free: int = 0
) -> tuple[Path, list[str]]:
    """Unpack a project into its own scratch dir and run short CLI commands over it, one
    after another, answering each one's output. Lint and snapshots run beside a render, so
    they never wait for one; at most MAX_ONE_SHOTS at once, because each is its own Chrome
    under the render's memory limit. `keep_free` slots are left for others: a caller that
    can do without its answer takes only a spare one. `timeout` bounds each command."""
    global _one_shots
    if _one_shots >= MAX_ONE_SHOTS - keep_free:
        raise HTTPException(409, "too many checks running; try again in a moment")
    _one_shots += 1
    work = SCRATCH / f"q-{uuid.uuid4().hex}"
    proc: asyncio.subprocess.Process | None = None
    try:
        await _receive(request, work / "project.tar")
        await asyncio.to_thread(unpack, work / "project.tar", work / "project")
        # A span job's earlier render rides in the project for the splice alone; a check or a
        # still must not serve it to the page or count it as the page's.
        (work / "project" / SPLICE_BASE).unlink(missing_ok=True)
        outs = []
        for tail in cmd_tails:
            cmd = ["nice", "-n", "10", CLI, tail[0], str(work / "project"), *tail[1:]]
            proc = await _spawn(
                cmd, work, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except TimeoutError:
                raise HTTPException(504, f"took over {int(timeout)} s") from None
            await _kill_group(proc)  # any Chrome the CLI left behind
            if proc.returncode not in (0, 1):
                raise HTTPException(502, _brief(err.decode(errors="replace")) or "CLI failed")
            proc = None  # reaped: the next command's failure must not signal its old pid
            outs.append(out.decode(errors="replace"))
        return work, outs
    except BaseException:
        # Timeout, refusal or a caller that hung up: the Chrome it started goes first, so
        # nothing writes back into the directory after it is wiped.
        await _kill_group(proc)
        _wipe(work)
        raise
    finally:
        _one_shots -= 1


def lint_report(lint_out: str, check_out: str) -> dict[str, object]:
    """`lint --json`'s report, with the page's own runtime errors from `check --json` added.

    Static lint alone passed a page whose script threw on its second card (an id holding a
    dot, `#cd12.97`, is not a valid selector): every tween after that line was never added,
    so the owner's 11-minute video popped where it should have faded, and nothing told the
    model. `check` loads the page in Chrome and reports the throw as `page_error`. Its lint
    section is not used: its findings carry no line or snippet, which check_video's edits
    need. Only PAGE_RUNTIME_ERRORS join: `check` also reports its own stops (budget, a Chrome
    that would not start, media copies left unfinished) as errors, which say nothing about
    the page and would hold back stills and make_video on a page that renders fine. Raises
    ValueError for output that is not that JSON."""
    report = json.loads(lint_out[lint_out.index("{") :])
    full = json.loads(check_out[check_out.index("{") :])
    findings = report.get("findings") if isinstance(report, dict) else None
    if not isinstance(findings, list):
        raise ValueError("lint answered no findings")
    runtime = full.get("runtime") if isinstance(full, dict) else None
    if not isinstance(runtime, dict):
        # check failed as a whole (Chrome would not start): the page gets static lint only.
        log.warning("check answered no runtime pass: %s", _brief(check_out))
    listed = runtime.get("findings") if isinstance(runtime, dict) else None
    thrown = [
        f
        for f in (listed if isinstance(listed, list) else [])
        if isinstance(f, dict) and f.get("code") in PAGE_RUNTIME_ERRORS
    ]
    findings.extend(thrown)
    # jb-fx.js says what it could not do (an unknown option or name, a lost WebGL context) as
    # "JBFX issue: ..." console warnings; they come back apart, as the page's own warnings.
    report["jbfx_issues"] = [
        f["message"].removeprefix(JBFX_ISSUE).split(" (repeated ")[0]
        for f in (listed if isinstance(listed, list) else [])
        if isinstance(f, dict)
        and f.get("code") == "console_warning"
        and str(f.get("message", "")).startswith(JBFX_ISSUE)
    ]
    if thrown:
        report["ok"] = False
        report["errorCount"] = int(report.get("errorCount") or 0) + len(thrown)
    report.pop("_meta", None)
    # Paths inside the sidecar mean nothing to the caller; the page is always index.html.
    for finding in findings:
        if isinstance(finding, dict):
            for key in ("file", "sourceFile"):
                if key in finding:
                    finding[key] = Path(str(finding[key])).name
    return report


@app.post("/lint")
async def lint(request: Request) -> dict[str, object]:
    work, (lint_out, check_out) = await _one_shot(
        request, [["lint", "--json"], CHECK_ARGS], LINT_TIMEOUT_S
    )
    _wipe(work)
    try:
        return lint_report(lint_out, check_out)
    except (ValueError, TypeError) as exc:
        raise HTTPException(502, "lint or check did not answer its JSON report") from exc


@app.post("/snapshots")
async def snapshots(
    request: Request, at: str = Query(min_length=1), spare: bool = Query(False)
) -> dict[str, object]:
    """Stills at `at` seconds. `spare` is the api's filmstrip for a render's progress card,
    a nicety: it is refused unless a slot stays free for check_video's own checks."""
    try:
        times = [round(float(t), 3) for t in at.split(",")]
    except ValueError as exc:
        raise HTTPException(422, "at is comma-separated seconds") from exc
    if not 1 <= len(times) <= MAX_SNAPSHOTS or any(t < 0 for t in times):
        raise HTTPException(422, f"1 to {MAX_SNAPSHOTS} times, none negative")
    shots = "shots"
    snapshot = [
        "snapshot", "--at", ",".join(f"{t:g}" for t in times), "--no-end", "--keep", "-o", shots,
    ]  # fmt: skip
    work, _ = await _one_shot(
        request,
        [snapshot],
        SNAPSHOT_TIMEOUT_S,
        keep_free=1 if spare else 0,
    )
    try:
        look = _still_look(work / "project" / "index.html")
        found = []
        for t in times:
            name = f"at-{t:g}s.png"
            path = work / shots / name
            if not path.is_file():
                path = work / "project" / shots / name
            if path.is_file():
                png = await finish_still(path.read_bytes(), look, work)
                found.append({"t": t, "png_base64": base64.b64encode(png).decode()})
        if not found:
            raise HTTPException(502, "snapshot wrote no stills")
        return {"stills": found}
    finally:
        _wipe(work)
