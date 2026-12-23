"""`api/videos.py` and `GET /api/debug/video/renders` over HTTP: status, the MP4 with Range
(iOS seeks with it), the poster, delete, full quality and share, and another principal's id a
404. The repo enforces "RLS" by principal (tests/unit/test_video_render_service.FakeVideos);
the real policy is pinned in tests/integration/test_generated_videos_pg.py."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import debug_video, videos
from jbrain.api.deps import current_debug_principal, get_settings, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.jshare.store import ShareItem
from jbrain.models.video import GeneratedVideo
from jbrain.storage import FsBlobStore
from jbrain.video import render
from jbrain.video.render import VideoRenderService
from jbrain.video.view import video_view
from jbrain.videorender import VideoRenderClient
from tests.unit.test_video_project import PAGE
from tests.unit.test_video_render_service import (
    CHAT,
    BlobLocks,
    FakeAssets,
    FakeSidecar,
    FakeVideos,
    fake_scoped,
)

OWNER = PrincipalInfo(id="owner-1", kind="owner", label="owner")
MP4 = bytes(range(256)) * 40  # 10240 bytes


class _Share:
    def __init__(self) -> None:
        self.added: dict[str, Any] | None = None
        self.blobs: object = None
        self.unpublished: list[tuple[str, str]] = []

    async def find_or_add(
        self, maker: object, ctx: object, *, blobs: object = None, **kw: Any
    ) -> ShareItem:
        self.added = kw
        self.blobs = blobs
        fields = {"id": "item-1", "site_root": "", "last_viewed_at": None, "view_count": 0}
        return ShareItem(**fields, created_at=datetime(2026, 12, 15, tzinfo=UTC), **kw)

    async def delete_by_blob(self, maker: object, ctx: object, sha: str, kind: str) -> int:
        self.unpublished.append((sha, kind))
        return 1


class _OwnersAssets(FakeAssets):
    """Manifests by id, each readable only by the principal it was written under: the
    owner-only RLS on `app.video_assets` (pinned in test_video_pg)."""

    def __init__(self) -> None:
        super().__init__()
        self.owner: dict[uuid.UUID, str] = {}

    def add_for(self, manifest: dict[str, Any], principal: str = "owner-1") -> str:
        row = self.add(manifest)
        self.owner[row.id] = principal
        return str(row.id)

    async def get(self, session: Any, manifest_id: Any) -> Any:
        try:
            key = uuid.UUID(str(manifest_id))
        except ValueError:
            return None
        if self.owner.get(key) != session.ctx.principal_id:
            return None
        return self.rows.get(key)


@dataclass
class Rig:
    client: TestClient
    videos: FakeVideos
    blobs: FsBlobStore
    share: _Share
    service: VideoRenderService
    sidecar: FakeSidecar
    mp4: str
    poster: str
    assets: _OwnersAssets
    # Digests something other than a video still holds (an attachment, say): blob_referenced.
    held: set[str]


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Rig]:
    for module in (videos, debug_video, render):
        monkeypatch.setattr(module, "scoped_session", fake_scoped)
    share = _Share()
    monkeypatch.setattr(videos.jshare_store, "find_or_add", share.find_or_add)
    monkeypatch.setattr(videos.jshare_store, "delete_by_blob", share.delete_by_blob)

    async def _base(_request: object, _settings: object) -> str:
        return "https://box.example"

    monkeypatch.setattr(videos.jshare_api, "share_base", _base)

    blobs = FsBlobStore(tmp_path)
    repo = FakeVideos()
    held = BlobLocks(repo).install(monkeypatch).held
    sidecar = FakeSidecar()
    assets = _OwnersAssets()
    service = VideoRenderService(
        object(),  # type: ignore[arg-type]
        blobs,
        VideoRenderClient("http://videorender", transport=httpx.MockTransport(sidecar.handler)),
        videos=repo,  # type: ignore[arg-type]
        assets=FakeAssets(),  # type: ignore[arg-type]
        poll_s=0.01,
    )
    app = FastAPI()
    app.include_router(videos.router, prefix="/api")
    app.include_router(debug_video.router, prefix="/api")
    app.state.session_maker = object()
    app.state.blob_store = blobs
    app.state.generated_video_repo = repo
    app.state.video_render = service
    app.state.video_assets_repo = assets
    app.dependency_overrides[owner_only] = lambda: OWNER
    app.dependency_overrides[current_debug_principal] = lambda: OWNER
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace()

    async def _put() -> tuple[str, str]:
        return await blobs.put(MP4), await blobs.put(b"\xff\xd8jpeg")

    mp4, poster = asyncio.run(_put())
    with TestClient(app) as client:
        yield Rig(client, repo, blobs, share, service, sidecar, mp4, poster, assets, held)


def _ready(rig: Rig, **over: Any) -> GeneratedVideo:
    # The debug route's principal is the console's synthetic owner; route tests use owner-1.
    values: dict[str, Any] = {
        "status": "ready",
        "blob_sha256": rig.mp4,
        "poster_sha256": rig.poster,
        "duration_s": 3.0,
        "size_bytes": len(MP4),
        "progress": 1.0,
        "frames_done": 90,
        "frames_total": 90,
    }
    values.update(over)
    return rig.videos.add(**values)


def test_status_is_the_contract_dict(rig: Rig) -> None:
    row = _ready(rig, recipe="slideshow")
    body = rig.client.get(f"/api/videos/{row.id}").json()
    assert body == {
        "video_id": str(row.id),
        "title": "Beach day",
        "status": "ready",
        "progress": 1.0,
        "frames_done": 90,
        "frames_total": 90,
        "duration_s": 3.0,
        "width": 1280,
        "height": 720,
        "fps": 30,
        "size_bytes": len(MP4),
        "source_size_bytes": None,
        "quality": "draft",
        "recipe": "slideshow",
        "error": None,
        "audio": None,
    }
    view = video_view(row)
    assert (view.view, view.surface, view.data) == ("generated_video", "inline", body)
    assert not any("http" in str(v) or "/api/" in str(v) for v in body.values())


def test_another_principals_video_is_a_404_on_every_route(rig: Rig) -> None:
    theirs = _ready(rig, principal="someone-else")
    for method, path in (
        ("GET", ""),
        ("GET", "/video"),
        ("GET", "/download"),
        ("GET", "/poster"),
        ("GET", "/strip"),
        ("DELETE", ""),
        ("POST", "/full-quality"),
        ("POST", "/share"),
    ):
        resp = rig.client.request(method, f"/api/videos/{theirs.id}{path}")
        assert resp.status_code == 404, (method, path)
    assert theirs.id in rig.videos.rows
    assert rig.client.get("/api/videos/not-a-uuid").status_code == 404


def test_the_strip_is_empty_once_no_render_is_followed(rig: Rig) -> None:
    row = _ready(rig)
    assert rig.client.get(f"/api/videos/{row.id}/strip").json() == {"fps": row.fps, "stills": []}


def test_the_strip_carries_a_live_render_s_stills(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = rig.videos.add(status="rendering")
    still = (1.5, "data:image/jpeg;base64,AA==")

    def strip(video_id: uuid.UUID) -> render.RenderStrip | None:
        return render.RenderStrip(fps=24, stills=(still,)) if video_id == row.id else None

    monkeypatch.setattr(rig.service, "strip", strip)
    body = rig.client.get(f"/api/videos/{row.id}/strip").json()
    assert body == {"fps": 24, "stills": [{"t": 1.5, "src": still[1]}]}


def test_the_video_is_served_whole_and_by_range(rig: Rig) -> None:
    row = _ready(rig)
    whole = rig.client.get(f"/api/videos/{row.id}/video")
    assert whole.status_code == 200 and whole.content == MP4
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["accept-ranges"] == "bytes"
    assert whole.headers["x-content-type-options"] == "nosniff"
    # A re-encode can swap the stream under the same id: kept, but asked about each open.
    assert whole.headers["cache-control"] == "private, no-cache"
    same = rig.client.get(
        f"/api/videos/{row.id}/video", headers={"If-None-Match": whole.headers["etag"]}
    )
    assert same.status_code == 304 and same.content == b""

    part = rig.client.get(f"/api/videos/{row.id}/video", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.content == MP4[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(MP4)}"
    # iOS's opening probe.
    probe = rig.client.get(f"/api/videos/{row.id}/video", headers={"Range": "bytes=0-1"})
    assert probe.status_code == 206 and probe.content == MP4[:2]


def test_a_video_still_rendering_has_no_file_yet(rig: Rig) -> None:
    row = rig.videos.add()
    assert rig.client.get(f"/api/videos/{row.id}/video").status_code == 404
    assert rig.client.get(f"/api/videos/{row.id}/poster").status_code == 404


def test_the_poster_is_a_jpeg(rig: Rig) -> None:
    row = _ready(rig)
    resp = rig.client.get(f"/api/videos/{row.id}/poster")
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/jpeg"


def _with_original(rig: Rig) -> tuple[GeneratedVideo, bytes]:
    original = bytes(reversed(MP4)) * 3
    sha = asyncio.run(rig.blobs.put(original))
    return _ready(rig, source_sha256=sha, source_size_bytes=len(original)), original


def test_the_download_is_the_full_quality_original_as_an_attachment(rig: Rig) -> None:
    row, original = _with_original(rig)
    row.title = "Kaleidoscope, à la plage"
    resp = rig.client.get(f"/api/videos/{row.id}/download")
    assert resp.status_code == 200 and resp.content == original
    assert resp.headers["content-type"] == "video/mp4"
    assert resp.headers["x-content-type-options"] == "nosniff"
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert "kaleidoscope-%C3%A0-la-plage.mp4" in disposition
    # The stream stays the lighter delivery file.
    assert rig.client.get(f"/api/videos/{row.id}/video").content == MP4
    assert rig.client.get(f"/api/videos/{row.id}").json()["source_size_bytes"] == len(original)


def test_without_an_original_the_download_is_the_stream(rig: Rig) -> None:
    row = _ready(rig)
    resp = rig.client.get(f"/api/videos/{row.id}/download")
    assert resp.status_code == 200 and resp.content == MP4
    assert resp.headers["content-disposition"] == 'attachment; filename="beach-day.mp4"'


def test_an_original_gone_from_the_store_falls_back_to_the_stream(rig: Rig) -> None:
    row = _ready(rig, source_sha256="e" * 64, source_size_bytes=5)
    resp = rig.client.get(f"/api/videos/{row.id}/download")
    assert resp.status_code == 200 and resp.content == MP4


def test_a_video_still_rendering_has_no_download(rig: Rig) -> None:
    row = rig.videos.add()
    assert rig.client.get(f"/api/videos/{row.id}/download").status_code == 404


def test_delete_removes_the_row_its_share_and_its_files(rig: Rig) -> None:
    row, _ = _with_original(rig)
    source = row.source_sha256
    assert source is not None
    assert rig.client.delete(f"/api/videos/{row.id}").status_code == 204
    assert row.id not in rig.videos.rows
    assert rig.share.unpublished == [(rig.mp4, "video")]
    for sha in (rig.mp4, source, rig.poster):
        assert not rig.blobs.path_for(sha).exists()


def test_delete_keeps_bytes_something_else_still_holds(rig: Rig) -> None:
    row, _ = _with_original(rig)
    source = row.source_sha256
    assert source is not None
    _ready(rig)  # another video plays the same stream and shows the same poster
    rig.held.add(source)  # the original was attached to a chat
    assert rig.client.delete(f"/api/videos/{row.id}").status_code == 204
    assert rig.share.unpublished == []
    for sha in (rig.mp4, source, rig.poster):
        assert rig.blobs.path_for(sha).is_file()


def test_delete_of_a_running_render_stops_it(rig: Rig) -> None:
    row = rig.videos.add()
    stopped: list[uuid.UUID] = []

    async def _cancel(video_id: uuid.UUID) -> None:
        stopped.append(video_id)

    rig.service.cancel = _cancel  # type: ignore[method-assign]
    assert rig.client.delete(f"/api/videos/{row.id}").status_code == 204
    assert stopped == [row.id]


def test_full_quality_renders_a_draft_again_as_a_new_video(rig: Rig) -> None:
    async def _page() -> str:
        return await rig.blobs.put(PAGE.encode())

    page = asyncio.run(_page())
    draft = _ready(rig, html_sha256=page)
    resp = rig.client.post(f"/api/videos/{draft.id}/full-quality")
    assert resp.status_code == 200
    body = resp.json()
    assert body["video_id"] != str(draft.id)
    assert (body["quality"], body["status"], body["title"]) == (
        "standard",
        "rendering",
        "Beach day",
    )
    standard = _ready(rig, quality="standard")
    assert rig.client.post(f"/api/videos/{standard.id}/full-quality").status_code == 409


def test_full_quality_of_a_page_that_is_gone_is_a_409(rig: Rig) -> None:
    draft = _ready(rig, html_sha256="0" * 64)
    resp = rig.client.post(f"/api/videos/{draft.id}/full-quality")
    assert resp.status_code == 409 and "no longer stored" in resp.json()["detail"]


def test_full_quality_needs_the_renderer(rig: Rig) -> None:
    draft = _ready(rig)
    rig.client.app.state.video_render = None  # type: ignore[attr-defined]
    assert rig.client.post(f"/api/videos/{draft.id}/full-quality").status_code == 409


def test_share_publishes_the_videos_own_bytes(rig: Rig) -> None:
    row = _ready(rig, title="Beach Day / 2026!")
    resp = rig.client.post(f"/api/videos/{row.id}/share")
    assert resp.status_code == 200
    assert rig.share.added is not None
    assert rig.share.added["kind"] == "video" and rig.share.added["media_type"] == "video/mp4"
    assert rig.share.added["blob_sha256"] == rig.mp4
    assert rig.share.added["filename"] == "beach-day-2026.mp4"
    assert rig.share.added["size_bytes"] == len(MP4)
    # Under the blob's lock, so a delete freeing the bytes cannot leave a dead link.
    assert rig.share.blobs is rig.blobs


def test_a_video_freed_as_it_is_shared_is_a_409(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    row = _ready(rig)

    async def _gone(*_a: object, **_kw: object) -> ShareItem:
        raise videos.jshare_store.BlobGoneError(rig.mp4)

    monkeypatch.setattr(videos.jshare_store, "find_or_add", _gone)
    assert rig.client.post(f"/api/videos/{row.id}/share").status_code == 409


def test_a_video_not_ready_cannot_be_shared(rig: Rig) -> None:
    row = rig.videos.add()
    assert rig.client.post(f"/api/videos/{row.id}/share").status_code == 409


def test_the_debug_route_lists_renders_with_their_sidecar_state(rig: Rig) -> None:
    rig.videos.add(principal="debug-console", sidecar_job_id="lost")
    _ready(rig, principal="debug-console")
    _ready(rig)  # not the console's context: RLS-like, hidden
    body = rig.client.get("/api/debug/video/renders").json()
    renders = body["renders"]
    assert len(renders) == 2
    rendering = next(r for r in renders if r["status"] == "rendering")
    assert rendering["sidecar_state"] == "gone"
    assert rendering["sidecar_job_id"] == "lost"
    assert rendering["agent_session_id"] == str(CHAT)
    ready = next(r for r in renders if r["status"] == "ready")
    assert ready["sidecar_state"] is None and ready["in_process"] is None


def test_full_quality_is_refused_while_the_same_copy_still_renders(rig: Rig) -> None:
    async def _page() -> str:
        return await rig.blobs.put(PAGE.encode())

    page = asyncio.run(_page())
    draft = _ready(rig, html_sha256=page)
    rig.videos.add(html_sha256=page, quality="standard")  # the first press, still rendering
    resp = rig.client.post(f"/api/videos/{draft.id}/full-quality")
    assert resp.status_code == 409 and resp.json()["detail"] == render.ALREADY


def test_full_quality_is_refused_when_the_queue_is_full(rig: Rig) -> None:
    async def _page() -> str:
        return await rig.blobs.put(PAGE.encode())

    draft = _ready(rig, html_sha256=asyncio.run(_page()))
    for _ in range(render.MAX_LIVE):
        rig.service._live[uuid.uuid4()] = object()  # type: ignore[assignment]
    resp = rig.client.post(f"/api/videos/{draft.id}/full-quality")
    assert resp.status_code == 409 and resp.json()["detail"] == render.QUEUE_FULL
    rig.service._live.clear()


# ---- narration lines -------------------------------------------------------------------------


def _narrated(rig: Rig, principal: str = "owner-1") -> tuple[str, bytes]:
    wav = b"RIFF\x00\x00\x00\x00WAVEline"
    sha = asyncio.run(rig.blobs.put(wav))
    line = {"name": "n1.wav", "sha256": sha, "text": "Hi.", "duration_s": 0.5}
    return rig.assets.add_for({"narration": [line]}, principal), wav


def test_a_narration_line_plays_by_manifest_and_name(rig: Rig) -> None:
    manifest_id, wav = _narrated(rig)
    resp = rig.client.get(f"/api/videos/assets/{manifest_id}/narration/n1.wav")
    assert resp.status_code == 200
    assert resp.content == wav
    assert resp.headers["content-type"] == "audio/wav"
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_a_narration_line_another_principal_or_name_cannot_reach_is_a_404(rig: Rig) -> None:
    theirs, _ = _narrated(rig, principal="someone-else")
    mine, _ = _narrated(rig)
    no_lines = rig.assets.add_for({"pictures": []})
    for path in (
        f"{theirs}/narration/n1.wav",
        f"{mine}/narration/n2.wav",
        f"{no_lines}/narration/n1.wav",
        f"{uuid.uuid4()}/narration/n1.wav",
        "not-a-uuid/narration/n1.wav",
    ):
        assert rig.client.get(f"/api/videos/assets/{path}").status_code == 404, path


def test_a_narration_line_whose_blob_is_gone_is_a_404(rig: Rig) -> None:
    line = {"name": "n1.wav", "sha256": "0" * 64, "text": "Hi.", "duration_s": 0.5}
    manifest_id = rig.assets.add_for({"narration": [line]})
    resp = rig.client.get(f"/api/videos/assets/{manifest_id}/narration/n1.wav")
    assert resp.status_code == 404
