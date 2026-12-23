"""`/api/debug/video/*` — the `videorender` sidecar, measured from a debug token.

HTML_VIDEO_PLAN.md V0: before Jerv gets a video tool, the renderer's cost on this box is
measured, and the owner has no terminal (CLAUDE.md #10). So this surface renders a synthetic
project (`jbrain.video_probe`: generated pictures and a generated track, no owner data) at a
chosen length and size, samples free memory while it runs, and reports minutes per minute.
A page can be swapped in (`html`) to try what a model would write against the same assets,
and lint and snapshots answer for that page without a render.

Nothing is stored: the video stays in the sidecar's scratch until the next render replaces
it, and is streamed from there on request. `GET /renders` is the exception that reads: the
owner's real renders (`generated_videos`), each with what the sidecar says of its job, so a
card stuck on "rendering" or a failure can be explained without a terminal.
"""

from __future__ import annotations

import asyncio
import base64
import time
import uuid
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.api.deps import DebugDep
from jbrain.db.session import SessionContext, scoped_session
from jbrain.host_metrics import read_memory_gb
from jbrain.models.video import GeneratedVideoRepo
from jbrain.video import view as video_view
from jbrain.video.render import VideoRenderService
from jbrain.video_probe import build_project
from jbrain.videorender import (
    VideoRenderClient,
    VideoRenderError,
    pack_project,
    remote_references,
)

router = APIRouter(prefix="/debug/video")

_POLL_SECONDS = 1.0
_PROBES_KEPT = 8


class ProbeRequest(BaseModel):
    seconds: float = Field(default=30.0, ge=1.0, le=900.0)
    width: int = Field(default=1920, ge=160, le=3840)
    height: int = Field(default=1080, ge=90, le=2160)
    fps: int = Field(default=30, ge=1, le=60)
    quality: Literal["draft", "standard"] = "standard"
    # Capture workers for this render; empty uses the sidecar's VIDEORENDER_WORKERS. The
    # sidecar's own MAX_WORKERS (12, or its core count if lower) is the real bound.
    workers: int | None = Field(default=None, ge=1, le=12)
    title: str = Field(default="Probe", max_length=80)
    # A page to render in place of the built-in one, over the same assets
    # (assets/p0.jpg..p3.jpg, assets/track.wav, vendor/gsap.min.js).
    html: str | None = Field(default=None, max_length=512_000)


class ProbeJob(BaseModel):
    id: str
    # building | running | done | failed
    state: str
    stage: str = ""
    done: int = 0
    total: int = 0
    seconds: float
    width: int
    height: int
    fps: int
    workers: int | None = None
    render_s: float | None = None
    # Seconds of video per second of render: above 1 is faster than real time.
    realtime_factor: float | None = None
    size_bytes: int | None = None
    # The render's own size when the delivery pass re-encoded it for streaming, else None.
    source_bytes: int | None = None
    # Wall seconds in each of the sidecar's stages (capture, encode, assemble, deliver, ...).
    timings: dict[str, float] = Field(default_factory=dict)
    free_before_gb: float | None = None
    min_free_gb: float | None = None
    error: str | None = None
    sidecar_job: str | None = None


_PROBES: dict[str, ProbeJob] = {}
_TASKS: set[asyncio.Task[None]] = set()


def probe_running() -> bool:
    """Whether a probe may hold the sidecar, for the render service's busy-job sweep: one that
    is building may have a job the sidecar started before its id came back."""
    return any(p.state in ("building", "running") for p in _PROBES.values())


def _client(request: Request) -> VideoRenderClient:
    client: VideoRenderClient | None = getattr(request.app.state, "videorender", None)
    if client is None or not client.enabled:
        raise HTTPException(status_code=409, detail="video rendering is not configured")
    return client


def _free_gb() -> float | None:
    mem = read_memory_gb()
    return round(mem[0] - mem[1], 1) if mem else None


def _project(body: ProbeRequest) -> bytes:
    files = build_project(body.seconds, width=body.width, height=body.height, title=body.title)
    if body.html is not None:
        remote = remote_references(body.html)
        if remote:
            raise VideoRenderError(
                f"the page references the internet: {', '.join(remote[:3])}", status=400
            )
        files["index.html"] = body.html.encode()
    return pack_project(files)


def _raise(exc: VideoRenderError) -> HTTPException:
    status = exc.status if exc.status in (400, 404, 409, 413, 422) else 502
    return HTTPException(status_code=status, detail=str(exc))


@router.get("/status")
async def video_status(request: Request, _p: DebugDep) -> dict[str, object]:
    request.state.debug_detail = "video status"
    try:
        return {"configured": True, **(await _client(request).health())}
    except VideoRenderError as exc:
        return {"configured": True, "ok": False, "error": str(exc)}


@router.post("/probe/start", status_code=202)
async def start_probe(body: ProbeRequest, request: Request, _p: DebugDep) -> ProbeJob:
    """Render the probe project in the background; poll `GET /probe/{id}`."""
    request.state.debug_detail = f"video probe {body.seconds:g}s {body.width}x{body.height}"
    client = _client(request)
    if any(p.state in ("building", "running") for p in _PROBES.values()):
        raise HTTPException(status_code=409, detail="a video probe is already running")
    probe = ProbeJob(
        id=uuid.uuid4().hex,
        state="building",
        seconds=body.seconds,
        width=body.width,
        height=body.height,
        fps=body.fps,
        workers=body.workers,
    )
    _PROBES[probe.id] = probe
    while len(_PROBES) > _PROBES_KEPT:
        del _PROBES[next(iter(_PROBES))]
    task = asyncio.create_task(_run(probe, body, client))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return probe


async def _run(probe: ProbeJob, body: ProbeRequest, client: VideoRenderClient) -> None:
    try:
        project = await asyncio.to_thread(_project, body)
        if probe.state != "building":  # stopped while it was being built
            return
        probe.free_before_gb = probe.min_free_gb = _free_gb()
        started = time.monotonic()
        job = await client.start(project, fps=body.fps, quality=body.quality, workers=body.workers)
        if probe.state != "building":  # /stop came while the upload was in flight
            await client.delete(job.id)
            return
        probe.state, probe.sidecar_job = "running", job.id
        while job.state == "running" and probe.state == "running":
            await asyncio.sleep(_POLL_SECONDS)
            job = await client.status(job.id)
            probe.stage, probe.done, probe.total = job.stage, job.done, job.total
            probe.timings = job.timings
            free = _free_gb()
            if free is not None and (probe.min_free_gb is None or free < probe.min_free_gb):
                probe.min_free_gb = free
        if probe.state != "running":  # stopped by /stop
            return
        elapsed = time.monotonic() - started
        probe.render_s = round(elapsed, 1)
        if job.state != "done":
            probe.state, probe.error = "failed", job.error or job.state
            return
        probe.size_bytes, probe.source_bytes = job.size_bytes, job.source_bytes
        probe.realtime_factor = round(body.seconds / elapsed, 3) if elapsed > 0 else None
        probe.state = "done"
    except VideoRenderError as exc:
        if probe.error != "stopped":
            probe.state, probe.error = "failed", str(exc)
    except Exception as exc:  # noqa: BLE001 - a probe that dies must not read as running
        probe.state, probe.error = "failed", f"{type(exc).__name__}: {exc}"


def _probe(probe_id: str) -> ProbeJob:
    probe = _PROBES.get(probe_id)
    if probe is None:
        raise HTTPException(status_code=404, detail="no such probe (it may have aged out)")
    return probe


@router.get("/probe/{probe_id}")
async def probe_status(probe_id: str, _p: DebugDep) -> ProbeJob:
    return _probe(probe_id)


@router.get("/probe/{probe_id}/video")
async def probe_video(probe_id: str, request: Request, _p: DebugDep) -> StreamingResponse:
    """The rendered MP4, streamed from the sidecar (only the newest render is still there)."""
    probe = _probe(probe_id)
    if probe.state != "done" or probe.sidecar_job is None:
        raise HTTPException(status_code=409, detail=f"probe is {probe.state}")
    chunks = _client(request).stream_output(probe.sidecar_job)
    try:
        first = await anext(chunks)
    except VideoRenderError as exc:
        raise _raise(exc) from exc
    except StopAsyncIteration:
        first = b""

    async def body() -> AsyncIterator[bytes]:
        try:
            yield first
            async for chunk in chunks:
                yield chunk
        finally:
            # A viewer that hangs up must not leave the sidecar connection open.
            await chunks.aclose()

    return StreamingResponse(body(), media_type="video/mp4")


@router.post("/stop")
async def stop_render(request: Request, _p: DebugDep) -> dict[str, object]:
    """Stop whatever the sidecar is rendering, probe or not, found by asking it: a 15 min
    probe would otherwise hold the renderer with no way to end it short of a restart, and
    an api restart mid-probe leaves a render nothing here remembers."""
    request.state.debug_detail = "video stop"
    client = _client(request)
    try:
        busy = (await client.health()).get("busy_job")
        if isinstance(busy, str) and busy:
            await client.delete(busy)
    except VideoRenderError as exc:
        raise _raise(exc) from exc
    for probe in _PROBES.values():
        if probe.state in ("building", "running"):
            probe.state, probe.error = "failed", "stopped"
    return {"stopped": busy or None}


class PageRequest(BaseModel):
    html: str | None = Field(default=None, max_length=512_000)
    seconds: float = Field(default=10.0, ge=1.0, le=900.0)
    width: int = Field(default=1920, ge=160, le=3840)
    height: int = Field(default=1080, ge=90, le=2160)
    # Snapshot times, in seconds; ignored by lint.
    at: list[float] = Field(default_factory=lambda: [1.0], min_length=1, max_length=8)


def _page_project(body: PageRequest) -> bytes:
    return _project(
        ProbeRequest(seconds=body.seconds, width=body.width, height=body.height, html=body.html)
    )


@router.post("/lint")
async def lint_page(body: PageRequest, request: Request, _p: DebugDep) -> dict[str, object]:
    """HyperFrames' lint over a page and the probe's assets: what a check loop would see."""
    request.state.debug_detail = "video lint"
    try:
        project = await asyncio.to_thread(_page_project, body)
        return await _client(request).lint(project)
    except VideoRenderError as exc:
        raise _raise(exc) from exc


@router.post("/snapshots")
async def snapshot_page(body: PageRequest, request: Request, _p: DebugDep) -> dict[str, object]:
    """Stills of a page at chosen times, without a render: what a check loop would look at."""
    request.state.debug_detail = f"video snapshots x{len(body.at)}"
    try:
        project = await asyncio.to_thread(_page_project, body)
        stills = await _client(request).snapshots(project, body.at)
    except VideoRenderError as exc:
        raise _raise(exc) from exc
    return {"stills": [{"t": t, "png_base64": base64.b64encode(png).decode()} for t, png in stills]}


# The debug console's fixed synthetic owner identity (as `api/debug_panel.py`), so the audit
# trail reads as the console rather than as a person.
_OWNER_CTX = SessionContext(principal_id="debug-console", principal_kind="owner")


@router.get("/renders")
async def list_renders(
    request: Request, _p: DebugDep, limit: int = Query(default=20, ge=1, le=100)
) -> dict[str, object]:
    """The newest renders with their sidecar state. A row still `rendering` whose job the
    sidecar calls `gone` is one the next boot sweep will fail."""
    request.state.debug_detail = "video renders"
    maker: async_sessionmaker[AsyncSession] = request.app.state.session_maker
    async with scoped_session(maker, _OWNER_CTX) as session:
        repo: GeneratedVideoRepo = (
            getattr(request.app.state, "generated_video_repo", None) or GeneratedVideoRepo()
        )
        rows = await repo.recent(session, limit=limit)
    service: VideoRenderService | None = getattr(request.app.state, "video_render", None)
    out: list[dict[str, object]] = []
    for row in rows:
        entry: dict[str, object] = {
            **video_view.video_status(row),
            "agent_session_id": str(row.agent_session_id) if row.agent_session_id else None,
            "sidecar_job_id": row.sidecar_job_id,
            "created_at": row.created_at.isoformat(),
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
            "sidecar_state": None,
            "in_process": None,
        }
        if service is not None:
            entry["in_process"] = service.live(row.id)
            if row.status == "rendering":
                entry["sidecar_state"] = await service.sidecar_state(row.sidecar_job_id)
        out.append(entry)
    return {"renders": out}
