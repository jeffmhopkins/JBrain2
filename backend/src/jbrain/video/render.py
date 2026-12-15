"""Render a chat's video page to an MP4 on the `videorender` sidecar (HTML_VIDEO_PLAN.md §6).

`build_project` turns a page and its asset manifest into the project layout the v1 contract
fixes: every asset fetched through the BlobStore (rule 2) into `assets/`, and, when there is
a track, `audio/audio-data.js` and `vendor/jb-audio.js` with their script tags first in the
page's head. A page that reaches for the internet is refused here, before the sidecar sees it.

`VideoRenderService` runs the render as an api background task: the CPU work is the sidecar's,
and the api only polls it. Unlike music's jobs these survive a restart in the row itself, which
records the sidecar's job id, so the boot sweep can re-attach a render the sidecar still has
or say plainly that the box restarted under it. One render runs at a time, the sidecar's own
limit; a second waits up to ten minutes and is then refused with that reason on its card.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.resources
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.video import GeneratedVideo, GeneratedVideoRepo, VideoAssetsRepo
from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.storage import BlobStore
from jbrain.videorender import (
    QUALITIES,
    RenderJob,
    VideoRenderClient,
    VideoRenderError,
    pack_project,
    remote_references,
)

log = structlog.get_logger(__name__)

MAX_HTML_BYTES = 2 * 1024 * 1024
# Per audio or video file (plan §7); pictures are held to 40 MP where they are taken in.
MAX_ASSET_BYTES = 100 * 1024 * 1024
QUEUE_WAIT_S = 600.0
POLL_S = 1.0
RESTARTED = "the box restarted mid-render"
NOTIFY_KIND = "video_ready"

AUDIO_DATA_PATH = "audio/audio-data.js"
JB_AUDIO_PATH = "vendor/jb-audio.js"
_SCRIPTS = f'<script src="{AUDIO_DATA_PATH}"></script><script src="{JB_AUDIO_PATH}"></script>'

# A manifest name becomes a path in the project: one plain file name, nothing that climbs.
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_HEAD = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)
_HTML = re.compile(r"<html(?:\s[^>]*)?>", re.IGNORECASE)
_SCRIPT = re.compile(r"<script\b", re.IGNORECASE)


class VideoProjectError(ValueError):
    """The page or its assets cannot make a project. The message is fit for Jerv or the card."""


def jb_audio_js() -> bytes:
    """T1's vendored helper, shipped from the package (v1 contract: `video/jb_audio.js`)."""
    try:
        return importlib.resources.files("jbrain.video").joinpath("jb_audio.js").read_bytes()
    except (FileNotFoundError, OSError) as exc:
        raise VideoProjectError("the jb-audio helper is not installed in this build") from exc


def inject_audio_scripts(html: str) -> str:
    """The two audio scripts, first in the head: the page's own scripts read `window.__audio`
    and `JBAudio` as they load, so these must run before any of them."""
    head = _HEAD.search(html)
    first_script = _SCRIPT.search(html)
    if head is not None and (first_script is None or head.end() <= first_script.start()):
        at = head.end()
    elif first_script is not None:
        at = first_script.start()
    elif (root := _HTML.search(html)) is not None:
        at = root.end()
    else:
        at = 0
    return html[:at] + _SCRIPTS + html[at:]


def _entries(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for key in ("pictures", "clips", "narration"):
        listed = manifest.get(key) or []
        if not isinstance(listed, list):
            raise VideoProjectError(f"the manifest's {key} is not a list")
        entries.extend(listed)
    track = manifest.get("track")
    if track:
        entries.append(track)
    for entry in entries:
        if not isinstance(entry, dict):
            raise VideoProjectError("a manifest entry is not an object")
    return entries


async def _fetch(blobs: BlobStore, sha: object, what: str) -> bytes:
    if not isinstance(sha, str) or not await blobs.exists(sha):
        raise VideoProjectError(f"{what} is no longer stored")
    data = await blobs.get(sha)
    if len(data) > MAX_ASSET_BYTES:
        raise VideoProjectError(f"{what} is over 100 MB")
    return data


async def build_project(
    html: str,
    manifest: dict[str, Any] | None,
    blobs: BlobStore,
    *,
    jb_audio: bytes | None = None,
) -> dict[str, bytes]:
    """The project's files (path -> bytes), laid out as the v1 contract says. `jb_audio`
    overrides the packaged helper, for tests and for a build that ships it elsewhere."""
    if len(html.encode()) > MAX_HTML_BYTES:
        raise VideoProjectError("the page is over 2 MB")
    remote = remote_references(html)
    if remote:
        raise VideoProjectError(
            "the page references the internet, which the renderer cannot reach: "
            + ", ".join(remote[:3])
        )
    manifest = manifest or {}
    files: dict[str, bytes] = {}
    for entry in _entries(manifest):
        name = entry.get("name")
        if not isinstance(name, str) or not _NAME.match(name):
            raise VideoProjectError(f"asset name {name!r} is not a plain file name")
        path = f"assets/{name}"
        if path in files:
            raise VideoProjectError(f"two assets are both named {name}")
        files[path] = await _fetch(blobs, entry.get("sha256"), f"asset {name}")
    track = manifest.get("track")
    if track:
        files[AUDIO_DATA_PATH] = await _fetch(
            blobs, track.get("audio_data_sha256"), "the track's audio data"
        )
        files[JB_AUDIO_PATH] = jb_audio if jb_audio is not None else jb_audio_js()
        html = inject_audio_scripts(html)
    files["index.html"] = html.encode()
    return files


@dataclass
class _Live:
    """What this process knows of a render beyond its row."""

    done: asyncio.Event
    ctx: SessionContext
    notify: bool
    job_id: str | None = None
    queued: bool = True
    cancelled: bool = False


class VideoRenderService:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        client: VideoRenderClient,
        *,
        notify: NotifyBus | None = None,
        videos: GeneratedVideoRepo | None = None,
        assets: VideoAssetsRepo | None = None,
        poll_s: float = POLL_S,
        queue_wait_s: float = QUEUE_WAIT_S,
        jb_audio: bytes | None = None,
    ) -> None:
        self._maker = maker
        self._blobs = blobs
        self._client = client
        self._notify = notify
        self._videos = videos or GeneratedVideoRepo()
        self._assets = assets or VideoAssetsRepo()
        self._poll_s = poll_s
        self._queue_wait_s = queue_wait_s
        self._jb_audio = jb_audio
        # The sidecar renders one job at a time; holding this is holding the renderer.
        self._lock = asyncio.Lock()
        self._live: dict[uuid.UUID, _Live] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def enabled(self) -> bool:
        return self._client.enabled

    def live(self, video_id: uuid.UUID) -> dict[str, object] | None:
        """This process's view of a render, for the debug route."""
        live = self._live.get(video_id)
        if live is None:
            return None
        return {"queued": live.queued, "job_id": live.job_id, "notify": live.notify}

    async def _project(
        self,
        session: AsyncSession,
        *,
        html_sha256: str,
        manifest_id: uuid.UUID | None,
        agent_session_id: uuid.UUID | None,
    ) -> bytes:
        manifest: dict[str, Any] | None = None
        if manifest_id is not None:
            found = await self._assets.get(session, manifest_id)
            # A chat's tool may only render its own chat's assets.
            if found is None or (
                agent_session_id is not None and found.agent_session_id != agent_session_id
            ):
                raise VideoProjectError("the chat's video assets are gone")
            manifest = found.manifest
        if not await self._blobs.exists(html_sha256):
            raise VideoProjectError("the page is no longer stored")
        html = (await self._blobs.get(html_sha256)).decode("utf-8", errors="replace")
        files = await build_project(html, manifest, self._blobs, jb_audio=self._jb_audio)
        try:
            return await asyncio.to_thread(pack_project, files)
        except VideoRenderError as exc:
            raise VideoProjectError(str(exc)) from exc

    async def start_render(
        self,
        ctx: SessionContext,
        *,
        html_sha256: str,
        width: int,
        height: int,
        fps: int = 30,
        quality: str = "draft",
        agent_session_id: uuid.UUID | None = None,
        manifest_id: uuid.UUID | None = None,
        title: str = "",
        recipe: str | None = None,
        notify_when_done: bool = False,
    ) -> GeneratedVideo:
        """Build and pack the project, record a `rendering` row and start the render in the
        background. A project that cannot be built raises `VideoProjectError` and records
        nothing; everything after that lands on the row."""
        if not self._client.enabled:
            raise VideoProjectError("video rendering is not configured on this box")
        if quality not in QUALITIES:
            raise VideoProjectError(f"quality must be one of {sorted(QUALITIES)}")
        async with scoped_session(self._maker, ctx) as session:
            project = await self._project(
                session,
                html_sha256=html_sha256,
                manifest_id=manifest_id,
                agent_session_id=agent_session_id,
            )
            row = await self._videos.insert(
                session,
                html_sha256=html_sha256,
                width=width,
                height=height,
                fps=fps,
                quality=quality,
                agent_session_id=agent_session_id,
                manifest_id=manifest_id,
                title=title,
                recipe=recipe,
            )
        live = _Live(done=asyncio.Event(), ctx=ctx, notify=notify_when_done)
        self._live[row.id] = live
        self._spawn(self._run(row.id, live, project, fps=fps, quality=quality))
        return row

    async def rerender(
        self, ctx: SessionContext, video_id: str, *, quality: str = "standard"
    ) -> GeneratedVideo | None:
        """The same page and assets again, at `quality`, as a new video. None for an id the
        context cannot see. The owner asked from the card and may leave it, so it notifies."""
        async with scoped_session(self._maker, ctx) as session:
            source = await self._videos.get(session, video_id)
        if source is None:
            return None
        return await self.start_render(
            ctx,
            html_sha256=source.html_sha256,
            width=source.width,
            height=source.height,
            fps=source.fps,
            quality=quality,
            agent_session_id=source.agent_session_id,
            manifest_id=source.manifest_id,
            title=source.title,
            recipe=source.recipe,
            notify_when_done=True,
        )

    async def wait(self, video_id: uuid.UUID | str, timeout_s: float) -> bool:
        """Wait up to `timeout_s` for a render; True once it is no longer running here. A wait
        that runs out marks the render for a notification when it does finish, since the tool
        that asked has moved on."""
        key = video_id if isinstance(video_id, uuid.UUID) else uuid.UUID(str(video_id))
        live = self._live.get(key)
        if live is None:
            return True
        try:
            await asyncio.wait_for(live.done.wait(), timeout=max(0.0, timeout_s))
        except TimeoutError:
            live.notify = True
            return False
        return True

    async def cancel(self, video_id: uuid.UUID) -> None:
        """Stop a render this process runs (its row is being deleted)."""
        live = self._live.get(video_id)
        if live is None:
            return
        live.notify, live.cancelled = False, True
        if live.job_id is not None:
            with contextlib.suppress(VideoRenderError):
                await self._client.delete(live.job_id)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _set(self, ctx: SessionContext, video_id: uuid.UUID, **values: object) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await self._videos.update_outcome(session, video_id, **values)

    async def _start_job(
        self, project: bytes, *, fps: int, quality: str, deadline: float
    ) -> RenderJob:
        """Start the sidecar job, waiting out a 409 (a debug probe holds it) until the
        deadline: the same ten minutes the queue promises."""
        while True:
            try:
                return await self._client.start(project, fps=fps, quality=quality)
            except VideoRenderError as exc:
                if exc.status != 409 or time.monotonic() + self._poll_s > deadline:
                    raise
            await asyncio.sleep(self._poll_s)

    async def _run(
        self, video_id: uuid.UUID, live: _Live, project: bytes, *, fps: int, quality: str
    ) -> None:
        deadline = time.monotonic() + self._queue_wait_s
        try:
            try:
                await asyncio.wait_for(self._lock.acquire(), timeout=self._queue_wait_s)
            except TimeoutError:
                minutes = round(self._queue_wait_s / 60)
                await self._fail(
                    live,
                    video_id,
                    f"another video held the renderer for {minutes} minutes; ask again"
                    " once it is done",
                )
                return
            try:
                if live.cancelled:
                    await self._ended(video_id, live, ok=False)
                    return
                job = await self._start_job(project, fps=fps, quality=quality, deadline=deadline)
                del project
                if live.cancelled:
                    with contextlib.suppress(VideoRenderError):
                        await self._client.delete(job.id)
                    await self._ended(video_id, live, ok=False)
                    return
                live.job_id, live.queued = job.id, False
                await self._set(live.ctx, video_id, sidecar_job_id=job.id)
                await self._follow(video_id, live, job)
            finally:
                self._lock.release()
        except VideoRenderError as exc:
            await self._fail(live, video_id, str(exc))
        except Exception as exc:  # noqa: BLE001 - a render that dies must not read as running
            log.warning("video.render_crashed", video_id=str(video_id), exc_info=True)
            await self._fail(live, video_id, f"{type(exc).__name__}: {exc}")

    async def _follow(self, video_id: uuid.UUID, live: _Live, job: RenderJob) -> None:
        """Poll the sidecar until the job ends, keeping the row's progress current."""
        seen = (-1, -1)
        while job.state == "running":
            if (job.done, job.total) != seen:
                seen = (job.done, job.total)
                progress = min(0.99, job.done / job.total) if job.total else 0.0
                await self._set(
                    live.ctx,
                    video_id,
                    frames_done=job.done,
                    frames_total=job.total,
                    progress=progress,
                )
            await asyncio.sleep(self._poll_s)
            job = await self._client.status(job.id)
        if job.state != "done":
            await self._fail(live, video_id, job.error or f"the render was {job.state}")
            return
        await self._finish(video_id, live, job)

    async def _finish(self, video_id: uuid.UUID, live: _Live, job: RenderJob) -> None:
        size = 0

        async def counted() -> AsyncIterator[bytes]:
            nonlocal size
            async for chunk in self._client.stream_output(job.id):
                size += len(chunk)
                yield chunk

        blob = await self._blobs.put_stream(counted())
        poster: str | None = None
        try:
            poster = await self._blobs.put(await self._client.poster(job.id))
        except VideoRenderError:
            log.info("video.no_poster", video_id=str(video_id))
        async with scoped_session(self._maker, live.ctx) as session:
            row = await self._videos.get(session, video_id)
            fps = row.fps if row is not None else 30
            await self._videos.update_outcome(
                session,
                video_id,
                status="ready",
                blob_sha256=blob,
                poster_sha256=poster,
                size_bytes=size,
                # Frames over frame rate is the rendered length exactly; no ffprobe needed.
                duration_s=round(job.total / fps, 3) if job.total else None,
                frames_done=job.total,
                frames_total=job.total,
                progress=1.0,
                error=None,
                finished_at=datetime.now(UTC),
            )
        # The video is in the BlobStore now; the sidecar's copy only takes its scratch disk.
        with contextlib.suppress(VideoRenderError):
            await self._client.delete(job.id)
        await self._ended(video_id, live, ok=True)

    async def _fail(self, live: _Live, video_id: uuid.UUID, error: str) -> None:
        with contextlib.suppress(Exception):
            await self._set(
                live.ctx,
                video_id,
                status="failed",
                error=error[:500],
                finished_at=datetime.now(UTC),
            )
        await self._ended(video_id, live, ok=False)

    async def _ended(self, video_id: uuid.UUID, live: _Live, *, ok: bool) -> None:
        live.done.set()
        self._live.pop(video_id, None)
        if not live.notify:
            return
        title, ref = "", ""
        with contextlib.suppress(Exception):
            async with scoped_session(self._maker, live.ctx) as session:
                row = await self._videos.get(session, video_id)
            if row is not None:
                title = row.title
                ref = str(row.agent_session_id or "")
        named = f": {title}" if title else ""
        notify_owner(
            self._notify,
            Notification(
                kind=NOTIFY_KIND,
                title=f"Video ready{named}" if ok else f"Video failed{named}",
                body="Your video has finished rendering." if ok else "The render did not finish.",
                ref=ref,
            ),
        )

    async def boot_sweep(self, ctx: SessionContext) -> dict[str, int]:
        """Run once at api start on the owner's context: re-attach each `rendering` row whose
        sidecar job still exists, and mark the rest failed. Ops -> Update recreates the
        sidecar too, so a fail is the usual outcome, and it says why."""
        counts = {"reattached": 0, "failed": 0}
        async with scoped_session(self._maker, ctx) as session:
            rows = await self._videos.rendering(session)
        for row in rows:
            job: RenderJob | None = None
            if row.sidecar_job_id and self._client.enabled:
                try:
                    job = await self._client.status(row.sidecar_job_id)
                except VideoRenderError:
                    job = None
            # The tool that asked is long gone, so a re-attached render notifies.
            live = _Live(done=asyncio.Event(), ctx=ctx, notify=True, job_id=None, queued=False)
            if job is None or job.state not in ("running", "done"):
                live.notify = False
                # A job the sidecar finished badly while the api was away keeps its own reason.
                await self._fail(live, row.id, (job.error if job else "") or RESTARTED)
                counts["failed"] += 1
                continue
            live.job_id = job.id
            self._live[row.id] = live
            self._spawn(self._reattach(row.id, live, job))
            counts["reattached"] += 1
        if rows:
            log.info("video.boot_sweep", **counts)
        return counts

    async def _reattach(self, video_id: uuid.UUID, live: _Live, job: RenderJob) -> None:
        try:
            async with self._lock:
                await self._follow(video_id, live, job)
        except VideoRenderError as exc:
            await self._fail(live, video_id, str(exc))
        except Exception as exc:  # noqa: BLE001 - a render that dies must not read as running
            await self._fail(live, video_id, f"{type(exc).__name__}: {exc}")

    async def sidecar_state(self, job_id: str | None) -> str | None:
        """The sidecar's word on a job, for the debug route: its state, `gone`, or the error."""
        if not job_id:
            return None
        try:
            return (await self._client.status(job_id)).state
        except VideoRenderError as exc:
            return "gone" if exc.status == 404 else f"unreachable: {exc}"

    async def close(self) -> None:
        """Stop polling at shutdown. Rows stay `rendering` with their job id on purpose: the
        next boot sweep re-attaches them if the sidecar outlived this process."""
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
