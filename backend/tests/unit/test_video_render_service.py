"""`VideoRenderService` against a faked sidecar (httpx MockTransport), an in-memory BlobStore
and in-memory repos: a render runs to `ready` with its outputs stored, a failure lands on the
row, renders run one at a time and a second is refused after its wait, a tool's wait that runs
out turns into a notification, and the boot sweep re-attaches or fails what a restart left."""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from jbrain.db.session import SessionContext
from jbrain.models.video import GeneratedVideo, VideoAssets
from jbrain.notify import NotifyBus
from jbrain.video import render
from jbrain.video.render import RESTARTED, VideoProjectError, VideoRenderService
from jbrain.videorender import VideoRenderClient
from tests.unit.test_video_project import PAGE, MemBlobs

OWNER = SessionContext(principal_id="owner-1", principal_kind="owner")
CHAT = uuid.UUID("11111111-1111-1111-1111-111111111111")
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"v" * 100
JPEG = b"\xff\xd8poster"


@dataclass
class FakeSession:
    ctx: SessionContext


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

    async def update_outcome(self, session: Any, video_id: Any, **values: Any) -> Any:
        row = await self.get(session, video_id)
        if row is not None:
            for name, value in values.items():
                setattr(row, name, value)
        return row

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

    def _out(self, job: FakeJob, step: dict[str, Any]) -> dict[str, Any]:
        base = {"id": job.id, "stage": "capture", "done": 0, "total": 0, "error": ""}
        return {**base, "elapsed_s": 1.0, "size_bytes": None, **step}

    def handler(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        if request.method == "POST" and parts == ["jobs"]:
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
            return httpx.Response(200, content=MP4)
        if len(parts) == 3 and parts[2] == "poster":
            if not self.poster:
                return httpx.Response(409, json={"detail": "job is done"})
            return httpx.Response(200, content=JPEG)
        step = job.script.pop(0) if len(job.script) > 1 else job.script[0]
        return httpx.Response(200, json=self._out(job, step))


@pytest.fixture(autouse=True)
def _scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def _s(_maker: object, ctx: SessionContext):
        yield FakeSession(ctx)

    monkeypatch.setattr(render, "scoped_session", _s)


@dataclass
class Rig:
    service: VideoRenderService
    sidecar: FakeSidecar
    videos: FakeVideos
    assets: FakeAssets
    blobs: MemBlobs
    bus: NotifyBus
    page: str


async def _rig(*, queue_wait_s: float = 5.0, url: str = "http://videorender") -> Rig:
    sidecar = FakeSidecar()
    blobs = MemBlobs()
    videos, assets, bus = FakeVideos(), FakeAssets(), NotifyBus()
    client = VideoRenderClient(url, transport=httpx.MockTransport(sidecar.handler))
    service = VideoRenderService(
        object(),  # type: ignore[arg-type]
        blobs,
        client,
        notify=bus,
        videos=videos,  # type: ignore[arg-type]
        assets=assets,  # type: ignore[arg-type]
        poll_s=0.01,
        queue_wait_s=queue_wait_s,
        jb_audio=b"// jb",
    )
    page = await blobs.put(PAGE.encode())
    return Rig(service, sidecar, videos, assets, blobs, bus, page)


def _running(done: int, total: int) -> dict[str, Any]:
    return {"state": "running", "done": done, "total": total}


async def _start(rig: Rig, **kw: Any) -> GeneratedVideo:
    args: dict[str, Any] = {
        "html_sha256": rig.page,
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
    assert (row.status, row.error) == ("failed", "frame 3 timed out")
    assert row.blob_sha256 is None


async def test_a_job_with_no_error_text_still_says_what_happened() -> None:
    rig = await _rig()
    rig.sidecar.scripts.append([{"state": "cancelled"}])
    row = await _start(rig)
    await rig.service.wait(row.id, 5)
    assert (row.status, row.error) == ("failed", "the render was cancelled")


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
    assert row.status == "failed" and "already running" in (row.error or "")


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
    rig = await _rig(queue_wait_s=0.1)
    rig.sidecar.scripts.append([_running(1, 2)])  # the first never finishes
    first = await _start(rig)
    second = await _start(rig)
    assert await rig.service.wait(second.id, 5) is True
    assert second.status == "failed"
    assert "another video held the renderer" in (second.error or "")
    assert first.status == "rendering"
    await rig.service.close()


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
    bad = await rig.blobs.put(b'<img src="https://example.com/x.png">')
    with pytest.raises(VideoProjectError, match="internet"):
        await _start(rig, html_sha256=bad)
    with pytest.raises(VideoProjectError, match="no longer stored"):
        await _start(rig, html_sha256="0" * 64)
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
    assert row.status == "failed"
    assert next(iter(rig.sidecar.jobs.values())).deleted
    await rig.service.cancel(uuid.uuid4())  # nothing to stop: a no-op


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
    assert counts == {"reattached": 1, "failed": 0}
    await rig.service.wait(row.id, 5)
    assert row.status == "ready" and row.duration_s == 1.0
    assert render_job.deleted
    # The tool that asked is long gone, so it says so on the owner's devices.
    assert (await asyncio.wait_for(inbox.get(), timeout=5)).kind == "video_ready"


async def test_the_boot_sweep_fails_what_the_sidecar_lost() -> None:
    rig = await _rig()
    inbox = rig.bus.subscribe()
    gone = rig.videos.add(sidecar_job_id="lost")
    never_started = rig.videos.add(sidecar_job_id=None)
    rig.sidecar.jobs["dead"] = FakeJob(id="dead", script=[{"state": "failed", "error": "x"}])
    dead = rig.videos.add(sidecar_job_id="dead")
    finished = rig.videos.add(status="ready", blob_sha256="b" * 64)
    counts = await rig.service.boot_sweep(OWNER)
    assert counts == {"reattached": 0, "failed": 3}
    for row in (gone, never_started):
        assert (row.status, row.error) == ("failed", RESTARTED)
    assert (dead.status, dead.error) == ("failed", "x")
    assert finished.status == "ready"
    assert inbox.empty()


async def test_the_boot_sweep_fails_everything_when_the_sidecar_is_unreachable() -> None:
    sidecar_down = httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ConnectError("x")))
    rig = await _rig()
    rig.service._client = VideoRenderClient("http://videorender", transport=sidecar_down)
    row = rig.videos.add(sidecar_job_id="anything")
    assert await rig.service.boot_sweep(OWNER) == {"reattached": 0, "failed": 1}
    assert row.error == RESTARTED


async def test_the_boot_sweep_sees_only_its_contexts_rows() -> None:
    rig = await _rig()
    theirs = rig.videos.add(principal="someone-else", sidecar_job_id="lost")
    assert await rig.service.boot_sweep(OWNER) == {"reattached": 0, "failed": 0}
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
    }
