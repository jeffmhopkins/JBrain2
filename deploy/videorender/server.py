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
import contextlib
import json
import os
import re
import shutil
import tarfile
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

SCRATCH = Path(os.environ.get("VIDEORENDER_SCRATCH", "/scratch"))
CLI = os.environ.get("VIDEORENDER_CLI", "/app/node_modules/.bin/hyperframes")
WORKERS = int(os.environ.get("VIDEORENDER_WORKERS", "4"))
# The project as uploaded: pictures, audio and clips included.
MAX_PROJECT_BYTES = int(os.environ.get("VIDEORENDER_MAX_PROJECT_MB", "1024")) * 1024 * 1024
MAX_PROJECT_FILES = 2000
# A render gets this long per second of video, plus a fixed allowance for compile and setup.
# Generous: a page this box cannot render in 20x real time has a bug, not a slow frame.
SECONDS_PER_VIDEO_SECOND = float(os.environ.get("VIDEORENDER_SECONDS_PER_VIDEO_SECOND", "20"))
BASE_TIMEOUT_S = 300.0
LINT_TIMEOUT_S = 120.0
SNAPSHOT_TIMEOUT_S = 240.0
MAX_SNAPSHOTS = 8
QUALITIES = {"draft": "draft", "standard": "looks"}
# GSAP ships inside the HyperFrames package (vendored, so the box needs no CDN). Every
# project gets it at a fixed path, so a page loads `vendor/gsap.min.js` and the api never
# ships a copy. Globbed rather than pinned: the version moves with HyperFrames' own.
GSAP_PATH = "vendor/gsap.min.js"
_GSAP_GLOB = "hyperframes/dist/vendor/npm/gsap@*/dist/gsap.min.js"


def _gsap_source() -> Path | None:
    modules = Path(CLI).parent.parent  # node_modules/.bin/hyperframes -> node_modules
    return next(iter(sorted(modules.glob(_GSAP_GLOB))), None)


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
    state: str = "running"  # running | done | failed | cancelled
    stage: str = "starting"
    done: int = 0
    total: int = 0
    error: str = ""
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    proc: asyncio.subprocess.Process | None = None
    log_tail: list[str] = field(default_factory=list)

    @property
    def output(self) -> Path:
        return self.dir / "out.mp4"

    @property
    def poster(self) -> Path:
        return self.dir / "poster.jpg"


class JobOut(BaseModel):
    id: str
    state: str
    stage: str
    done: int
    total: int
    error: str
    elapsed_s: float
    size_bytes: int | None = None


_jobs: dict[str, Job] = {}
_lock = asyncio.Lock()


def _child_env(work: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in _CHILD_ENV_KEEP if k in os.environ}
    env.update(_CHILD_ENV_FIXED)
    # The root is read-only and /tmp a small tmpfs the CLI refuses to start on (it wants
    # ~1 GB free for frames), so HOME (its caches) is on scratch and TMPDIR is inside the
    # job's own directory, which goes when the job's files do.
    home, tmp = SCRATCH / "home", work / "tmp"
    for path in (home, tmp):
        path.mkdir(parents=True, exist_ok=True)
    env["HOME"], env["TMPDIR"] = str(home), str(tmp)
    return env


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
    return {
        "ok": True,
        "cli": Path(CLI).exists(),
        "gsap": _gsap_source() is not None,
        "busy": _busy() is not None,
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
    if not (dest / "index.html").is_file():
        raise HTTPException(400, "project has no index.html")
    gsap = _gsap_source()
    if gsap is not None:
        target = dest / GSAP_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.unlink(missing_ok=True)
        shutil.copyfile(gsap, target)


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


async def _run_job(job: Job) -> None:
    project = job.dir / "project"
    html = (project / "index.html").read_text(errors="replace")
    timeout = BASE_TIMEOUT_S + SECONDS_PER_VIDEO_SECOND * video_seconds(html)
    cmd = [
        "nice", "-n", "10", CLI, "render", str(project),
        "-o", str(job.output),
        "--fps", str(job.fps),
        "--quality", QUALITIES[job.quality],
        "--workers", str(WORKERS),
        "--no-wait",
        # A lint error fails the job in a second instead of a render that cannot succeed.
        "--strict",
    ]  # fmt: skip
    try:
        job.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=_child_env(job.dir),
            cwd=str(job.dir),
        )
        await asyncio.wait_for(_follow(job), timeout=timeout)
        code = await job.proc.wait()
        if job.state == "cancelled":
            return
        if code != 0 or not job.output.is_file():
            job.state = "failed"
            job.error = _brief("\n".join(job.log_tail[-12:])) or f"render exited {code}"
            return
        # The poster is a nicety; a video without one is still the video.
        with contextlib.suppress(OSError):
            await _make_poster(job)
        job.state = "done"
        job.stage = "done"
    except TimeoutError:
        await _kill(job)
        job.state = "failed"
        job.error = f"render took over {int(timeout)} s and was stopped"
    except Exception as exc:  # noqa: BLE001 - a job's failure is reported, never the server's
        await _kill(job)
        job.state = "failed"
        job.error = repr(exc)
    finally:
        job.finished = time.monotonic()
        _wipe(job.dir / "project")
        _wipe(job.dir / "tmp")


async def _follow(job: Job) -> None:
    assert job.proc and job.proc.stdout
    async for raw in job.proc.stdout:
        line = raw.decode(errors="replace").rstrip()
        progress = parse_progress(line)
        if progress is not None:
            job.stage, job.done, job.total = progress
            continue
        if line and "█" not in line:
            job.log_tail.append(line)
            del job.log_tail[:-40]


def _brief(text: str) -> str:
    lines = [ln for ln in text.splitlines() if "error" in ln.lower() or "fail" in ln.lower()]
    return "\n".join(lines[-4:] or text.splitlines()[-4:])[:2000]


async def _kill(job: Job) -> None:
    if job.proc and job.proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            job.proc.kill()
        with contextlib.suppress(Exception):
            await job.proc.wait()


async def _make_poster(job: Job) -> None:
    """A still a third of the way in: past any fade from black, before any fade out."""
    probe = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
        str(job.output), stdout=asyncio.subprocess.PIPE,
    )  # fmt: skip
    out, _ = await probe.communicate()
    try:
        at = max(0.0, float(out.decode().strip()) / 3)
    except ValueError:
        at = 0.0
    grab = await asyncio.create_subprocess_exec(
        "ffmpeg", "-loglevel", "error", "-y", "-ss", f"{at:.3f}", "-i", str(job.output),
        "-frames:v", "1", "-q:v", "3", str(job.poster),
    )  # fmt: skip
    await grab.wait()


def _out(job: Job) -> JobOut:
    end = job.finished or time.monotonic()
    size = job.output.stat().st_size if job.state == "done" and job.output.is_file() else None
    return JobOut(
        id=job.id,
        state=job.state,
        stage=job.stage,
        done=job.done,
        total=job.total,
        error=job.error,
        elapsed_s=round(end - job.started, 1),
        size_bytes=size,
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
) -> JobOut:
    if quality not in QUALITIES:
        raise HTTPException(422, f"quality must be one of {sorted(QUALITIES)}")
    async with _lock:
        if _busy() is not None:
            raise HTTPException(409, "a render is already running")
        _forget_finished()
        job_id = uuid.uuid4().hex
        job = Job(id=job_id, dir=SCRATCH / job_id, fps=fps, quality=quality)
        try:
            await _receive(request, job.dir / "project.tar")
            unpack(job.dir / "project.tar", job.dir / "project")
        except HTTPException:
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


async def _one_shot(request: Request, cmd_tail: list[str], timeout: float) -> tuple[Path, str]:
    """Unpack a project into its own scratch dir and run one short CLI command over it. Lint
    and snapshots run beside a render, so they never wait for one."""
    work = SCRATCH / f"q-{uuid.uuid4().hex}"
    try:
        await _receive(request, work / "project.tar")
        unpack(work / "project.tar", work / "project")
        proc = await asyncio.create_subprocess_exec(
            "nice", "-n", "10", CLI, *cmd_tail[:1], str(work / "project"), *cmd_tail[1:],
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=_child_env(work), cwd=str(work),
        )  # fmt: skip
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            raise HTTPException(504, f"took over {int(timeout)} s") from None
        if proc.returncode not in (0, 1):
            raise HTTPException(502, _brief(err.decode(errors="replace")) or "CLI failed")
        return work, out.decode(errors="replace")
    except BaseException:
        _wipe(work)
        raise


@app.post("/lint")
async def lint(request: Request) -> dict[str, object]:
    work, out = await _one_shot(request, ["lint", "--json"], LINT_TIMEOUT_S)
    _wipe(work)
    try:
        report = json.loads(out[out.index("{") :])
    except ValueError as exc:
        raise HTTPException(502, "lint did not answer JSON") from exc
    report.pop("_meta", None)
    # Paths inside the sidecar mean nothing to the caller; the page is always index.html.
    for finding in report.get("findings", []):
        if isinstance(finding, dict) and "file" in finding:
            finding["file"] = Path(str(finding["file"])).name
    return report


@app.post("/snapshots")
async def snapshots(request: Request, at: str = Query(min_length=1)) -> dict[str, object]:
    try:
        times = [round(float(t), 3) for t in at.split(",")]
    except ValueError as exc:
        raise HTTPException(422, "at is comma-separated seconds") from exc
    if not 1 <= len(times) <= MAX_SNAPSHOTS or any(t < 0 for t in times):
        raise HTTPException(422, f"1 to {MAX_SNAPSHOTS} times, none negative")
    shots = "shots"
    work, _ = await _one_shot(
        request,
        ["snapshot", "--at", ",".join(str(t) for t in times), "--no-end", "--keep", "-o", shots],
        SNAPSHOT_TIMEOUT_S,
    )
    try:
        found = []
        for t in times:
            name = f"at-{t:g}s.png"
            path = work / shots / name
            if not path.is_file():
                path = work / "project" / shots / name
            if path.is_file():
                found.append({"t": t, "png_base64": base64.b64encode(path.read_bytes()).decode()})
        if not found:
            raise HTTPException(502, "snapshot wrote no stills")
        return {"stills": found}
    finally:
        _wipe(work)
