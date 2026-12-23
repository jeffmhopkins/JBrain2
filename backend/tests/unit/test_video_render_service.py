"""`VideoRenderService` against a faked sidecar (httpx MockTransport), an in-memory BlobStore
and in-memory repos: a render runs to `ready` with its outputs stored, a failure lands on the
row, renders run one at a time and a second is refused after its wait, a tool's wait that runs
out turns into a notification, and the boot sweep re-attaches or fails what a restart left.
Then the hardening: transient polls retried, a stopped render's sidecar job always dropped, a
cancelled render storing nothing, one render queued at most and none packed while queued, the
follow limit, and pages and manifests taken only from the chat's own rows or as text."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import json
import sys
import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import numpy as np
import pytest
from PIL import Image

from jbrain import blob_refs
from jbrain.db.session import SessionContext
from jbrain.models.video import GeneratedVideo, VideoAssets, VideoDraft
from jbrain.notify import NotifyBus
from jbrain.video import render
from jbrain.video.mix import Loudness, LoudnessError
from jbrain.video.render import (
    BUSY,
    CANCELLED,
    FAILED,
    QUEUE_FULL,
    RESTARTED,
    STOPPED,
    TOO_LONG,
    UNREACHABLE,
    VideoBusyError,
    VideoProjectError,
    VideoRenderService,
)
from jbrain.videorender import VideoRenderClient, VideoRenderError
from tests.unit.test_video_project import PAGE, MemBlobs

OWNER = SessionContext(principal_id="owner-1", principal_kind="owner")
CHAT = uuid.UUID("11111111-1111-1111-1111-111111111111")
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"v" * 100
JPEG = b"\xff\xd8poster"


@dataclass
class FakeSession:
    ctx: SessionContext
    # The blob locks taken in it, released as its "transaction" ends.
    held: list[asyncio.Lock] = field(default_factory=list)

    async def execute(self, _statement: object) -> Any:
        """The one query the video tools make: a chat's builder sessions (`CREW_SESSIONS`)."""
        return SimpleNamespace(all=lambda: [(c,) for c in CREW_SESSIONS])


# The sessions `find_chat_video` reads as the chat's crew; a test adds a builder's.
CREW_SESSIONS: list[uuid.UUID] = []


class BlobLocks:
    """`blob_refs.lock_blobs` as asyncio locks, held until the fake session ends, and
    `blob_referenced` over the video rows plus `held`: what the race tests need of Postgres."""

    def install(self, patch: pytest.MonkeyPatch) -> BlobLocks:
        patch.setattr(render.blob_refs, "lock_blobs", self.lock)
        patch.setattr(render.blob_refs, "blob_referenced", self.referenced)
        return self

    def __init__(self, videos: FakeVideos | None = None) -> None:
        self.locks: dict[str, asyncio.Lock] = {}
        self.videos = videos
        self.held: set[str] = set()
        # Each reference check's owner_scoped: a narrowed one would hide firewalled rows.
        self.narrowed: list[bool] = []

    async def lock(self, session: FakeSession, shas: Any) -> list[str]:
        keys = sorted({s for s in shas if s is not None})
        for sha in keys:
            lock = self.locks.setdefault(sha, asyncio.Lock())
            if lock in session.held:
                continue  # Postgres' advisory locks are re-entrant within a transaction
            await lock.acquire()
            session.held.append(lock)
        return keys

    async def referenced(self, session: FakeSession, sha: str, **_kw: object) -> bool:
        self.narrowed.append(session.ctx.owner_scoped)
        cols = ("blob_sha256", "source_sha256", "poster_sha256", "html_sha256")
        rows = self.videos.rows.values() if self.videos is not None else ()
        return sha in self.held or any(getattr(r, c) == sha for r in rows for c in cols)


@asynccontextmanager
async def fake_scoped(_maker: object, ctx: SessionContext):
    session = FakeSession(ctx)
    try:
        yield session
    finally:
        for lock in session.held:
            lock.release()


class FakeVideos:
    """The repo over a dict. A row records the principal that made it, and a session for any
    other principal sees nothing: RLS, as far as these tests need it."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, GeneratedVideo] = {}
        self.owner_of: dict[uuid.UUID, str | None] = {}

    def _visible(self, session: Any, key: uuid.UUID) -> GeneratedVideo | None:
        row = self.rows.get(key)
        if row is None or self.owner_of[key] != session.ctx.principal_id:
            return None
        return row

    def add(self, principal: str | None = "owner-1", **over: Any) -> GeneratedVideo:
        values: dict[str, Any] = {
            "id": uuid.uuid4(),
            "agent_session_id": CHAT,
            "title": "Beach day",
            "html_sha256": "h" * 64,
            "manifest_id": None,
            "recipe": None,
            "blob_sha256": None,
            "poster_sha256": None,
            "source_sha256": None,
            "source_size_bytes": None,
            "audio_check": None,
            "width": 1280,
            "height": 720,
            "fps": 30,
            "duration_s": None,
            "size_bytes": None,
            "quality": "draft",
            "status": "rendering",
            "progress": 0.0,
            "frames_done": 0,
            "frames_total": 0,
            "error": None,
            "sidecar_job_id": None,
            "created_at": datetime(2026, 12, 15, tzinfo=UTC),
            "finished_at": None,
        }
        values.update(over)
        row = GeneratedVideo(**values)
        self.rows[row.id] = row
        self.owner_of[row.id] = principal
        return row

    async def insert(self, session: Any, **kw: Any) -> GeneratedVideo:
        return self.add(principal=session.ctx.principal_id, **kw)

    async def get(self, session: Any, video_id: Any) -> GeneratedVideo | None:
        try:
            key = video_id if isinstance(video_id, uuid.UUID) else uuid.UUID(str(video_id))
        except ValueError:
            return None
        return self._visible(session, key)

    async def recent(self, session: Any, *, limit: int) -> list[GeneratedVideo]:
        return [r for k, r in self.rows.items() if self._visible(session, k)][:limit]

    async def rendering(self, session: Any) -> list[GeneratedVideo]:
        return [r for r in await self.recent(session, limit=1000) if r.status == "rendering"]

    async def in_chat(self, session: Any, chat: uuid.UUID, *, limit: int) -> list[GeneratedVideo]:
        """Newest first, as the repo orders them: the dict holds them oldest first."""
        mine = [r for r in await self.recent(session, limit=1000) if r.agent_session_id == chat]
        return mine[::-1][:limit]

    async def update_outcome(self, session: Any, video_id: Any, **values: Any) -> Any:
        row = await self.get(session, video_id)
        if row is not None:
            for name, value in values.items():
                setattr(row, name, value)
        return row

    async def rendering_for_update(self, session: Any, video_id: Any) -> Any:
        row = await self.get(session, video_id)
        return row if row is not None and row.status == "rendering" else None

    async def fail_rendering(
        self, session: Any, video_id: Any, *, error: str, at: datetime
    ) -> bool:
        row = await self.get(session, video_id)
        if row is None or row.status != "rendering":
            return False
        row.status, row.error, row.finished_at = "failed", error, at
        return True

    async def holds_blob(self, session: Any, sha: str) -> bool:
        return any(r.blob_sha256 == sha for r in self.rows.values())

    async def delete(self, session: Any, video_id: Any) -> bool:
        row = await self.get(session, video_id)
        if row is None:
            return False
        del self.rows[row.id]
        return True


class FakeAssets:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, VideoAssets] = {}

    def add(self, manifest: dict[str, Any], chat: uuid.UUID = CHAT) -> VideoAssets:
        row = VideoAssets(id=uuid.uuid4(), agent_session_id=chat, manifest=manifest)
        self.rows[row.id] = row
        return row

    async def get(self, session: Any, manifest_id: Any) -> VideoAssets | None:
        return self.rows.get(manifest_id)


class FakeDrafts:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, VideoDraft] = {}

    def add(self, html_sha256: str, chat: uuid.UUID = CHAT, **over: Any) -> VideoDraft:
        row = VideoDraft(
            id=uuid.uuid4(), agent_session_id=chat, html_sha256=html_sha256, rounds=0, **over
        )
        self.rows[row.id] = row
        return row

    async def get(
        self, session: Any, draft_id: Any, *, agent_session_id: uuid.UUID
    ) -> VideoDraft | None:
        row = self.rows.get(draft_id)
        return row if row is not None and row.agent_session_id == agent_session_id else None


@dataclass
class FakeJob:
    id: str
    # The states GET /jobs/{id} answers, in turn; the last one sticks.
    script: list[dict[str, Any]]
    project: bytes = b""
    deleted: bool = False


@dataclass
class FakeSidecar:
    """The sidecar's HTTP API (deploy/videorender/server.py), scripted per job."""

    scripts: list[list[dict[str, Any]]] = field(default_factory=list)
    jobs: dict[str, FakeJob] = field(default_factory=dict)
    busy_starts: int = 0
    poster: bool = True
    started: list[dict[str, str]] = field(default_factory=list)
    # What GET /healthz names as the job it is busy with.
    busy: str | None = None
    # A job that holds the renderer (409 to every start) until it is deleted.
    busy_while: FakeJob | None = None
    # Answers given to GET /jobs/{id} before any scripted state, in turn: status codes.
    status_errors: list[int] = field(default_factory=list)
    output_status: int = 200
    source_status: int = 200
    # The render's own file, as the sidecar keeps it when its delivery pass re-encoded.
    source: bytes | None = None
    # Called on each job status poll, before it is answered.
    on_status: Any = None

    def _out(self, job: FakeJob, step: dict[str, Any]) -> dict[str, Any]:
        base = {"id": job.id, "stage": "capture", "done": 0, "total": 0, "error": ""}
        kept = self.source is not None and step.get("state") == "done"
        source = {"source_bytes": len(self.source or b"") if kept else None, "has_source": kept}
        return {**base, "elapsed_s": 1.0, "size_bytes": None, **source, **step}

    def handler(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        if self.busy_while is not None and self.busy_while.deleted:
            self.busy, self.busy_while = None, None
        if parts == ["healthz"]:
            return httpx.Response(200, json={"ok": True, "busy_job": self.busy})
        if request.method == "POST" and parts == ["jobs"]:
            if self.busy_while is not None:
                return httpx.Response(409, json={"detail": "a render is already running"})
            if self.busy_starts:
                self.busy_starts -= 1
                return httpx.Response(409, json={"detail": "a render is already running"})
            job = FakeJob(
                id=uuid.uuid4().hex,
                script=self.scripts.pop(0) if self.scripts else [{"state": "done"}],
                project=request.content,
            )
            self.jobs[job.id] = job
            self.started.append(dict(request.url.params))
            return httpx.Response(202, json=self._out(job, {"state": "running"}))
        job = self.jobs.get(parts[1]) if len(parts) >= 2 else None
        if job is None or job.deleted:
            return httpx.Response(404, json={"detail": "no such job"})
        if request.method == "DELETE":
            job.deleted = True
            return httpx.Response(200, json=self._out(job, {"state": "cancelled"}))
        if len(parts) == 3 and parts[2] == "output":
            if self.output_status != 200:
                return httpx.Response(self.output_status, text="disk error")
            return httpx.Response(200, content=MP4)
        if len(parts) == 3 and parts[2] == "source":
            if self.source is None:
                return httpx.Response(404, json={"detail": "no original"})
            if self.source_status != 200:
                return httpx.Response(self.source_status, text="disk error")
            return httpx.Response(200, content=self.source)
        if len(parts) == 3 and parts[2] == "poster":
            if not self.poster:
                return httpx.Response(409, json={"detail": "job is done"})
            return httpx.Response(200, content=JPEG)
        if self.on_status is not None:
            self.on_status(job)
        if self.status_errors:
            return httpx.Response(self.status_errors.pop(0), json={"detail": "hiccup"})
        step = job.script.pop(0) if len(job.script) > 1 else job.script[0]
        return httpx.Response(200, json=self._out(job, step))


@pytest.fixture(autouse=True)
def _scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "scoped_session", fake_scoped)


@dataclass
class Rig:
    service: VideoRenderService
    sidecar: FakeSidecar
    videos: FakeVideos
    assets: FakeAssets
    drafts: FakeDrafts
    blobs: MemBlobs
    bus: NotifyBus
    page: str
    locks: BlobLocks


async def _rig(
    *,
    queue_wait_s: float = 5.0,
    url: str = "http://videorender",
    follow_limit_s: float | None = None,
) -> Rig:
    sidecar = FakeSidecar()
    blobs = MemBlobs()
    videos, assets, drafts, bus = FakeVideos(), FakeAssets(), FakeDrafts(), NotifyBus()
    client = VideoRenderClient(url, transport=httpx.MockTransport(sidecar.handler))
    service = VideoRenderService(
        object(),  # type: ignore[arg-type]
        blobs,
        client,
        notify=bus,
        videos=videos,  # type: ignore[arg-type]
        assets=assets,  # type: ignore[arg-type]
        drafts=drafts,  # type: ignore[arg-type]
        poll_s=0.01,
        queue_wait_s=queue_wait_s,
        follow_limit_s=follow_limit_s,
        jb_audio=b"// jb",
        strip_retry_s=0.01,
    )
    page = await blobs.put(PAGE.encode())
    # Undone after the test by `_unpatch`: a rig is built inside a test, not by a fixture.
    patch = pytest.MonkeyPatch()
    _PATCHES.append(patch)
    locks = BlobLocks(videos).install(patch)
    return Rig(service, sidecar, videos, assets, drafts, blobs, bus, page, locks)


_PATCHES: list[pytest.MonkeyPatch] = []


@pytest.fixture(autouse=True)
def _unpatch() -> Iterator[None]:
    yield
    while _PATCHES:
        _PATCHES.pop().undo()


def _running(done: int, total: int) -> dict[str, Any]:
    return {"state": "running", "done": done, "total": total}


async def _start(rig: Rig, **kw: Any) -> GeneratedVideo:
    args: dict[str, Any] = {
        "html": PAGE,
        "width": 1280,
        "height": 720,
        "agent_session_id": CHAT,
        "title": "Beach day",
    }
    args.update(kw)
    return await rig.service.start_render(OWNER, **args)


async def test_a_render_runs_to_ready_with_its_outputs_stored() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append(
        [_running(0, 90), _running(45, 90), {"state": "done", "done": 90, "total": 90}]
    )
    row = await _start(rig, quality="standard", fps=30, recipe="slideshow")
    assert row.status == "rendering"
    assert await rig.service.wait(row.id, 5) is True

    assert row.status == "ready" and row.error is None
    assert row.blob_sha256 is not None and rig.blobs.data[row.blob_sha256] == MP4
    assert row.poster_sha256 is not None and rig.blobs.data[row.poster_sha256] == JPEG
    assert row.size_bytes == len(MP4)
    assert row.duration_s == 3.0  # 90 frames at 30 fps
    assert (row.frames_done, row.frames_total, row.progress) == (90, 90, 1.0)
    assert row.sidecar_job_id in rig.sidecar.jobs and row.finished_at is not None
    assert rig.sidecar.started == [{"fps": "30", "quality": "standard"}]
    # Stored, so the sidecar's scratch copy is dropped.
    assert rig.sidecar.jobs[row.sidecar_job_id].deleted
    # The tool was still waiting when it finished: no notification.
    assert rig.service.live(row.id) is None


async def test_a_lighter_stream_keeps_the_renders_original_for_download() -> None:
    """The owner's ask: stream the delivery file, download the full-quality render."""
    rig = await _rig()
    original = rig.sidecar.source = b"\x00\x00\x00\x18ftypmp42" + b"o" * 900
    row = await _start(rig, quality="standard")
    assert await rig.service.wait(row.id, 5) is True
    assert row.status == "ready"
    assert row.blob_sha256 is not None and rig.blobs.data[row.blob_sha256] == MP4
    assert row.source_sha256 is not None
    assert rig.blobs.data[row.source_sha256] == original
    assert (row.size_bytes, row.source_size_bytes) == (len(MP4), len(original))
    assert row.sidecar_job_id is not None and rig.sidecar.jobs[row.sidecar_job_id].deleted


async def test_a_render_light_enough_to_stream_is_one_file() -> None:
    rig = await _rig()
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert row.status == "ready" and row.blob_sha256 is not None
    assert (row.source_sha256, row.source_size_bytes) == (None, None)
    assert len(rig.blobs.data) == 3  # the page, the video, the poster


async def test_progress_is_written_while_it_runs() -> None:
    rig = await _rig()
    gate = asyncio.Event()
    rig.sidecar.scripts.append([_running(30, 90)])
    row = await _start(rig)
    for _ in range(200):
        if row.frames_done == 30:
            gate.set()
            break
        await asyncio.sleep(0.01)
    assert gate.is_set()
    assert row.status == "rendering" and row.frames_total == 90
    assert row.progress == pytest.approx(30 / 90)
    live = rig.service.live(row.id)
    assert live is not None and live["queued"] is False and live["job_id"]
    await rig.service.close()


async def test_a_sidecar_failure_lands_on_the_row() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 9), {"state": "failed", "error": "frame 3 timed out"}])
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    # The sidecar's own words go to the log; the row says what kind of failure it was.
    assert (row.status, row.error) == ("failed", FAILED)
    assert row.blob_sha256 is None
    assert rig.sidecar.jobs[row.sidecar_job_id or ""].deleted


async def test_a_job_with_no_error_text_still_says_what_happened() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([{"state": "cancelled"}])
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", CANCELLED)


async def test_a_missing_poster_still_makes_a_video() -> None:
    rig = await _rig()
    rig.sidecar.poster = False
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert row.status == "ready" and row.poster_sha256 is None


async def test_a_sidecar_busy_with_a_probe_is_waited_out() -> None:
    rig = await _rig()
    rig.sidecar.busy_starts = 2
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert row.status == "ready"


async def test_a_sidecar_busy_past_the_deadline_is_refused() -> None:
    rig = await _rig(queue_wait_s=0.05)
    rig.sidecar.busy_starts = 1000
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", BUSY)


async def test_renders_run_one_at_a_time() -> None:
    rig = await _rig()
    rig.sidecar.scripts += [[_running(1, 2)] * 20 + [{"state": "done", "total": 2}]] * 2
    first = await _start(rig)
    second = await _start(rig)
    await asyncio.sleep(0.05)
    live = rig.service.live(second.id)
    assert live is not None and live["queued"] is True and live["job_id"] is None
    assert len(rig.sidecar.started) == 1
    await rig.service.wait(first.id, 5)
    await rig.service.wait(second.id, 5)
    assert (first.status, second.status) == ("ready", "ready")
    assert len(rig.sidecar.started) == 2


async def test_a_second_render_that_waits_too_long_is_refused_with_a_reason() -> None:
    """A holder stuck before it makes any progress (here its page read never returns) gives
    the queued render up after the queue's wait."""
    rig = await _rig(queue_wait_s=0.1)
    stuck, real_get = asyncio.Event(), rig.blobs.get
    calls = 0

    async def get(sha: str) -> bytes:
        nonlocal calls
        calls += 1
        if calls == 1:
            await stuck.wait()
        return await real_get(sha)

    rig.blobs.get = get  # type: ignore[method-assign]
    first = await _start(rig)
    second = await _start(rig)
    assert await rig.service.wait(second.id, 5) is True
    assert second.status == "failed"
    assert "another video held the renderer for 1 minute without progress" in (second.error or "")
    assert first.status == "rendering"
    stuck.set()
    await rig.service.close()


async def test_a_queued_render_waits_out_a_long_render_past_the_queue_wait() -> None:
    """The holder is following its job within its own limit: the render behind it waits for
    that, not the flat queue wait (a 14-minute full render failed the one queued behind it)."""
    rig = await _rig(queue_wait_s=0.05, follow_limit_s=0.6)
    rig.sidecar.scripts.append([_running(1, 2)])  # the first runs to its follow limit
    first = await _start(rig)
    second = await _start(rig)
    assert await rig.service.wait(second.id, 5) is True
    assert (first.status, first.error) == ("failed", TOO_LONG)
    assert second.status == "ready"


async def test_a_busy_job_nothing_here_follows_is_dropped_so_renders_can_start() -> None:
    """A job whose status and delete both went unanswered runs on in the sidecar; seen busy
    twice with no render or probe here owning it, it is deleted and the render starts."""
    rig = await _rig()
    orphan = render_orphan(rig)
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert row.status == "ready"
    assert orphan.deleted


async def test_a_busy_job_a_debug_probe_may_own_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(render, "_probing", lambda: True)
    rig = await _rig(queue_wait_s=0.1)
    orphan = render_orphan(rig)
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert (row.status, row.error) == ("failed", BUSY)
    assert not orphan.deleted


async def test_a_stop_while_the_project_builds_ends_it_at_the_next_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """stop_video says the renderer is free: a stop mid-build must not let the build run on
    and start a sidecar job anyway."""
    rig = await _rig()
    in_mix, release = asyncio.Event(), asyncio.Event()
    real_mix = render.apply_mix

    async def slow_mix(*a: Any, **k: Any) -> Any:
        in_mix.set()
        await release.wait()
        return await real_mix(*a, **k)

    packed: list[int] = []
    real_pack = render.pack_project
    monkeypatch.setattr(render, "apply_mix", slow_mix)
    monkeypatch.setattr(render, "pack_project", lambda f: packed.append(1) or real_pack(f))
    row = await _start(rig)
    await asyncio.wait_for(in_mix.wait(), 5)
    ended = rig.service.ended(row.id)
    assert ended is not None
    assert await rig.service.stop(OWNER, row.id) is True
    release.set()
    await asyncio.wait_for(ended.wait(), 5)
    assert rig.sidecar.started == [] and packed == []  # the 1 GB tar was never made
    assert (row.status, row.error) == ("failed", STOPPED)


async def test_a_sidecar_refusal_of_the_project_says_what_it_refused() -> None:
    rig = await _rig()

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/jobs":
            return httpx.Response(413, json={"detail": "video is 1200 s; the most is 900 s"})
        return rig.sidecar.handler(request)

    rig.service._client = VideoRenderClient(  # noqa: SLF001 - one route answered differently
        "http://videorender", transport=httpx.MockTransport(refuse)
    )
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert row.status == "failed"
    assert row.error == "the renderer refused the project: video is 1200 s; the most is 900 s"


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_a_start_the_api_was_denied_or_lost_is_not_the_projects_refusal(status: int) -> None:
    rig = await _rig()

    def deny(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/jobs":
            return httpx.Response(status, json={"detail": "no"})
        return rig.sidecar.handler(request)

    rig.service._client = VideoRenderClient(  # noqa: SLF001 - one route answered differently
        "http://videorender", transport=httpx.MockTransport(deny)
    )
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert row.status == "failed"
    assert row.error is not None and "refused the project" not in row.error


def render_orphan(rig: Rig) -> FakeJob:
    """A running sidecar job no row names, which answers 409 to every start while it lives."""
    job = FakeJob(id="orphan", script=[_running(1, 2)])
    rig.sidecar.jobs[job.id] = job
    rig.sidecar.busy = job.id
    rig.sidecar.busy_while = job
    return job


async def test_a_wait_that_runs_out_turns_into_a_notification() -> None:
    rig = await _rig()
    inbox = rig.bus.subscribe()
    release = [_running(1, 2)] * 30 + [{"state": "done", "total": 2}]
    rig.sidecar.scripts.append(release)
    row = await _start(rig)
    assert await rig.service.wait(row.id, 0.01) is False
    note = await asyncio.wait_for(inbox.get(), timeout=5)
    assert (note.kind, note.title, note.ref) == ("video_ready", "Video ready: Beach day", str(CHAT))
    assert row.status == "ready"


async def test_a_failed_render_after_the_wait_notifies_too() -> None:
    rig = await _rig()
    inbox = rig.bus.subscribe()
    rig.sidecar.scripts.append([_running(1, 2)] * 30 + [{"state": "failed", "error": "oom"}])
    row = await _start(rig)
    assert await rig.service.wait(str(row.id), 0.01) is False
    note = await asyncio.wait_for(inbox.get(), timeout=5)
    assert note.title == "Video failed: Beach day"


async def test_waiting_on_a_render_this_process_does_not_run_returns_at_once() -> None:
    rig = await _rig()
    assert await rig.service.wait(uuid.uuid4(), 10) is True


async def test_a_project_that_cannot_be_built_records_nothing() -> None:
    rig = await _rig()
    with pytest.raises(VideoProjectError, match="internet"):
        await _start(rig, html='<img src="https://example.com/x.png">')
    gone = rig.drafts.add("0" * 64)
    with pytest.raises(VideoProjectError, match="no longer stored"):
        await _start(rig, html=None, draft_id=gone.id)
    with pytest.raises(VideoProjectError, match="quality"):
        await _start(rig, quality="ultra")
    assert rig.videos.rows == {}


async def test_another_chats_manifest_is_refused() -> None:
    rig = await _rig()
    theirs = rig.assets.add({"pictures": []}, chat=uuid.uuid4())
    with pytest.raises(VideoProjectError, match="assets are gone"):
        await _start(rig, manifest_id=theirs.id)
    with pytest.raises(VideoProjectError, match="assets are gone"):
        await _start(rig, manifest_id=uuid.uuid4())


async def test_the_manifests_assets_reach_the_sidecar() -> None:
    rig = await _rig()
    pic = await rig.blobs.put(b"jpeg-bytes")
    mine = rig.assets.add({"pictures": [{"name": "p1.jpg", "sha256": pic}]})
    row = await _start(rig, manifest_id=mine.id)
    await rig.service.wait(row.id, 5)
    sent = next(iter(rig.sidecar.jobs.values())).project
    assert b"assets/p1.jpg" in sent and b"jpeg-bytes" in sent
    assert row.manifest_id == mine.id


async def test_an_unconfigured_box_refuses() -> None:
    rig = await _rig(url="")
    assert rig.service.enabled is False
    with pytest.raises(VideoProjectError, match="not configured"):
        await _start(rig)


async def test_rerender_is_the_same_page_at_full_quality_and_notifies() -> None:
    rig = await _rig()
    draft = rig.videos.add(status="ready", blob_sha256="b" * 64, html_sha256=rig.page)
    made = await rig.service.rerender(OWNER, str(draft.id))
    assert made is not None and made.id != draft.id
    assert (made.quality, made.html_sha256, made.title) == ("standard", rig.page, "Beach day")
    live = rig.service.live(made.id)
    assert live is not None and live["notify"] is True
    await rig.service.wait(made.id, 5)
    assert made.status == "ready"
    stranger = SessionContext(principal_id="someone-else", principal_kind="owner")
    assert await rig.service.rerender(stranger, str(draft.id)) is None


async def test_cancel_stops_a_running_render() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)])
    row = await _start(rig)
    for _ in range(200):
        live = rig.service.live(row.id)
        if live and live["job_id"]:
            break
        await asyncio.sleep(0.01)
    await rig.service.cancel(row.id)
    await rig.service.wait(row.id, 5)
    # The route deletes the row; nothing more is written to it.
    assert (row.status, row.error) == ("rendering", None)
    assert next(iter(rig.sidecar.jobs.values())).deleted
    assert rig.service.live(row.id) is None
    await rig.service.cancel(uuid.uuid4())  # nothing to stop: a no-op


async def test_stop_ends_a_running_render_and_keeps_its_row_as_stopped() -> None:
    rig = await _rig()
    inbox = rig.bus.subscribe()
    rig.sidecar.scripts.append([_running(1, 2)])
    row = await _start(rig, notify_when_done=True)
    for _ in range(200):
        live = rig.service.live(row.id)
        if live and live["job_id"]:
            break
        await asyncio.sleep(0.01)
    assert await rig.service.stop(OWNER, row.id) is True
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", STOPPED)
    assert next(iter(rig.sidecar.jobs.values())).deleted
    assert rig.service.live(row.id) is None
    # Stopped on purpose, so nothing reaches the owner's devices.
    await asyncio.sleep(0.05)
    assert inbox.empty()


async def test_stop_leaves_a_finished_video_alone() -> None:
    rig = await _rig()
    done = rig.videos.add(status="ready", blob_sha256="b" * 64)
    assert await rig.service.stop(OWNER, done.id) is False
    assert (done.status, done.error) == ("ready", None)


async def test_stop_frees_a_queued_render_before_it_starts() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)] * 10 + [{"state": "done", "total": 2}])
    first = await _start(rig)
    second = await _start(rig)
    assert await rig.service.stop(OWNER, second.id) is True
    assert (second.status, second.error) == ("failed", STOPPED)
    await rig.service.wait(first.id, 5)
    assert first.status == "ready" and len(rig.sidecar.started) == 1


async def test_a_stopped_render_whose_queue_wait_runs_out_still_reads_stopped() -> None:
    rig = await _rig(queue_wait_s=0.2)
    rig.sidecar.scripts.append([_running(1, 2)] * 100 + [{"state": "done", "total": 2}])
    first = await _start(rig)
    second = await _start(rig)
    assert await rig.service.stop(OWNER, second.id) is True
    await asyncio.sleep(0.4)  # past the wait the stopped render's task was still in
    assert (second.status, second.error) == ("failed", STOPPED)
    await rig.service.cancel(first.id)


async def test_a_stop_that_loses_to_the_finish_keeps_the_ready_notice() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)] * 100)
    row = await _start(rig, notify_when_done=True)
    live = rig.service._live[row.id]
    row.status = "ready"  # the render committed just before the stop's write
    assert await rig.service.stop(OWNER, row.id) is False
    assert live.notify is True


async def test_a_render_cancelled_while_queued_never_starts() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)] * 10 + [{"state": "done", "total": 2}])
    first = await _start(rig)
    second = await _start(rig)
    await rig.service.cancel(second.id)
    await rig.service.wait(first.id, 5)
    await rig.service.wait(second.id, 5)
    assert len(rig.sidecar.started) == 1


# --- The boot sweep --------------------------------------------------------------------


async def test_the_boot_sweep_reattaches_a_job_the_sidecar_still_has() -> None:
    rig = await _rig()
    inbox = rig.bus.subscribe()
    job_id = "j" * 32
    rig.sidecar.jobs[job_id] = render_job = FakeJob(
        id=job_id, script=[_running(5, 10), {"state": "done", "done": 10, "total": 10}]
    )
    row = rig.videos.add(sidecar_job_id=job_id, fps=10)
    counts = await rig.service.boot_sweep(OWNER)
    assert counts == {"reattached": 1, "failed": 0, "untracked": 0}
    await rig.service.wait(row.id, 5)
    assert row.status == "ready" and row.duration_s == 1.0
    assert render_job.deleted
    # The tool that asked is long gone, so it says so on the owner's devices.
    assert (await asyncio.wait_for(inbox.get(), timeout=5)).kind == "video_ready"


async def test_a_reattached_builders_video_tells_the_owner_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A builder's render never notifies (BUILDER_AGENTS_PLAN B4c), a restart included: its
    title is a web-steered child's words, and jerv places the video."""
    rig = await _rig()
    inbox = rig.bus.subscribe()
    builder = uuid.uuid4()
    monkeypatch.setattr(sys.modules[__name__], "CREW_SESSIONS", [builder])
    job_id = "k" * 32
    rig.sidecar.jobs[job_id] = FakeJob(
        id=job_id, script=[_running(5, 10), {"state": "done", "done": 10, "total": 10}]
    )
    row = rig.videos.add(sidecar_job_id=job_id, fps=10, agent_session_id=builder)
    counts = await rig.service.boot_sweep(OWNER)
    assert counts["reattached"] == 1
    await rig.service.wait(row.id, 5)
    assert row.status == "ready"
    assert inbox.empty()


async def test_the_boot_sweep_fails_what_the_sidecar_lost() -> None:
    rig = await _rig()
    inbox = rig.bus.subscribe()
    gone = rig.videos.add(sidecar_job_id="lost")
    never_started = rig.videos.add(sidecar_job_id=None)
    rig.sidecar.jobs["dead"] = FakeJob(id="dead", script=[{"state": "failed", "error": "x"}])
    dead = rig.videos.add(sidecar_job_id="dead")
    finished = rig.videos.add(status="ready", blob_sha256="b" * 64)
    counts = await rig.service.boot_sweep(OWNER)
    assert counts == {"reattached": 0, "failed": 3, "untracked": 0}
    for row in (gone, never_started):
        assert (row.status, row.error) == ("failed", RESTARTED)
    assert (dead.status, dead.error) == ("failed", FAILED)
    # A finished job's scratch is dropped with it.
    assert rig.sidecar.jobs["dead"].deleted
    assert finished.status == "ready"
    assert inbox.empty()


async def test_the_boot_sweep_fails_everything_when_the_sidecar_is_unreachable() -> None:
    sidecar_down = httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ConnectError("x")))
    rig = await _rig()
    rig.service._client = VideoRenderClient("http://videorender", transport=sidecar_down)
    row = rig.videos.add(sidecar_job_id="anything")
    # Unanswered is not the same as gone: it is followed, and following fails it properly.
    assert await rig.service.boot_sweep(OWNER) == {"reattached": 1, "failed": 0, "untracked": 0}
    await rig.service.wait(row.id, 30)
    assert row.status == "failed" and row.error != RESTARTED


async def test_the_boot_sweep_sees_only_its_contexts_rows() -> None:
    rig = await _rig()
    theirs = rig.videos.add(principal="someone-else", sidecar_job_id="lost")
    counts = await rig.service.boot_sweep(OWNER)
    assert counts == {"reattached": 0, "failed": 0, "untracked": 0}
    assert theirs.status == "rendering"


async def test_the_sidecars_word_on_a_job() -> None:
    rig = await _rig()
    rig.sidecar.jobs["j1"] = FakeJob(id="j1", script=[_running(1, 2)])
    assert await rig.service.sidecar_state("j1") == "running"
    assert await rig.service.sidecar_state("nope") == "gone"
    assert await rig.service.sidecar_state(None) is None


def test_the_fake_sidecar_answers_like_the_real_one() -> None:
    """The fake's job shape is the real server's `JobOut`, which the client parses."""
    sidecar = FakeSidecar()
    resp = sidecar.handler(httpx.Request("POST", "http://v/jobs?fps=30&quality=draft"))
    body = json.loads(resp.content)
    assert set(body) == {
        "id",
        "state",
        "stage",
        "done",
        "total",
        "error",
        "elapsed_s",
        "size_bytes",
        "source_bytes",
        "has_source",
    }


# --- Hardening: retries, cleanup, cancellation, the queue, limits, provenance -----------


async def _job_of(rig: Rig, row: GeneratedVideo) -> FakeJob:
    for _ in range(300):
        live = rig.service.live(row.id)
        if live and live["job_id"]:
            return rig.sidecar.jobs[str(live["job_id"])]
        await asyncio.sleep(0.01)
    raise AssertionError("the render never started")


async def test_a_transient_status_error_is_retried_not_fatal() -> None:
    rig = await _rig()
    rig.sidecar.status_errors = [503, 502]
    rig.sidecar.scripts.append([_running(1, 2), {"state": "done", "total": 2}])
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert row.status == "ready"


async def test_a_sidecar_that_stays_down_fails_the_render_and_drops_its_job() -> None:
    rig = await _rig()
    rig.sidecar.status_errors = [503] * (render.STATUS_RETRIES + 1)
    rig.sidecar.scripts.append([_running(1, 2)])
    row = await _start(rig)
    await rig.service.wait(row.id, 30)
    assert (row.status, row.error) == ("failed", UNREACHABLE)
    assert rig.sidecar.jobs[row.sidecar_job_id or ""].deleted


async def test_a_job_the_sidecar_lost_mid_render_reads_as_a_restart() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)])
    row = await _start(rig)
    (await _job_of(rig, row)).deleted = True  # the sidecar was recreated: it now 404s
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", RESTARTED)


async def test_a_refused_status_is_not_retried_and_the_job_is_dropped() -> None:
    rig = await _rig()
    rig.sidecar.status_errors = [400]
    rig.sidecar.scripts.append([_running(1, 2)])
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", FAILED)
    assert rig.sidecar.jobs[row.sidecar_job_id or ""].deleted


async def test_a_failure_fetching_the_output_drops_the_job() -> None:
    rig = await _rig()
    rig.sidecar.output_status = 500
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", UNREACHABLE)
    assert rig.sidecar.jobs[row.sidecar_job_id or ""].deleted


async def test_a_reattached_render_that_fails_drops_its_job() -> None:
    rig = await _rig()
    rig.sidecar.jobs["j1"] = job = FakeJob(id="j1", script=[_running(1, 2)])
    row = rig.videos.add(sidecar_job_id="j1")
    await rig.service.boot_sweep(OWNER)
    rig.sidecar.status_errors = [418]
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", FAILED)
    assert job.deleted


async def test_the_boot_sweep_drops_a_busy_job_no_row_names() -> None:
    rig = await _rig()
    rig.sidecar.jobs["orphan"] = orphan = FakeJob(id="orphan", script=[_running(1, 2)])
    rig.sidecar.busy = "orphan"
    counts = await rig.service.boot_sweep(OWNER)
    assert counts == {"reattached": 0, "failed": 0, "untracked": 1}
    assert orphan.deleted


async def test_the_boot_sweep_keeps_the_busy_job_it_reattached() -> None:
    rig = await _rig()
    rig.sidecar.jobs["j1"] = job = FakeJob(id="j1", script=[_running(1, 2)])
    rig.sidecar.busy = "j1"
    rig.videos.add(sidecar_job_id="j1")
    counts = await rig.service.boot_sweep(OWNER)
    assert counts == {"reattached": 1, "failed": 0, "untracked": 0}
    assert not job.deleted
    await rig.service.close()


async def test_a_render_cancelled_as_it_finishes_stores_nothing() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2), {"state": "done", "total": 2}])
    row = await _start(rig)
    live = rig.service._live[row.id]

    def _cancel_on_done(job: FakeJob) -> None:
        if len(job.script) == 1:  # this poll answers `done`
            live.cancelled = True

    rig.sidecar.on_status = _cancel_on_done
    await rig.service.wait(row.id, 5)
    assert (row.status, row.blob_sha256, row.error) == ("rendering", None, None)
    assert rig.sidecar.jobs[row.sidecar_job_id or ""].deleted
    assert rig.blobs.data.keys().isdisjoint({hashlib.sha256(MP4).hexdigest()})


async def test_a_render_that_runs_past_its_limit_is_stopped() -> None:
    rig = await _rig(follow_limit_s=0.05)
    rig.sidecar.scripts.append([_running(1, 2)])  # never ends
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", TOO_LONG)
    assert rig.sidecar.jobs[row.sidecar_job_id or ""].deleted


async def test_one_render_waits_and_a_third_is_refused() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)] * 20 + [{"state": "done", "total": 2}])
    first = await _start(rig)
    await _start(rig)
    with pytest.raises(VideoBusyError, match=QUEUE_FULL):
        await _start(rig)
    assert len(rig.videos.rows) == 2
    await rig.service.wait(first.id, 5)


async def test_a_queued_render_reads_no_asset_until_it_holds_the_renderer() -> None:
    rig = await _rig()
    pic = await rig.blobs.put(b"jpeg-bytes")
    mine = rig.assets.add({"pictures": [{"name": "p1.jpg", "sha256": pic}]})
    rig.sidecar.scripts.append([_running(1, 2)] * 20 + [{"state": "done", "total": 2}])
    first = await _start(rig)
    await _job_of(rig, first)
    rig.blobs.reads.clear()
    second = await _start(rig, manifest_id=mine.id)
    await asyncio.sleep(0.05)
    assert rig.service.live(second.id) == {"queued": True, "job_id": None, "notify": False}
    assert pic not in rig.blobs.reads
    await rig.service.wait(first.id, 5)
    await rig.service.wait(second.id, 5)
    assert second.status == "ready" and pic in rig.blobs.reads


async def test_page_text_is_stored_by_the_service() -> None:
    rig = await _rig()
    row = await _start(rig, html=PAGE + "<!-- v2 -->")
    assert rig.blobs.data[row.html_sha256] == (PAGE + "<!-- v2 -->").encode()
    await rig.service.wait(row.id, 5)


async def test_a_draft_renders_with_its_own_manifest() -> None:
    rig = await _rig()
    pic = await rig.blobs.put(b"jpeg-bytes")
    mine = rig.assets.add({"pictures": [{"name": "p1.jpg", "sha256": pic}]})
    draft = rig.drafts.add(rig.page, manifest_id=mine.id)
    row = await _start(rig, html=None, draft_id=draft.id)
    assert (row.html_sha256, row.manifest_id) == (rig.page, mine.id)
    await rig.service.wait(row.id, 5)
    assert row.status == "ready"


async def test_another_chats_draft_is_refused() -> None:
    rig = await _rig()
    theirs = rig.drafts.add(rig.page, chat=uuid.uuid4())
    with pytest.raises(VideoProjectError, match="draft is gone"):
        await _start(rig, html=None, draft_id=theirs.id)
    assert rig.videos.rows == {}


async def test_the_page_is_a_draft_or_text_never_both_or_neither() -> None:
    rig = await _rig()
    draft = rig.drafts.add(rig.page)
    with pytest.raises(VideoProjectError, match="not both"):
        await _start(rig, draft_id=draft.id)
    with pytest.raises(VideoProjectError, match="not both"):
        await _start(rig, html=None)


async def test_a_stored_page_over_the_limit_is_refused_by_its_size() -> None:
    rig = await _rig()
    big = await rig.blobs.put(b"x" * (render.MAX_HTML_BYTES + 1))
    rig.blobs.reads.clear()
    draft = rig.drafts.add(big)
    with pytest.raises(VideoProjectError, match="over 2 MB"):
        await _start(rig, html=None, draft_id=draft.id)
    assert rig.blobs.reads == []


async def test_a_manifest_on_a_video_with_no_chat_matches_nothing() -> None:
    rig = await _rig()
    mine = rig.assets.add({"pictures": []})
    orphan = rig.videos.add(
        status="ready", html_sha256=rig.page, manifest_id=mine.id, agent_session_id=None
    )
    with pytest.raises(VideoProjectError, match="assets are gone"):
        await rig.service.rerender(OWNER, str(orphan.id))


async def test_rerender_is_refused_while_the_same_copy_still_renders() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)])
    draft = rig.videos.add(status="ready", blob_sha256="b" * 64, html_sha256=rig.page)
    first = await rig.service.rerender(OWNER, str(draft.id))
    assert first is not None
    with pytest.raises(VideoBusyError, match="already rendering"):
        await rig.service.rerender(OWNER, str(draft.id))
    await rig.service.close()


async def test_a_sweep_status_hiccup_neither_fails_nor_drops_a_live_job() -> None:
    """One missed reply from a sidecar busy encoding must not turn a re-attachable render
    into a failed row and a deleted job."""
    rig = await _rig()
    rig.sidecar.jobs["j1"] = FakeJob(
        id="j1", script=[_running(1, 2), {"state": "done", "done": 2, "total": 2}]
    )
    rig.sidecar.busy = "j1"
    rig.sidecar.status_errors = [503]
    row = rig.videos.add(sidecar_job_id="j1", fps=2)
    counts = await rig.service.boot_sweep(OWNER)
    assert counts == {"reattached": 1, "failed": 0, "untracked": 0}
    await rig.service.wait(row.id, 5)
    assert row.status == "ready"


async def test_cancelling_a_queued_render_frees_its_slot_at_once() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)] * 30 + [{"state": "done", "total": 2}])
    first = await _start(rig)
    second = await _start(rig)
    await rig.service.cancel(second.id)
    assert rig.service.live(second.id) is None
    third = await _start(rig)  # the freed slot takes it: no QUEUE_FULL
    await rig.service.wait(first.id, 5)
    await rig.service.wait(third.id, 5)
    assert len(rig.sidecar.started) == 2  # the cancelled render never reached the sidecar


async def test_two_quick_full_quality_taps_render_once() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(1, 2)])
    draft = rig.videos.add(status="ready", blob_sha256="b" * 64, html_sha256=rig.page)
    results = await asyncio.gather(
        rig.service.rerender(OWNER, str(draft.id)),
        rig.service.rerender(OWNER, str(draft.id)),
        return_exceptions=True,
    )
    assert sum(isinstance(r, VideoBusyError) for r in results) == 1
    assert sum(isinstance(r, GeneratedVideo) for r in results) == 1
    await rig.service.close()


def _on_poster_put(rig: Rig, then: Any) -> None:
    """Run `then` once the poster is stored: the stream is in the BlobStore by then and the
    row does not name it yet, the window a racing delete could free it in."""
    put = rig.blobs.put

    async def _put(data: bytes) -> str:
        sha = await put(data)
        if data == JPEG:
            await then()
        return sha

    rig.blobs.put = _put  # type: ignore[method-assign]


async def _free(rig: Rig, *shas: str) -> list[str]:
    """The delete route's half of the race: `api/videos._free`."""
    async with render.scoped_session(object(), OWNER) as session:  # type: ignore[arg-type]
        return await blob_refs.free_unreferenced(session, rig.blobs, shas)


async def test_a_delete_that_frees_the_same_bytes_mid_fetch_is_fetched_again() -> None:
    """Another video with byte-identical output is deleted after this render stored its
    stream and before its row names it: the delete frees the file, and the render, checking
    under the lock, fetches it again instead of pointing a ready row at nothing."""
    rig = await _rig()
    mp4 = hashlib.sha256(MP4).hexdigest()
    other = rig.videos.add(status="ready", blob_sha256=mp4)

    async def _delete_other() -> None:
        del rig.videos.rows[other.id]
        assert await _free(rig, mp4) == [mp4]

    _on_poster_put(rig, _delete_other)
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert (row.status, row.blob_sha256) == ("ready", mp4)
    assert rig.blobs.data[mp4] == MP4


async def test_a_delete_that_races_the_rows_write_waits_and_keeps_the_bytes() -> None:
    """The other order: the delete asks while the render holds the blob's lock. It waits for
    the commit, then finds the ready row holding the bytes and leaves them."""
    rig = await _rig()
    mp4 = hashlib.sha256(MP4).hexdigest()
    other = rig.videos.add(status="ready", blob_sha256=mp4)
    racing: list[asyncio.Task[list[str]]] = []
    update = rig.videos.update_outcome

    async def _update(session: Any, video_id: Any, **values: Any) -> Any:
        if values.get("status") == "ready":
            del rig.videos.rows[other.id]
            racing.append(asyncio.create_task(_free(rig, mp4)))
            for _ in range(5):
                await asyncio.sleep(0)
            assert not racing[0].done()  # blocked on the lock this write holds
        return await update(session, video_id, **values)

    rig.videos.update_outcome = _update  # type: ignore[method-assign]
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert await racing[0] == []
    assert (row.status, row.blob_sha256) == ("ready", mp4)
    assert rig.blobs.data[mp4] == MP4


async def test_a_render_cancelled_mid_fetch_frees_what_it_stored() -> None:
    rig = await _rig()
    original = rig.sidecar.source = b"\x00\x00\x00\x18ftypmp42" + b"o" * 900
    kept = hashlib.sha256(original).hexdigest()
    rig.locks.held.add(kept)  # the same bytes are a chat attachment too
    row = await _start(rig)
    live = rig.service._live[row.id]

    async def _cancel() -> None:
        live.cancelled = True

    _on_poster_put(rig, _cancel)
    await rig.service.wait(row.id, 5)
    assert (row.status, row.blob_sha256) == ("rendering", None)
    assert set(rig.blobs.data) == {rig.page, kept}
    assert rig.sidecar.jobs[row.sidecar_job_id or ""].deleted


async def test_a_row_deleted_mid_fetch_frees_what_it_stored() -> None:
    rig = await _rig()
    row = await _start(rig)

    async def _delete() -> None:
        del rig.videos.rows[row.id]

    _on_poster_put(rig, _delete)
    await rig.service.wait(row.id, 5)
    assert set(rig.blobs.data) == {rig.page}


async def test_a_chat_scoped_render_frees_under_a_scope_that_sees_every_domain() -> None:
    """A render started from a health-only chat checks references owner-wide: its own scope
    would hide a health attachment holding the same bytes and report them free."""
    rig = await _rig()
    narrowed = replace(OWNER, domain_scopes=("health",), owner_scoped=True)
    row = await rig.service.start_render(
        narrowed, html=PAGE, width=1280, height=720, agent_session_id=CHAT, title="Beach day"
    )

    async def _delete() -> None:
        del rig.videos.rows[row.id]

    _on_poster_put(rig, _delete)
    await rig.service.wait(row.id, 5)
    assert rig.locks.narrowed and not any(rig.locks.narrowed)
    assert set(rig.blobs.data) == {rig.page}


async def test_a_refetch_that_fails_frees_what_the_render_stored() -> None:
    """The stream is freed under the fetch and cannot be fetched again: the render fails,
    and the poster it stored, which no row will name, goes with it."""
    rig = await _rig()
    mp4 = hashlib.sha256(MP4).hexdigest()
    other = rig.videos.add(status="ready", blob_sha256=mp4)

    async def _delete_other() -> None:
        del rig.videos.rows[other.id]
        await _free(rig, mp4)
        rig.sidecar.output_status = 500

    _on_poster_put(rig, _delete_other)
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert row.status == "failed"
    assert set(rig.blobs.data) == {rig.page}


async def test_an_original_that_cannot_be_fetched_still_makes_a_video() -> None:
    rig = await _rig()
    rig.sidecar.source = b"\x00\x00\x00\x18ftypmp42" + b"o" * 900
    rig.sidecar.source_status = 500
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert row.status == "ready" and row.blob_sha256 is not None
    assert (row.source_sha256, row.source_size_bytes) == (None, None)


def test_strip_times_take_the_middle_of_each_span() -> None:
    assert render.strip_times(8.0, 4) == [1.0, 3.0, 5.0, 7.0]
    assert len(render.strip_times(53.0)) == render.STRIP_STILLS
    assert render.strip_times(0.0) == []


def test_strip_thumb_is_a_small_jpeg_or_nothing() -> None:
    out = io.BytesIO()
    Image.new("RGB", (1920, 1080), (10, 200, 10)).save(out, format="PNG")
    uri = render.strip_thumb(out.getvalue())
    assert uri is not None and uri.startswith("data:image/jpeg;base64,")
    with Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))) as thumb:
        assert thumb.size == (render.STRIP_WIDTH, 216)
    assert render.strip_thumb(b"not a picture") is None


async def test_a_render_goes_on_without_a_strip_when_snapshots_fail() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    row = await _start(rig, fps=24)
    live = rig.service._live[row.id]
    for _ in range(200):
        if live.strip_task is not None and live.strip_task.done():
            break
        await asyncio.sleep(0.01)
    # The fake answers /snapshots 404: the card gets no pictures, the render runs on.
    assert live.strip_task is not None and live.strip_task.done()
    assert rig.service.strip(row.id) == render.RenderStrip(fps=24)
    assert row.status == "rendering"
    await rig.service.cancel(row.id)
    assert rig.service.strip(uuid.uuid4()) is None
    await rig.service.close()


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 36), (200, 10, 10)).save(out, format="PNG")
    return out.getvalue()


async def _strip_done(rig: Rig, video_id: uuid.UUID) -> asyncio.Task[None]:
    task = None
    for _ in range(500):
        task = rig.service._live[video_id].strip_task
        if task is not None and task.done():
            break
        await asyncio.sleep(0.01)
    assert task is not None and task.done()
    return task


async def test_a_strip_refused_for_a_busy_check_slot_is_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A check_video running as the render starts holds the slot the strip may not take: the
    # card used to stay "Pictures of the video are on their way" for the whole render.
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    asks: list[bool] = []

    async def busy_then_free(
        _project: bytes, at: list[float], *, spare: bool = False
    ) -> list[tuple[float, bytes]]:
        asks.append(spare)
        if len(asks) < 4:
            raise VideoRenderError("too many checks running", status=409)
        return [(t, _png()) for t in at]

    monkeypatch.setattr(rig.service._client, "snapshots", busy_then_free)
    row = await _start(rig)
    await _strip_done(rig, row.id)
    assert asks == [True] * 4
    strip = rig.service.strip(row.id)
    assert strip is not None and len(strip.stills) == render.STRIP_STILLS
    await rig.service.cancel(row.id)
    await rig.service.close()


@pytest.mark.parametrize(
    ("status", "tries"),
    [(500, render.STRIP_TRIES), (None, render.STRIP_TRIES), (504, 1), (422, 1)],
)
async def test_a_strip_that_keeps_failing_on_the_sidecar_gives_up(
    monkeypatch: pytest.MonkeyPatch, status: int | None, tries: int
) -> None:
    # A 5xx or an unreachable sidecar may pass next time; a timeout or a refusal will not.
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    asks = 0

    async def failing(*_a: Any, **_k: Any) -> list[tuple[float, bytes]]:
        nonlocal asks
        asks += 1
        raise VideoRenderError("no stills", status=status)

    monkeypatch.setattr(rig.service._client, "snapshots", failing)
    row = await _start(rig)
    await _strip_done(rig, row.id)
    assert asks == tries
    assert rig.service.strip(row.id) == render.RenderStrip(fps=30)
    assert row.status == "rendering"
    await rig.service.cancel(row.id)
    await rig.service.close()


async def test_a_strip_waiting_on_a_busy_slot_ends_with_the_render(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    asked = asyncio.Event()

    async def always_busy(*_a: Any, **_k: Any) -> list[tuple[float, bytes]]:
        asked.set()
        raise VideoRenderError("too many checks running", status=409)

    monkeypatch.setattr(rig.service._client, "snapshots", always_busy)
    row = await _start(rig)
    await asyncio.wait_for(asked.wait(), 5)
    task = rig.service._live[row.id].strip_task
    assert task is not None
    await rig.service.cancel(row.id)
    assert await rig.service.wait(row.id, 5) is True
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert task.cancelled()
    await rig.service.close()


async def test_a_project_past_the_strip_cap_asks_for_no_stills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    asks = 0

    async def stills(*_a: Any, **_k: Any) -> list[tuple[float, bytes]]:
        nonlocal asks
        asks += 1
        return []

    async def huge_pack(_live: Any) -> tuple[bytes, float, float]:
        return b"\0" * 1025, 60.0, 660.0

    monkeypatch.setattr(render, "STRIP_MAX_PROJECT_BYTES", 1024)
    monkeypatch.setattr(rig.service._client, "snapshots", stills)
    monkeypatch.setattr(rig.service, "_pack", huge_pack)
    row = await _start(rig)
    await _strip_done(rig, row.id)
    assert asks == 0
    assert rig.service.strip(row.id) == render.RenderStrip(fps=30)
    await rig.service.cancel(row.id)
    await rig.service.close()


async def test_a_long_videos_project_still_gets_its_strip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    sizes: list[int] = []

    async def stills(project: bytes, at: list[float], **_k: Any) -> list[tuple[float, bytes]]:
        sizes.append(len(project))
        return [(t, _png()) for t in at]

    async def big_pack(_live: Any) -> tuple[bytes, float, float]:
        # Eleven minutes of music, narration and pictures: well past the old 64 MB cap, scaled
        # down a million-fold with the cap so the test holds kilobytes, not 300 MB.
        return b"\0" * 300, 60.0, 660.0

    monkeypatch.setattr(render, "STRIP_MAX_PROJECT_BYTES", render.STRIP_MAX_PROJECT_BYTES >> 20)
    monkeypatch.setattr(rig.service._client, "snapshots", stills)
    monkeypatch.setattr(rig.service, "_pack", big_pack)
    row = await _start(rig)
    await _strip_done(rig, row.id)
    assert sizes == [300]
    strip = rig.service.strip(row.id)
    assert strip is not None and len(strip.stills) == render.STRIP_STILLS
    await rig.service.cancel(row.id)
    await rig.service.close()


async def test_a_strip_still_being_taken_is_cancelled_when_the_render_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    asked = asyncio.Event()

    async def slow(*_a: Any, **_k: Any) -> list[tuple[float, bytes]]:
        asked.set()
        await asyncio.sleep(60)
        return []

    monkeypatch.setattr(rig.service._client, "snapshots", slow)
    row = await _start(rig)
    await asyncio.wait_for(asked.wait(), 5)
    task = rig.service._live[row.id].strip_task
    assert task is not None
    await rig.service.cancel(row.id)
    assert await rig.service.wait(row.id, 5) is True
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert task.cancelled()
    await rig.service.close()


async def test_a_malformed_snapshot_answer_only_leaves_the_card_bare(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])

    async def broken(*_a: Any, **_k: Any) -> list[tuple[float, bytes]]:
        raise KeyError("png_base64")

    monkeypatch.setattr(rig.service._client, "snapshots", broken)
    row = await _start(rig)
    task = None
    for _ in range(200):
        task = rig.service._live[row.id].strip_task
        if task is not None and task.done():
            break
        await asyncio.sleep(0.01)
    assert task is not None and task.exception() is None
    assert rig.service.strip(row.id) == render.RenderStrip(fps=30)
    await rig.service.cancel(row.id)
    await rig.service.close()


async def test_shutdown_cancels_a_strip_still_being_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([_running(10, 900)])
    asked = asyncio.Event()

    async def slow(*_a: Any, **_k: Any) -> list[tuple[float, bytes]]:
        asked.set()
        await asyncio.sleep(60)
        return []

    monkeypatch.setattr(rig.service._client, "snapshots", slow)
    row = await _start(rig)
    await asyncio.wait_for(asked.wait(), 5)
    task = rig.service._live[row.id].strip_task
    assert task is not None
    await rig.service.close()
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert task.cancelled()


async def test_the_finished_videos_sound_is_measured_onto_the_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The card and video_status say how loud the render came out, read from the stored file."""
    read: list[Path] = []

    async def measure(path: Path) -> Loudness:
        read.append(path)
        return Loudness(integrated=-16.2, lra=4.0, true_peak=-1.3, short=np.full(30, -15.0))

    monkeypatch.setattr(render, "measure_file", measure)
    rig = await _rig()
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert row.status == "ready" and row.blob_sha256 is not None
    assert read == [rig.blobs.path_for(row.blob_sha256)]
    assert row.audio_check is not None
    assert (row.audio_check["lufs"], row.audio_check["ok"]) == (-16.2, True)


async def test_a_sound_reading_that_fails_still_delivers_the_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(_: Path) -> None:
        raise LoudnessError("ffmpeg could not read the audio")

    monkeypatch.setattr(render, "measure_file", broken)
    rig = await _rig()
    row = await _start(rig)
    assert await rig.service.wait(row.id, 5) is True
    assert row.status == "ready" and row.audio_check is None
