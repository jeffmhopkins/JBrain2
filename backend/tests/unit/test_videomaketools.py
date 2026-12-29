"""jerv's `make_video`, `check_video` and `read_video` (jbrain.agent.videomaketools).

The real `VideoRenderService` runs against the faked sidecar and in-memory repos of
test_video_render_service.py, so a make_video call goes all the way to a stored MP4. The
recipe builder is replaced where a test needs to know the page it made: these tests pin the
tools' contract (a recipe or a chat's draft in, a card out, the bounded check loop, the page
never handed back), not T2's recipes.
"""

from __future__ import annotations

import asyncio
import io
import re
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from jbrain.agent import videomaketools
from jbrain.agent.crew import HelperCrew
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.narrationjobs import NarrationJob, NarrationJobs
from jbrain.agent.padtools import with_pad_refs
from jbrain.agent.videomaketools import _NO_DRAFT as NO_DRAFT
from jbrain.agent.videomaketools import (
    apply_edits,
    build_video_make_handlers,
    crossfade_gap_hint,
    declared_duration,
    gl_cut_hint,
    jbfx_hint,
    page_source,
    snapshot_times,
    video_watch,
    without_placeholder_draft,
)
from jbrain.db.session import SessionContext
from jbrain.models.video import VideoAssets, VideoDraft
from jbrain.video import puppets, render
from jbrain.video.audio_data import jb_fx_reference
from jbrain.video.puppet_store import StoredPuppet
from jbrain.video.recipes import RecipeError, RecipePage
from jbrain.video.render import VideoBusyError, VideoRenderService
from jbrain.videorender import VideoRenderClient
from tests.unit.pad_fakes import FakePad
from tests.unit.test_video_project import MemBlobs
from tests.unit.test_video_render_service import (
    CHAT,
    OWNER,
    BlobLocks,
    FakeAssets,
    FakeDrafts,
    FakeSidecar,
    FakeVideos,
    fake_scoped,
)

OTHER_CHAT = uuid.UUID("22222222-2222-2222-2222-222222222222")
SECRET = "the-secret-body-text-of-the-page"
PAGE = (
    '<!doctype html><html><head><script src="vendor/gsap.min.js"></script></head><body>'
    '<div id="root" data-composition-id="main" data-start="0" data-duration="12"'
    ' data-width="1920" data-height="1080">'
    f'<div class="clip" data-start="0" data-duration="6">{SECRET}</div>'
    '<div class="clip" data-start="6" data-duration="6">two</div>'
    "</div></body></html>"
)


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (32, 18), (200, 40, 40)).save(out, format="PNG")
    return out.getvalue()


def row_id(rig: Any) -> uuid.UUID:
    (row,) = rig.videos.rows.values()
    return row.id


class Assets(FakeAssets):
    async def save(self, session: Any, chat: uuid.UUID, manifest: dict[str, Any]) -> VideoAssets:
        return self.add(manifest, chat=chat)

    async def latest(self, session: Any, agent_session_id: uuid.UUID) -> VideoAssets | None:
        rows = [r for r in self.rows.values() if r.agent_session_id == agent_session_id]
        return rows[-1] if rows else None


class Drafts(FakeDrafts):
    async def create(
        self,
        session: Any,
        *,
        agent_session_id: uuid.UUID,
        html_sha256: str,
        manifest_id: uuid.UUID | None = None,
        origin: str = "check",
    ) -> VideoDraft:
        return self.add(html_sha256, chat=agent_session_id, manifest_id=manifest_id, origin=origin)

    async def revise(
        self,
        session: Any,
        draft_id: Any,
        *,
        agent_session_id: uuid.UUID,
        html_sha256: str,
        manifest_id: uuid.UUID | None = None,
    ) -> VideoDraft | None:
        row = await self.get(session, draft_id, agent_session_id=agent_session_id)
        if row is None:
            return None
        row.html_sha256, row.rounds = html_sha256, row.rounds + 1
        if manifest_id is not None:
            row.manifest_id = manifest_id
        return row

    async def in_chat(
        self, session: Any, agent_session_id: uuid.UUID, *, limit: int
    ) -> list[VideoDraft]:
        rows = [r for r in self.rows.values() if r.agent_session_id == agent_session_id]
        return rows[::-1][:limit]


@dataclass
class Sidecar(FakeSidecar):
    """The render API plus /lint and /snapshots, scripted."""

    findings: list[dict[str, Any]] = field(default_factory=list)
    jbfx_issues: list[str] = field(default_factory=list)
    lint_status: int = 200
    snapshot_calls: list[str] = field(default_factory=list)
    snapshot_spare: list[str | None] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/lint":
            if self.lint_status != 200:
                return httpx.Response(self.lint_status, json={"detail": "lint broke"})
            report = {"ok": True, "findings": self.findings, "jbfx_issues": self.jbfx_issues}
            return httpx.Response(200, json=report)
        if request.url.path == "/snapshots":
            at = request.url.params["at"]
            self.snapshot_calls.append(at)
            self.snapshot_spare.append(request.url.params.get("spare"))
            stills = [{"t": float(t), "png_base64": _b64(_png())} for t in at.split(",")]
            return httpx.Response(200, json={"stills": stills})
        return super().handler(request)


def _b64(data: bytes) -> str:
    import base64

    return base64.b64encode(data).decode()


@pytest.fixture(autouse=True)
def _scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "scoped_session", fake_scoped)
    monkeypatch.setattr(videomaketools, "scoped_session", fake_scoped)
    BlobLocks().install(monkeypatch)


@dataclass
class Rig:
    tools: dict[str, Any]
    service: VideoRenderService
    sidecar: Sidecar
    videos: FakeVideos
    assets: Assets
    drafts: Drafts
    blobs: MemBlobs
    pad: FakePad
    progress: list[tuple[int, int, str | None]] = field(default_factory=list)

    def ctx(
        self, *, chat: uuid.UUID | None = CHAT, see: bool = True, crew: HelperCrew | None = None
    ) -> ToolContext:
        return ToolContext(
            session=OWNER,
            scopes=(),
            crew=crew,
            agent_session_id=str(chat) if chat else None,
            can_see_images=see,
            agent_tools=frozenset({"pad_read"}),
            emit_progress=lambda d, t, _p, label: self.progress.append((d, t, label)),
        )

    async def call(self, name: str, args: dict[str, Any], **ctx: Any) -> str:
        return await self.tools[name](args, self.ctx(**ctx))

    async def render(self, args: dict[str, Any]) -> tuple[ToolOutput, ToolOutput]:
        """make_video's answer as it starts, then video_status's once the render is over."""
        started = await self.call("make_video", args)
        assert isinstance(started, ToolOutput), started
        video_id = list(self.videos.rows)[-1]
        assert await self.service.wait(video_id, 5.0)
        status = await self.call("video_status", {"video_id": str(video_id)})
        assert isinstance(status, ToolOutput), status
        return started, status


class FakePuppets:
    """The owner's saved puppets, by id, as `PuppetRepo.get` hands them back."""

    def __init__(self) -> None:
        self.rows: dict[str, StoredPuppet] = {}
        self.asked: list[str] = []

    def add(self, name: str = "Captain Kelp") -> str:
        key = str(uuid.uuid4())
        tom = puppets.builtins()["tom"]
        self.rows[key] = StoredPuppet(
            puppet=replace(tom, key=key, name=name, locked=False),
            prompt="a seaweed captain",
            kept=False,
            created_at=datetime.now(UTC),
        )
        return key

    async def get(self, ctx: object, puppet_id: str) -> StoredPuppet | None:
        self.asked.append(puppet_id)
        return self.rows.get(puppet_id)


def _rig(
    *,
    url: str = "http://videorender",
    narrations: NarrationJobs | None = None,
    saved: FakePuppets | None = None,
) -> Rig:
    sidecar = Sidecar()
    blobs = MemBlobs()
    videos, assets, drafts, pad = FakeVideos(), Assets(), Drafts(), FakePad()
    client = VideoRenderClient(url, transport=httpx.MockTransport(sidecar.handler))
    service = VideoRenderService(
        object(),  # type: ignore[arg-type]
        blobs,
        client,
        videos=videos,  # type: ignore[arg-type]
        assets=assets,  # type: ignore[arg-type]
        drafts=drafts,  # type: ignore[arg-type]
        poll_s=0.01,
        jb_audio=b"// jb",
    )
    tools = build_video_make_handlers(
        service=service,
        client=client,
        blobs=blobs,
        maker=object(),  # type: ignore[arg-type]
        assets=assets,  # type: ignore[arg-type]
        drafts=drafts,  # type: ignore[arg-type]
        videos=videos,  # type: ignore[arg-type]
        pad=pad,  # type: ignore[arg-type]
        narrations=narrations,
        puppet_repo=saved or FakePuppets(),  # type: ignore[arg-type]
    )
    return Rig(tools, service, sidecar, videos, assets, drafts, blobs, pad)


@pytest.fixture
def recipe_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(
        recipe: str,
        params: dict,
        manifest: dict | None,
        *,
        width: int,
        height: int,
        cast: dict | None = None,
    ):
        calls.append(
            {
                "recipe": recipe,
                "params": params,
                "manifest": manifest,
                "size": (width, height),
            }
            # Only a call that named a saved puppet carries one, so the rest compare as before.
            | ({"cast": cast} if cast else {})
        )
        if params.get("bad"):
            raise RecipeError("bad is not a slideshow option; use order or title.")
        return RecipePage(PAGE, 12.0, [])

    monkeypatch.setattr(videomaketools, "build_recipe", fake)
    return calls


def _done(frames: int = 90) -> list[dict[str, Any]]:
    return [
        {"state": "running", "done": frames // 2, "total": frames},
        {"state": "done", "done": frames, "total": frames},
    ]


# ---- make_video -------------------------------------------------------------------------------


async def test_a_recipe_renders_with_the_chats_current_assets(recipe_calls: list) -> None:
    rig = _rig()
    rig.assets.add({"pictures": []}, chat=OTHER_CHAT)
    rig.assets.add({"pictures": [{"name": "old.jpg"}]})
    current = rig.assets.add({"pictures": []})
    rig.sidecar.scripts.append(_done())
    started, out = await rig.render({"recipe": "slideshow", "params": {"title": "Beach Day"}})

    assert out.startswith("Video made and shown")
    assert recipe_calls == [
        {
            "recipe": "slideshow",
            "params": {"title": "Beach Day"},
            "manifest": {"pictures": []},
            "size": (1920, 1080),
        }
    ]
    (row,) = rig.videos.rows.values()
    assert row.status == "ready" and row.recipe == "slideshow" and row.title == "Beach Day"
    assert row.manifest_id == current.id and row.agent_session_id == CHAT
    assert rig.blobs.data[row.html_sha256].decode() == PAGE
    assert rig.sidecar.started == [{"fps": "30", "quality": "standard"}]
    # The card comes with make_video's answer; a status check shows no second one.
    assert started.view is not None and started.view.view == "generated_video"
    assert started.view.data["video_id"] == str(row.id)
    assert out.view is None and out.result_brief == "0:03 · 1920x1080"


async def test_params_may_arrive_as_json_text_and_a_draft_quality_page_is_full_size(
    recipe_calls: list,
) -> None:
    rig = _rig()
    rig.sidecar.scripts.append(_done())
    _, out = await rig.render(
        {
            "recipe": "Slideshow",
            "params": '{"cut_on": "beat"}',
            "aspect": "9:16",
            "quality": "draft",
        },
    )
    assert "Render full quality" in out
    assert "a 360x640 draft of the 1080x1920 page" in out
    # The page is full size whatever the quality, so the card's "Render full quality" of the
    # same page is full size too: the sidecar shrinks a draft as it renders it.
    assert recipe_calls[0]["size"] == (1080, 1920)
    assert recipe_calls[0]["params"] == {"cut_on": "beat"}
    (row,) = rig.videos.rows.values()
    assert (row.width, row.height, row.quality, row.title) == (1080, 1920, "draft", "Video")
    assert rig.sidecar.started == [{"fps": "30", "quality": "draft"}]


async def test_a_draft_renders_at_the_size_its_page_declares() -> None:
    rig = _rig()
    tall = PAGE.replace(
        'data-width="1920" data-height="1080"', 'data-width="1080" data-height="1920"'
    )
    draft = rig.drafts.add(await rig.blobs.put(tall.encode()))
    rig.sidecar.scripts.append(_done())
    _, out = await rig.render(
        {"draft_id": str(draft.id), "aspect": "landscape", "quality": "draft"}
    )
    assert out.startswith("Video made and shown")
    (row,) = rig.videos.rows.values()
    assert (row.width, row.height, row.quality) == (1080, 1920, "draft")
    sizeless = rig.drafts.add(await rig.blobs.put(PAGE.replace(' data-width="1920"', "").encode()))
    refused = await rig.call("make_video", {"draft_id": str(sizeless.id)})
    assert refused.startswith("The draft's page declares no size")
    assert len(rig.videos.rows) == 1


async def _strip(rig: Rig, video_id: uuid.UUID) -> tuple[tuple[float, str], ...]:
    for _ in range(200):
        strip = rig.service.strip(video_id)
        if strip is not None and strip.stills:
            return strip.stills
        await asyncio.sleep(0.01)
    return ()


async def test_a_render_takes_a_filmstrip_for_its_card(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()

    stills = await _strip(rig, row.id)
    assert len(stills) == render.STRIP_STILLS
    assert all(src.startswith("data:image/jpeg;base64,") for _, src in stills)
    assert [t for t, _ in stills] == sorted(t for t, _ in stills)
    # The strip takes only a spare check slot, so check_video's own stills never wait on it.
    assert rig.sidecar.snapshot_spare == ["1"]
    await rig.service.close()


async def test_a_big_project_renders_without_a_filmstrip(
    recipe_calls: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(render, "STRIP_MAX_PROJECT_BYTES", 1)
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    await asyncio.sleep(0.2)
    assert rig.sidecar.snapshot_calls == []
    strip = rig.service.strip(row.id)
    assert strip is not None and strip.stills == ()
    await rig.service.close()


async def test_a_draft_renders_by_its_id_only_in_its_own_chat() -> None:
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    mine = rig.drafts.add(sha)
    theirs = rig.drafts.add(sha, chat=OTHER_CHAT)
    rig.sidecar.scripts.append(_done())

    _, out = await rig.render({"draft_id": str(mine.id), "title": "Mine"})
    assert out.startswith("Video made and shown")
    (row,) = rig.videos.rows.values()
    assert row.recipe is None and row.title == "Mine" and row.html_sha256 == sha

    refused = await rig.call("make_video", {"draft_id": str(theirs.id)})
    assert refused == NO_DRAFT
    assert len(rig.videos.rows) == 1


async def test_a_draft_is_found_by_a_unique_prefix_and_an_ambiguous_one_is_refused() -> None:
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    one = rig.drafts.add(sha)
    rig.sidecar.scripts.append(_done())
    _, out = await rig.render({"draft_id": str(one.id)[:8]})
    assert out.startswith("Video made and shown")
    edited = await rig.call(
        "check_video", {"draft_id": str(one.id)[:10], "edits": [{"find": "two", "replace": "2"}]}
    )
    assert edited.startswith(f"Draft {one.id} stored.") and one.rounds == 1
    twin = rig.drafts.add(sha)
    rig.drafts.rows.pop(twin.id)
    twin.id = uuid.UUID(str(one.id)[:8] + str(twin.id)[8:])
    rig.drafts.rows[twin.id] = twin
    ambiguous = await rig.call("make_video", {"draft_id": str(one.id)[:8]})
    assert ambiguous == f"2 drafts in this chat start {str(one.id)[:8]}; give more of the id."


async def test_what_next_after_a_render_fits_how_it_was_made(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append(_done())
    _, recipe = await rig.render({"recipe": "slideshow"})
    assert "make_video recipe=slideshow again with other params" in recipe
    sha = await rig.blobs.put(PAGE.encode())
    rig.sidecar.scripts.append(_done())
    _, page = await rig.render({"draft_id": str(rig.drafts.add(sha).id)})
    assert "read_video gives a draft to edit." in page and "other params" not in page


async def test_a_failed_page_names_its_draft_to_check() -> None:
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    draft = rig.drafts.add(sha)
    rig.sidecar.scripts.append([{"state": "failed", "error": "chrome died"}])
    _, out = await rig.render({"draft_id": str(draft.id)})
    assert f"Its page is draft_id {draft.id}: check_video it" in out
    assert "use a recipe" not in out


@pytest.mark.parametrize(("quality", "says"), [("standard", "1.3 s"), ("draft", "0.45 s")])
async def test_the_render_time_estimate_follows_the_quality(
    recipe_calls: list, quality: str, says: str
) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 1, "total": 900}])
    out = await rig.call("make_video", {"recipe": "slideshow", "quality": quality})
    assert f"about {says} for every second of video at {quality} quality" in out
    assert "2-3 seconds" not in out
    await rig.service.close()


async def test_make_video_returns_as_soon_as_the_render_starts(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    out = await rig.call("make_video", {"recipe": "slideshow"})
    assert isinstance(out, ToolOutput) and out.result_brief == "rendering"
    assert "is rendering" in out and "notified" in out
    # The turn is told it is free, and how to check or wait on the render itself.
    assert "carry on" in out and "video_status" in out and "wait" in out
    assert out.view is not None and out.view.data["status"] == "rendering"
    assert rig.progress == []
    (row,) = rig.videos.rows.values()
    live = rig.service.live(row.id)
    assert live is not None and live["notify"] is True
    await rig.service.close()


async def test_make_video_waits_for_a_narration_still_being_spoken(recipe_calls: list) -> None:
    jobs = NarrationJobs()
    rig = _rig(narrations=jobs)
    go = asyncio.Event()

    async def speak(_job: NarrationJob) -> ToolOutput:
        await go.wait()
        return ToolOutput("saved")

    job = jobs.start(CHAT, speak, lines=40, predicted_s=780)
    out = await rig.call("make_video", {"recipe": "slideshow"})
    assert out.startswith("Nothing was started: The narration of 40 lines is still being spoken")
    assert rig.videos.rows == {}
    go.set()
    await asyncio.wait_for(job.ended.wait(), timeout=5)
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    assert isinstance(await rig.call("make_video", {"recipe": "slideshow"}), ToolOutput)
    await rig.service.close()


async def test_video_status_says_where_a_render_stands(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    for _ in range(200):
        if (rig.videos.rows[row.id].frames_done or 0) > 0:
            break
        await asyncio.sleep(0.01)
    out = await rig.call("video_status", {"video_id": str(row.id)[:8]})
    assert isinstance(out, ToolOutput) and out.view is None
    assert "is rendering (30 of 900 frames)" in out
    await rig.service.close()


async def test_a_made_video_is_watched_before_it_is_reported_with_its_flags_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    from jbrain.video import qc

    rig = _rig()
    page_sha = await rig.blobs.put(PAGE.encode())  # declares 12 s
    blob = await rig.blobs.put(b"mp4")
    loud = {
        "lufs": -15.8,
        "true_peak_dbtp": 0.4,
        "target_lufs": -16.0,
        "ok": False,
        "notes": ["peaks at 0.4 dBTP, over -1"],
    }
    row = rig.videos.add(
        html_sha256=page_sha,
        blob_sha256=blob,
        status="ready",
        duration_s=8.0,
        audio_check=loud,
    )

    async def black(sha: str, path: Any, duration: float) -> tuple[float, float]:
        assert sha == blob and duration == 8.0
        return (1.5, 0.0)

    monkeypatch.setattr(qc, "black_ends", black)
    watching = replace(rig.ctx(), agent_tools=frozenset({"pad_read", "watch_video"}))
    out = await rig.tools["video_status"]({"video_id": str(row.id)}, watching)
    assert "Before you say it is done, watch it with watch_video at its defaults" in out
    assert "only when the owner asked not to wait" in out
    assert "Sound: -15.8 LUFS (aiming for -16), peaks 0.4 dBTP." in out
    assert (
        "The automatic checks found: peaks at 0.4 dBTP, over -1; it runs 8 s, but its page"
        " declares 12 s; the first 1.5 s are black. Fix or flag each one." in out
    )
    # A clean one says the checks passed; a model that cannot watch is not told to.
    rig.videos.rows[row.id].audio_check = {**loud, "true_peak_dbtp": -1.5, "ok": True, "notes": []}
    rig.videos.rows[row.id].duration_s = 12.0
    monkeypatch.setattr(qc, "black_ends", lambda *_: asyncio.sleep(0, (0.0, 0.0)))
    clean = await rig.call("video_status", {"video_id": str(row.id)})
    assert "found nothing" in clean and "You cannot watch it" in clean
    assert "Before you say it is done" not in clean


async def test_video_status_waits_until_the_render_ends(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}, *_done()])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    out = await rig.call("video_status", {"video_id": str(row.id), "wait_s": 1800})
    assert isinstance(out, ToolOutput) and "Video made" in out
    await rig.service.close()


async def test_video_status_wait_ends_when_the_owner_writes(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    crew = HelperCrew()
    crew.stir.set()
    out = await rig.call("video_status", {"video_id": str(row.id), "wait_s": 1800}, crew=crew)
    assert isinstance(out, ToolOutput) and out.result_brief == "news came in"
    assert row.status == "rendering"
    await rig.service.close()


async def test_video_status_wait_on_a_render_cut_off_says_it_ended(recipe_calls: list) -> None:
    """A delete cancels the render before its row says so: the wait says it ended, not that
    it is still rendering."""
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    waiting = asyncio.ensure_future(
        rig.call("video_status", {"video_id": str(row.id), "wait_s": 1800})
    )
    await asyncio.sleep(0.05)
    await rig.service.cancel(row.id)
    out = await asyncio.wait_for(waiting, timeout=5)
    assert isinstance(out, ToolOutput) and out.result_brief == "ended"
    assert "has ended" in out
    await rig.service.close()


async def test_video_status_takes_only_a_video_of_this_chat() -> None:
    rig = _rig()
    bad = await rig.call("video_status", {"video_id": "abc"})
    assert bad.startswith("video_id must be a video id from this chat")
    miss = "No video with that id is in this chat."
    assert await rig.call("video_status", {"video_id": str(uuid.uuid4())}) == miss
    theirs = rig.videos.add(status="ready", agent_session_id=OTHER_CHAT)
    assert await rig.call("video_status", {"video_id": str(theirs.id)}) == miss
    assert await rig.call("video_status", {"video_id": str(theirs.id)}, chat=None) == (
        videomaketools._NO_CHAT
    )


async def test_jerv_checks_a_video_its_builder_made_and_a_builder_only_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A builder renders in its own session; jerv's video_status finds that video as the
    chat's (B4c), and a builder never reaches jerv's or another builder's."""
    from dataclasses import replace

    from tests.unit import test_video_render_service as svc

    builder = uuid.uuid4()
    monkeypatch.setattr(svc, "CREW_SESSIONS", [builder])
    rig = _rig()
    made = rig.videos.add(status="ready", agent_session_id=builder)
    out = await rig.call("video_status", {"video_id": str(made.id)})
    assert isinstance(out, ToolOutput) and str(made.id) in out
    assert await rig.call("video_status", {"video_id": str(made.id)[:8]}) != (
        "No video with that id is in this chat."
    )
    jervs = rig.videos.add(status="ready", agent_session_id=CHAT)
    child = replace(rig.ctx(chat=builder), depth=1)
    miss = await rig.tools["video_status"]({"video_id": str(jervs.id)}, child)
    assert miss == "No video with that id is in this chat."


async def test_stop_video_ends_a_render_and_frees_the_renderer(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    out = await rig.call("stop_video", {"video_id": str(row.id)[:8]})
    assert isinstance(out, ToolOutput) and out.result_brief == "stopped"
    assert "Stopped the render" in out and "make_video" in out
    assert (row.status, row.error) == ("failed", render.STOPPED)
    assert await rig.service.wait(row.id, 5)
    assert rig.service.live(row.id) is None
    # The card it already put in the chat shows the stop as it polls; no new card.
    assert out.view is None
    again = await rig.call("stop_video", {"video_id": str(row.id)})
    assert again == f"Video {row.id} is not rendering ({render.STOPPED}): nothing to stop."
    await rig.service.close()


async def test_a_chats_running_video_ends_its_wait_and_says_how(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    watch = video_watch(rig.service)
    assert watch(OTHER_CHAT) == []
    (pending,) = watch(CHAT)
    assert not pending.ended.is_set()
    await rig.call("stop_video", {"video_id": str(row.id)})
    assert pending.ended.is_set()
    assert pending.outcome() == (
        f"the video {str(row.id)[:8]} you started did not finish (it failed, was stopped or"
        " deleted); video_status says what it can."
    )
    assert watch(CHAT) == []
    await rig.service.close()


async def test_a_finished_video_says_so_when_it_ends_a_wait(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "running", "done": 30, "total": 900}, *_done()])
    await rig.call("make_video", {"recipe": "slideshow"})
    (row,) = rig.videos.rows.values()
    (pending,) = video_watch(rig.service)(CHAT)
    await asyncio.wait_for(pending.ended.wait(), timeout=5)
    assert row.status == "ready"
    assert pending.outcome() == (
        f"the video {str(row.id)[:8]} you started has finished rendering; video_status has it."
    )
    await rig.service.close()


async def test_stop_video_leaves_a_finished_video_and_another_chats_alone() -> None:
    rig = _rig()
    done = rig.videos.add(status="ready", blob_sha256="b" * 64)
    out = await rig.call("stop_video", {"video_id": str(done.id)})
    assert "had already finished" in out and done.status == "ready"
    # The card has no delete: the model must not send the owner looking for one.
    assert "no delete button" in out and "delete it from" not in out
    theirs = rig.videos.add(agent_session_id=OTHER_CHAT)
    miss = "No video with that id is in this chat."
    assert await rig.call("stop_video", {"video_id": str(theirs.id)}) == miss
    assert theirs.status == "rendering"
    assert await rig.call("stop_video", {"video_id": "abc"}) == (
        "video_id must be a video id from this chat, or its first 8+ characters."
    )


async def test_stop_video_says_when_the_render_finished_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _rig()
    row = rig.videos.add()

    async def finished_first(_ctx: Any, video_id: uuid.UUID) -> bool:
        rig.videos.rows[video_id].status = "ready"
        return False

    monkeypatch.setattr(rig.service, "stop", finished_first)
    out = await rig.call("stop_video", {"video_id": str(row.id)})
    assert "had already finished" in out


async def test_a_failed_render_says_why_and_what_next(recipe_calls: list) -> None:
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "failed", "error": "chrome died"}])
    _, out = await rig.render({"recipe": "slideshow"})
    assert out.startswith(f"Video {row_id(rig)} failed: the renderer could not make this video.")
    # A recipe's fix is new params, not a page to lint.
    assert "make_video recipe=slideshow again" in out
    assert "check_video" not in out and "use a recipe" not in out
    # A failed render is a failed step on the strip, though video_status itself worked.
    assert isinstance(out, ToolOutput) and out.result_brief == "failed" and out.failed


async def test_a_page_the_lint_refused_says_which_finding(recipe_calls: list) -> None:
    # What the box's renderer said of every puppet page before jb_puppet.js was fixed.
    said = (
        "\u2717  Cannot render: 1 error(s), 1 warning(s). template_literal_selector:"
        " querySelector uses a template literal variable (e.g. `${compId}`). Use a hardcoded"
        " string instead. Run hyperframes lint for details.\n@hf-diagnostic {}"
    )
    rig = _rig()
    rig.sidecar.scripts.append([{"state": "failed", "error": said}])
    _, out = await rig.render({"recipe": "slideshow"})
    assert (
        "could not make this video: its lint refused the page. template_literal_selector:"
        " querySelector uses a template literal variable" in out
    )
    assert "Run hyperframes lint" not in out and "@hf-diagnostic" not in out
    assert "instead.." not in out


def test_only_a_lint_refusal_is_named() -> None:
    assert render.lint_refusal("chrome died") is None
    assert render.lint_refusal("Cannot render: 1 error(s). ") is None
    assert render.lint_refusal("Cannot render: 2 error(s). a: b.") == "a: b."
    bare = 'Cannot render: 1 error(s). bad_rule: x\n@hf-diagnostic {"path": "/work/j/index.html"}'
    assert render.lint_refusal(bare) == "bad_rule: x"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({}, "exactly one of recipe"),
        ({"recipe": "slideshow", "draft_id": "x"}, "exactly one of recipe"),
        ({"recipe": "montage"}, "There is no recipe 'montage'"),
        ({"recipe": "slideshow", "aspect": "wide"}, "aspect must be"),
        ({"recipe": "slideshow", "quality": "4k"}, "quality must be"),
        ({"recipe": "slideshow", "params": "{nope"}, "params must be an object"),
        ({"recipe": "slideshow", "params": [1]}, "params must be an object"),
        ({"draft_id": "abc"}, "or its first 8+ characters"),
        ({"recipe": "slideshow", "params": {"bad": True}}, "bad is not a slideshow option"),
    ],
)
async def test_bad_arguments_are_sentences(
    recipe_calls: list, args: dict[str, Any], expected: str
) -> None:
    rig = _rig()
    out = await rig.call("make_video", args)
    assert expected in out
    assert not rig.videos.rows


async def test_no_chat_and_no_renderer_are_sentences(recipe_calls: list) -> None:
    rig = _rig()
    assert "made in a chat" in await rig.call("make_video", {"recipe": "slideshow"}, chat=None)
    off = _rig(url="")
    out = await off.call("make_video", {"recipe": "slideshow"})
    assert out == "The video could not be started: video rendering is not configured on this box."


async def test_a_full_queue_is_a_sentence(
    recipe_calls: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _rig()

    async def busy(*_a: Any, **_k: Any) -> Any:
        raise VideoBusyError(render.QUEUE_FULL)

    monkeypatch.setattr(rig.service, "start_render", busy)
    out = await rig.call("make_video", {"recipe": "slideshow"})
    assert out.startswith("Nothing was started: two videos are already rendering")


# ---- check_video ------------------------------------------------------------------------------


async def test_a_new_page_becomes_a_linted_draft_with_stills_for_a_seeing_model() -> None:
    rig = _rig()
    current = rig.assets.add({})
    out = await rig.call("check_video", {"html": PAGE})
    (draft,) = rig.drafts.rows.values()
    assert draft.agent_session_id == CHAT and draft.manifest_id == current.id
    assert rig.blobs.data[draft.html_sha256].decode() == PAGE
    assert out.startswith(f"Draft {draft.id} stored.")
    assert "The page declares 12 s." in out and "Lint is clean." in out
    assert rig.sidecar.snapshot_calls == ["1.5,4.5,7.5,10.5"]
    assert isinstance(out, ToolOutput) and len(out.images) == 4
    assert out.images[0].media_type == "image/jpeg"
    assert out.result_brief == "lint clean · 4 stills"


async def test_stills_for_a_text_only_model_are_described_not_sent() -> None:
    rig = _rig()
    out = await rig.call("check_video", {"html": PAGE, "at": [1, 2, 99]}, see=False)
    assert "cannot see pictures" in out and "1, 2, 11.95 s" in out
    assert isinstance(out, ToolOutput) and out.images == ()


async def test_lint_errors_are_listed_and_hold_back_the_stills() -> None:
    rig = _rig()
    rig.sidecar.findings = [
        {"code": "missing-timeline", "severity": "error", "message": "no timeline", "line": 3},
        {"code": "font", "severity": "warning", "message": "unknown font"},
    ]
    out = await rig.call("check_video", {"html": PAGE})
    assert "Lint: 1 error(s), 1 warning(s):" in out
    assert "- error missing-timeline (line 3): no timeline" in out
    assert "- warning font: unknown font" in out
    assert rig.sidecar.snapshot_calls == []
    assert isinstance(out, ToolOutput) and out.result_brief == "1 errors"


async def test_jbfx_issues_are_listed_beside_the_lint_and_keep_the_stills() -> None:
    rig = _rig()
    rig.sidecar.jbfx_issues = [
        'titleCard: unknown option "durration" (did you mean "dur"?), ignored',
        'grade: unknown look "teal_orange", used "warm" (did you mean "teal-orange"?)',
    ]
    out = await rig.call("check_video", {"html": PAGE})
    assert "Lint is clean." in out
    assert (
        "JBFX issues (each fell back to what it names; fix the page, and see"
        " check_video reference=true for every helper's options):\n"
        '- titleCard: unknown option "durration" (did you mean "dur"?), ignored\n'
        '- grade: unknown look "teal_orange"'
    ) in out
    # A fallback is not a lint error: the stills are still taken and make_video offered.
    assert len(rig.sidecar.snapshot_calls) == 1 and "Next: make_video" in out
    assert (
        isinstance(out, ToolOutput) and out.result_brief == "lint clean · 2 JBFX issues · 4 stills"
    )


async def test_the_jbfx_reference_is_answered_on_request_and_stores_nothing() -> None:
    rig = _rig()
    out = await rig.call("check_video", {"reference": True})
    assert isinstance(out, ToolOutput) and out.result_brief == "JBFX reference"
    assert "slides(tl, shots" in out and "LightningFlash" in out and "JBFX.drawLoop" in out
    assert rig.drafts.rows == {} and rig.sidecar.snapshot_calls == []
    mixed = await rig.call("check_video", {"reference": True, "html": PAGE})
    assert "reference goes alone" in mixed and rig.drafts.rows == {}


def test_the_reference_names_every_helper_the_library_checks() -> None:
    js = (Path(videomaketools.__file__).parents[1] / "video" / "jb_fx.js").read_text()
    table = js[js.index("var KEYS = {") : js.index("};", js.index("var KEYS = {"))]
    helpers = re.findall(r"^\s+(\w+): ", table, re.M)
    assert len(helpers) > 40
    reference = jb_fx_reference()
    assert [h for h in helpers if h not in reference] == []


def test_check_video_tool_text_stays_small() -> None:
    # The JBFX catalog moved to `reference=true` (2026-12-23): the tool text rides on every
    # turn of every chat, so it holds the page rules and the helper names only.
    # v27 added `presenter` (one line, its options in make_video's text).
    tool = Path(videomaketools.__file__).parent / "tools" / "check_video.tool"
    assert len(tool.read_bytes()) < 7_200


async def test_editor_only_warnings_are_counted_in_one_line_not_listed() -> None:
    rig = _rig()
    rig.sidecar.findings = [
        {"code": "font", "severity": "warning", "message": "unknown font"},
        *[
            {"code": "studio_missing_editable_id", "severity": "warning", "message": "no id"}
            for _ in range(5)
        ],
        {"code": "timeline_track_too_dense", "severity": "warning", "message": "dense"},
    ]
    out = await rig.call("check_video", {"html": PAGE})
    assert "Lint: 0 error(s), 7 warning(s):" in out
    assert "- warning font: unknown font" in out and "no id" not in out
    assert (
        "- 6 advisory warnings about the HyperFrames editor, not the video"
        " (studio_missing_editable_id, timeline_track_too_dense): ignore them." in out
    )


async def test_edits_revise_the_draft_and_take_fresh_stills() -> None:
    rig = _rig()
    await rig.call("check_video", {"html": PAGE})
    (draft,) = rig.drafts.rows.values()
    out = await rig.call(
        "check_video",
        {"draft_id": str(draft.id), "edits": [{"find": ">two<", "replace": ">deux<"}]},
    )
    assert out.startswith(f"Draft {draft.id} stored.")
    assert draft.rounds == 1 and ">deux<" in rig.blobs.data[draft.html_sha256].decode()
    assert isinstance(out, ToolOutput) and len(out.images) == 4
    assert len(rig.sidecar.snapshot_calls) == 2


async def test_a_presenter_joins_a_hand_written_draft() -> None:
    rig = _rig()
    await rig.call("check_video", {"html": PAGE})
    (draft,) = rig.drafts.rows.values()
    first = draft.html_sha256
    none = await rig.call("check_video", {"draft_id": str(draft.id), "presenter": "tom"})
    assert "voiceover lines" in none and "Nothing was changed." in none
    assert draft.html_sha256 == first
    voice = '<audio src="assets/n1.wav" data-audio-group="voiceover" data-start="1"'
    voice += ' data-duration="3"></audio>'
    voice += "<script>window.__timelines = {main: gsap.timeline({paused: true})};</script>"
    out = await rig.call(
        "check_video",
        {
            "draft_id": str(draft.id),
            "edits": [{"find": ">two</div>", "replace": f">two</div>{voice}"}],
            "presenter": {"puppet": "tom", "corner": "bottom_left"},
        },
    )
    assert out.startswith(f"Draft {draft.id} stored.")
    page = rig.blobs.data[draft.html_sha256].decode()
    assert 'data-scene="presenter"' in page and "JBPuppet.mount(tl," in page
    refused = await rig.call("check_video", {"html": PAGE, "presenter": "tom"})
    assert "presenter goes with a draft_id" in refused


async def test_a_saved_puppet_presents_by_its_id() -> None:
    saved = FakePuppets()
    kelp = saved.add()
    rig = _rig(saved=saved)
    voice = '<audio src="assets/n1.wav" data-audio-group="voiceover" data-start="1"'
    voice += ' data-duration="3"></audio>'
    voice += "<script>window.__timelines = {main: gsap.timeline({paused: true})};</script>"
    await rig.call("check_video", {"html": PAGE.replace(">two</div>", f">two</div>{voice}")})
    (draft,) = rig.drafts.rows.values()
    gone = await rig.call(
        "check_video", {"draft_id": str(draft.id), "presenter": str(uuid.uuid4())}
    )
    assert "no saved puppet" in gone and "Nothing was changed." in gone
    out = await rig.call("check_video", {"draft_id": str(draft.id), "presenter": kelp})
    assert out.startswith(f"Draft {draft.id} stored.")
    page = rig.blobs.data[draft.html_sha256].decode()
    assert 'data-text="Captain Kelp"' in page
    # Tom and Scout, and words that are no id, are never looked up.
    await rig.call("check_video", {"draft_id": str(draft.id), "presenter": "bob"})
    assert saved.asked.count(kelp) == 1 and "bob" not in saved.asked


async def test_a_recipe_gets_the_saved_puppets_it_names(recipe_calls: list) -> None:
    saved = FakePuppets()
    kelp = saved.add()
    rig = _rig(saved=saved)
    rig.assets.add({"pictures": [], "clips": [], "narration": [], "track": None})
    await rig.call("check_video", {"recipe": "puppet", "params": {"puppet": kelp}})
    await rig.call("make_video", {"recipe": "slideshow", "params": {"presenter": {"puppet": kelp}}})
    await rig.call("make_video", {"recipe": "slideshow", "params": {"presenter": "tom"}})
    assert [set(c.get("cast", ())) for c in recipe_calls] == [{kelp}, {kelp}, set()]
    assert recipe_calls[0]["cast"][kelp].name == "Captain Kelp"


async def test_a_find_must_occur_exactly_once_and_nothing_lands_otherwise() -> None:
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    draft = rig.drafts.add(sha)
    missing = await rig.call(
        "check_video",
        {
            "draft_id": str(draft.id),
            "edits": [{"find": ">two<", "replace": ">2<"}, {"find": "absent", "replace": ""}],
        },
    )
    assert "The find 'absent' does not occur in the page" in missing
    twice = await rig.call(
        "check_video", {"draft_id": str(draft.id), "edits": [{"find": "clip", "replace": "x"}]}
    )
    assert "The find 'clip' occurs 2 times" in twice
    assert draft.rounds == 0 and draft.html_sha256 == sha


async def test_a_draft_takes_as_many_revisions_as_the_model_wants() -> None:
    # The owner wants jerv, not a fixed count, to decide when a page is done (2026-12-20).
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    draft = rig.drafts.add(sha)
    for n in range(6):
        out = await rig.call(
            "check_video",
            {
                "draft_id": str(draft.id),
                "edits": [{"find": f"two{'!' * n}<", "replace": f"two{'!' * (n + 1)}<"}],
            },
        )
        assert out.startswith(f"Draft {draft.id} stored.")
        assert isinstance(out, ToolOutput) and len(out.images) == 4
        assert "Next: make_video with this draft_id" in out
    assert draft.rounds == 6 and len(rig.sidecar.snapshot_calls) == 6


async def test_lint_errors_after_many_revisions_still_ask_for_a_fix() -> None:
    rig = _rig()
    draft = rig.drafts.add(await rig.blobs.put(PAGE.encode()))
    draft.rounds = 9
    rig.sidecar.findings = [
        {"code": "gsap_animates_clip_element", "severity": "error", "message": "autoAlpha"}
    ]
    out = await rig.call(
        "check_video",
        {"draft_id": str(draft.id), "edits": [{"find": ">two<", "replace": ">deux<"}]},
    )
    assert "Fix them with check_video draft_id" in out and "make_video" not in out
    assert draft.rounds == 10 and rig.sidecar.snapshot_calls == []


async def test_a_whole_new_page_revises_a_draft() -> None:
    rig = _rig()
    draft = rig.drafts.add(await rig.blobs.put(PAGE.encode()))
    fixed = PAGE.replace(">two<", ">deux<")
    out = await rig.call("check_video", {"draft_id": str(draft.id), "html": fixed})
    assert f"Draft {draft.id} stored." in out
    assert rig.blobs.data[draft.html_sha256].decode() == fixed
    assert len(rig.drafts.rows) == 1
    both = await rig.call(
        "check_video",
        {"draft_id": str(draft.id), "html": fixed, "edits": [{"find": "a", "replace": "b"}]},
    )
    assert both.startswith("edits go with a draft_id alone")
    blank = await rig.call("check_video", {"draft_id": str(draft.id), "html": "  "})
    assert blank == "html must be the page's text." and draft.rounds == 1


async def test_another_chats_draft_is_a_miss() -> None:
    rig = _rig()
    draft = rig.drafts.add(await rig.blobs.put(PAGE.encode()), chat=OTHER_CHAT)
    out = await rig.call(
        "check_video", {"draft_id": str(draft.id), "edits": [{"find": "two", "replace": "x"}]}
    )
    assert out == NO_DRAFT
    assert draft.rounds == 0


async def test_a_recipe_becomes_a_draft_for_hand_tuning(recipe_calls: list) -> None:
    rig = _rig()
    out = await rig.call("check_video", {"recipe": "slideshow", "aspect": "square"})
    (draft,) = rig.drafts.rows.values()
    name = "recipe-slideshow.html"
    assert page_source(rig.blobs.data[draft.html_sha256].decode()) == (PAGE, name)
    assert recipe_calls[0]["size"] == (1080, 1080)
    assert "Lint is clean." in out
    assert rig.pad.files[CHAT][name] == PAGE and f"pad_edit {name}" in out
    # Trying the recipe again is a version of the same file, not another file.
    await rig.call("check_video", {"recipe": "slideshow", "aspect": "square"})
    assert list(rig.pad.files[CHAT]) == [name]
    bad = await rig.call("check_video", {"recipe": "slideshow", "params": {"bad": 1}})
    assert bad.startswith("bad is not")


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({}, "exactly one of html"),
        ({"html": PAGE, "recipe": "slideshow"}, "exactly one of html"),
        ({"html": PAGE, "edits": [{"find": "a", "replace": "b"}]}, "edits go with a draft_id"),
        ({"html": "   "}, "html must be the page's text"),
        ({"html": "x" * (2 * 1024 * 1024 + 1)}, "over 2 MB"),
        ({"draft_id": "nope"}, "or its first 8+ characters"),
        ({"recipe": "slideshow", "aspect": "tall"}, "aspect must be"),
    ],
)
async def test_check_video_bad_arguments(
    recipe_calls: list, args: dict[str, Any], expected: str
) -> None:
    rig = _rig()
    assert expected in await rig.call("check_video", args)


async def test_check_video_failures_on_the_way_are_sentences() -> None:
    rig = _rig()
    assert "made in a chat" in await rig.call("check_video", {"html": PAGE}, chat=None)
    remote = await rig.call("check_video", {"html": PAGE + '<img src="https://x.test/a.png">'})
    assert "cannot become a video yet: the page references the internet" in remote
    rig.sidecar.lint_status = 500
    assert "could not lint it" in await rig.call("check_video", {"html": PAGE})
    # A refusal of the project is no hiccup: its words come through, with no retry hint.
    rig.sidecar.lint_status = 413
    refused = await rig.call("check_video", {"html": PAGE})
    assert "The renderer refused it: lint broke." in refused and "try again" not in refused
    # The api's own credentials turned away are no fault of the page.
    rig.sidecar.lint_status = 403
    assert "could not lint it" in await rig.call("check_video", {"html": PAGE})
    rig.sidecar.lint_status = 200
    # Too few times are topped up rather than refused, so the stills are still taken.
    one_at = await rig.call("check_video", {"html": PAGE, "at": [1]})
    assert "Stills at 1, 1.5, 4.5 s" in one_at
    # A placeholder draft_id beside a new page is no draft_id, not a bad one.
    placeholder = await rig.call("check_video", {"html": PAGE, "draft_id": "none"})
    assert placeholder.startswith("Draft ") and "stored" in placeholder
    gone = rig.drafts.add("f" * 64)
    out = await rig.call(
        "check_video", {"draft_id": str(gone.id), "edits": [{"find": "a", "replace": "b"}]}
    )
    assert out == "The draft's page cannot be read: the page is no longer stored."


# ---- one copy of each page: the draft follows its pad file ---------------------------------


def _from_pad(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Any:
    """check_video as the registry wraps it, so `pad:` references resolve as in a turn."""
    from jbrain.agent import padtools

    monkeypatch.setattr(padtools, "scoped_session", fake_scoped)
    return with_pad_refs("check_video", rig.tools["check_video"], None, rig.pad)  # type: ignore[arg-type]


def _draft_page(rig: Rig, draft_id: uuid.UUID) -> tuple[str, str | None]:
    return page_source(rig.blobs.data[rig.drafts.rows[draft_id].html_sha256].decode())


async def test_edits_land_in_the_pad_file_so_a_later_pad_edit_never_undoes_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _rig()
    check = _from_pad(rig, monkeypatch)
    rig.pad.files[CHAT] = {"video.html": PAGE}
    first = await check({"html": "pad:video.html"}, rig.ctx())
    (draft,) = rig.drafts.rows.values()
    assert "from the pad file video.html" in first and "pad_edit video.html" in first
    await check(
        {"draft_id": str(draft.id), "edits": [{"find": ">two<", "replace": ">TWO<"}]}, rig.ctx()
    )
    assert ">TWO<" in rig.pad.files[CHAT]["video.html"]
    # A pad_edit after the edits, then the revision the prompt teaches: both changes stand.
    rig.pad.files[CHAT]["video.html"] = rig.pad.files[CHAT]["video.html"].replace(
        "</body>", "<!-- later --></body>"
    )
    await check({"draft_id": str(draft.id), "html": "pad:video.html"}, rig.ctx())
    page, source = _draft_page(rig, draft.id)
    assert ">TWO<" in page and "<!-- later -->" in page and source == "video.html"
    # Edits always start from the file as it stands, never the stored copy.
    rig.pad.files[CHAT]["video.html"] = page.replace(">TWO<", ">THREE<")
    await check(
        {"draft_id": str(draft.id), "edits": [{"find": "later", "replace": "last"}]}, rig.ctx()
    )
    page, _ = _draft_page(rig, draft.id)
    assert ">THREE<" in page and "<!-- last -->" in page
    assert rig.pad.files[CHAT]["video.html"] == page
    # draft_id alone reads its own file again.
    rig.pad.files[CHAT]["video.html"] = page.replace(">THREE<", ">FOUR<")
    again = await check({"draft_id": str(draft.id)[:8]}, rig.ctx())
    assert ">FOUR<" in _draft_page(rig, draft.id)[0] and "Lint is clean." in again


async def test_make_video_refuses_a_draft_whose_pad_file_moved_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _rig()
    check = _from_pad(rig, monkeypatch)
    rig.pad.files[CHAT] = {"video.html": PAGE}
    await check({"html": "pad:video.html"}, rig.ctx())
    (draft,) = rig.drafts.rows.values()
    rig.pad.files[CHAT]["video.html"] = PAGE.replace(">two<", ">TWO<")
    stale = await rig.call("make_video", {"draft_id": str(draft.id)})
    assert isinstance(stale, str) and "has changes check_video has not stored" in stale
    assert not rig.videos.rows
    await check({"draft_id": str(draft.id)}, rig.ctx())
    started = await rig.call("make_video", {"draft_id": str(draft.id)})
    assert isinstance(started, ToolOutput) and len(rig.videos.rows) == 1
    await rig.service.close()


async def test_a_read_videos_draft_follows_the_file_read_video_named_not_video_html(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _rig()
    check = _from_pad(rig, monkeypatch)
    sha = await rig.blobs.put(PAGE.encode())
    row = rig.videos.add(html_sha256=sha, status="ready", width=1920, height=1080)
    rig.pad.files[CHAT] = {"video.html": "<html>an older page</html>"}
    out = await rig.call("read_video", {"video_id": str(row.id)})
    name = f"video-{str(row.id)[:8]}.html"
    assert f"the pad file {name}" in out and f"pad_edit {name}" in out
    draft = list(rig.drafts.rows.values())[-1]
    rig.pad.files[CHAT][name] = PAGE.replace(">two<", ">fixed<")
    await check({"draft_id": str(draft.id)}, rig.ctx())
    assert ">fixed<" in _draft_page(rig, draft.id)[0]
    # Switching the draft to another file is said, never silent.
    switched = await check({"draft_id": str(draft.id), "html": "pad:video.html"}, rig.ctx())
    assert f"now follows the pad file video.html, not {name}" in switched


async def test_a_draft_with_no_pad_file_needs_edits_or_html() -> None:
    rig = _rig()
    await rig.call("check_video", {"html": PAGE})
    (draft,) = rig.drafts.rows.values()
    assert _draft_page(rig, draft.id) == (PAGE, None)
    out = await rig.call("check_video", {"draft_id": str(draft.id)})
    assert out == (
        f"Draft {draft.id} has no pad file to read: give edits to change its page, or html to"
        " replace it."
    )
    edited = await rig.call(
        "check_video", {"draft_id": str(draft.id), "edits": [{"find": ">two<", "replace": ">2<"}]}
    )
    assert "Or check_video draft_id + edits." in edited and not rig.pad.files
    # A mark typed into inline html is never taken as the draft's file.
    await rig.call("check_video", {"html": PAGE + "\n<!-- jbrain pad: video.html -->\n"})
    assert _draft_page(rig, list(rig.drafts.rows)[-1]) == (PAGE, None)


# ---- read_video -------------------------------------------------------------------------------


async def test_read_video_gives_an_outline_and_a_fresh_draft_never_the_page() -> None:
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    manifest = rig.assets.add({"pictures": [{"name": "p1.jpg"}], "track": {"name": "track.mp3"}})
    row = rig.videos.add(
        html_sha256=sha,
        manifest_id=manifest.id,
        recipe="slideshow",
        status="ready",
        duration_s=12.0,
        width=1920,
        height=1080,
        quality="standard",
    )
    out = await rig.call("read_video", {"video_id": str(row.id)[:8]})
    assert SECRET not in out and "<div" not in out
    assert f"Video {row.id}: Beach day, ready, 0:12, 1920x1080, standard, recipe slideshow." in out
    assert "Outline (2 scenes):" in out and "- 0.0-6.0 s: div\n" in out
    assert "Assets: p1.jpg, track.mp3" in out
    (draft,) = rig.drafts.rows.values()
    name = f"video-{str(row.id)[:8]}.html"
    assert draft.agent_session_id == CHAT
    assert page_source(rig.blobs.data[draft.html_sha256].decode()) == (PAGE, name)
    assert draft.manifest_id == manifest.id
    assert f"Draft {draft.id}" in out
    assert isinstance(out, ToolOutput) and out.result_brief == "2 scenes"
    # The page is not poured into the context, but it is in the pad to read and edit, and
    # the result names that file.
    assert rig.pad.files[CHAT][name] == PAGE and f"the pad file {name}" in out
    # Reading it again is the same file, not another one filling the pad, and fixes made
    # there are kept, not laid over by the rendered page.
    rig.pad.files[CHAT][name] = PAGE + "<!-- fixed -->"
    again = await rig.call("read_video", {"video_id": str(row.id)[:8]})
    assert list(rig.pad.files[CHAT]) == [name] and "with changes made there" in again
    assert rig.pad.files[CHAT][name].endswith("<!-- fixed -->")
    # The new draft is the file as it stands, fixes and all.
    newest = list(rig.drafts.rows.values())[-1]
    assert page_source(rig.blobs.data[newest.html_sha256].decode())[0].endswith("<!-- fixed -->")


async def test_read_video_keeps_to_this_chat() -> None:
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    theirs = rig.videos.add(html_sha256=sha, agent_session_id=OTHER_CHAT)
    miss = "No video with that id is in this chat."
    assert await rig.call("read_video", {"video_id": str(theirs.id)}) == miss
    assert await rig.call("read_video", {"video_id": str(theirs.id)[:8]}) == miss
    assert "first 8+ characters" in await rig.call("read_video", {"video_id": "abc"})
    assert "first 8+ characters" in await rig.call("read_video", {"video_id": "zzzzzzzzzz"})
    assert "made in a chat" in await rig.call("read_video", {"video_id": "x"}, chat=None)
    assert not rig.drafts.rows


async def test_read_video_an_ambiguous_prefix_and_a_lost_page() -> None:
    rig = _rig()
    sha = await rig.blobs.put(PAGE.encode())
    a = rig.videos.add(id=uuid.UUID("abcdef01-0000-4000-8000-000000000001"), html_sha256=sha)
    rig.videos.add(id=uuid.UUID("abcdef01-0000-4000-8000-000000000002"), html_sha256=sha)
    assert "2 videos in this chat start abcdef01" in await rig.call(
        "read_video", {"video_id": "abcdef01"}
    )
    lost = rig.videos.add(html_sha256="e" * 64, recipe=None)
    out = await rig.call("read_video", {"video_id": str(lost.id)})
    assert out == f"Video {lost.id}'s page cannot be read: the page is no longer stored."
    found = await rig.call("read_video", {"video_id": str(a.id)})
    assert "recipe none (a free-form page)" in found and "Assets: none" in found


# ---- the pure parts ---------------------------------------------------------------------------


def test_snapshot_times_default_and_clamp() -> None:
    assert snapshot_times({}, 8.0) == [1.0, 3.0, 5.0, 7.0]
    assert snapshot_times({"at": [-1, 4, 50]}, 10.0) == [0.0, 4.0, 9.95]
    for bad in (["a", 1, 2], [True, 1, 2], "1,2,3"):
        with pytest.raises(ValueError):
            snapshot_times({"at": bad}, 10.0)


def test_snapshot_times_fit_a_count_outside_three_to_eight() -> None:
    # Twelve times thin to eight, keeping the first and the last.
    twelve = [6, 40, 105, 175, 240, 300, 340, 420, 500, 580, 630, 655]
    thinned = snapshot_times({"at": twelve}, 660.0)
    assert len(thinned) == 8 and thinned[0] == 6.0 and thinned[-1] == 655.0
    assert thinned == sorted(thinned) and set(thinned) <= {float(t) for t in twelve}
    # One time keeps it, topped up from the default spread to three.
    assert snapshot_times({"at": [505]}, 600.0) == [75.0, 225.0, 505.0]
    # Times past the end fold onto one frame, and the stills come back in order.
    folded = snapshot_times({"at": [30, 1, 29, 2, 28, 3, 27, 4, 26, 5, 25, 6]}, 10.0)
    assert folded == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 9.95]
    assert snapshot_times({"at": [50, 60, 70]}, 10.0) == [1.25, 3.75, 9.95]
    # A given time that is already one of the spread is not doubled.
    assert snapshot_times({"at": [1, 3]}, 8.0) == [1.0, 3.0, 5.0]


def test_a_placeholder_draft_id_reads_as_none() -> None:
    assert without_placeholder_draft({"html": "pad:v.html", "draft_id": "none"}) == {
        "html": "pad:v.html"
    }
    assert without_placeholder_draft({"draft_id": " Null "}) == {}
    kept = {"draft_id": "6f1c2a9e"}
    assert without_placeholder_draft(kept) is kept


def test_edits_and_durations() -> None:
    assert (
        apply_edits("a b c", [{"find": "b", "replace": "B"}, {"find": "B c", "replace": "x"}])
        == "a x"
    )
    for bad in ([], "x", [1], [{"find": "", "replace": "x"}], [{"find": "a"}]):
        with pytest.raises(ValueError):
            apply_edits("a", bad)
    assert declared_duration(PAGE) == 12.0
    assert declared_duration('<div data-duration="3.5" data-composition-id="m">') == 3.5
    assert declared_duration("<div>") is None
    # Every quoting HTML allows, as the sidecar and the browser accept them.
    assert declared_duration("<div data-composition-id='m' data-duration='7'>") == 7.0
    assert declared_duration("<div data-composition-id=m data-duration=8>") == 8.0


# ---- no per-chat bound -----------------------------------------------------------------------


async def test_new_drafts_and_stills_are_not_capped_per_hour() -> None:
    rig = _rig()
    for _ in range(8):
        out = await rig.call("check_video", {"html": PAGE})
        assert isinstance(out, ToolOutput) and len(out.images) == 4
    assert len(rig.drafts.rows) == 8 and len(rig.sidecar.snapshot_calls) == 8


async def test_four_photos_and_an_mp3_make_a_video_cut_on_the_downbeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The done-when path (plan §5): one video_assets call and one make_video call, with the
    real recipe builder, give a page cut on the track's bars and a project with every file."""
    from jbrain.agent import videoassettools
    from jbrain.video.audio_data import AudioAnalysis
    from tests.unit import test_videoassettools as tva

    @asynccontextmanager
    async def _s(_maker: object, _ctx: SessionContext):
        yield object()

    monkeypatch.setattr(videoassettools, "scoped_session", _s)
    monkeypatch.setattr("jbrain.agent.chat_images.scoped_session", _s)
    rig = _rig()
    images, attachments = tva._ById(), tva._Attachments()
    ids = [f"aaaa000{i}-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
    for i, row_id in enumerate(ids):
        sha = await rig.blobs.put(tva._jpeg(400 + i, 300))
        images.add(tva._Row(uuid.UUID(row_id), sha))
    attachments.add(
        tva.ATT_SONG, await rig.blobs.put(b"ID3 an mp3"), "audio/mpeg", chat=str(CHAT), size=10
    )
    analysis: AudioAnalysis = tva._analysis(duration=40.0, bpm=96.0, confidence=0.8)

    async def analyze(_data: bytes, *, bpm_hint: float | None = None) -> AudioAnalysis:
        return analysis

    gather = videoassettools.build_video_asset_handlers(
        blobs=rig.blobs,
        maker=object(),  # type: ignore[arg-type]
        attachments=attachments,  # type: ignore[arg-type]
        images=images,  # type: ignore[arg-type]
        music=tva._ById(),  # type: ignore[arg-type]
        assets=rig.assets,  # type: ignore[arg-type]
        settings_store=object(),  # type: ignore[arg-type]
        tts_url="",
        analyze=analyze,
    )["video_assets"]
    gathered = await gather({"pictures": ids, "audio": tva.ATT_SONG}, rig.ctx())
    assert gathered.startswith("Video assets saved"), gathered

    rig.sidecar.scripts.append(_done())
    _, out = await rig.render({"recipe": "slideshow"})
    assert out.startswith("Video made and shown"), out
    (row,) = rig.videos.rows.values()
    page = rig.blobs.data[row.html_sha256].decode()
    manifest_row = rig.assets.rows[row.manifest_id]  # type: ignore[index]
    manifest = manifest_row.manifest

    xf = float(re.search(r"const X=([\d.]+)", page).group(1))  # type: ignore[union-attr]
    starts = [
        float(m) for m in re.findall(r'data-scene="picture"[^>]*?data-start="([\d.]+)"', page)
    ]
    assert len(starts) == 4 and starts[0] == 0.0
    downbeats = analysis.downbeats
    for start in starts[1:]:
        assert min(abs(start + xf / 2 - d) for d in downbeats) < 0.01

    files = await render.build_project(page, manifest, rig.blobs, jb_audio=b"// jb")
    for path in (
        "assets/track.mp3",
        "audio/audio-data.js",
        "vendor/jb-audio.js",
        "assets/p1.jpg",
        "assets/p2.jpg",
        "assets/p3.jpg",
        "assets/p4.jpg",
    ):
        assert path in files


def test_the_stills_log_forgets_a_chat_whose_hour_has_passed() -> None:
    now = [1000.0]
    log = videomaketools.StillsLog(clock=lambda: now[0])
    assert log.this_hour(CHAT) == 0
    assert not log.times  # a read makes no entry
    log.add(CHAT)
    log.add(CHAT)
    assert log.this_hour(CHAT) == 2 and log.this_hour(OTHER_CHAT) == 0
    assert set(log.times) == {CHAT}
    now[0] += 3601.0
    assert log.this_hour(CHAT) == 0
    assert not log.times  # the emptied chat's key goes with its last round


async def test_a_page_that_forgot_the_track_is_told_it_plays_anyway() -> None:
    rig = _rig()
    track = {
        "name": "song.mp3",
        "sha256": await rig.blobs.put(b"mp3"),
        "audio_data_sha256": await rig.blobs.put(b"window.__audio={}"),
        "duration_s": 70.0,
    }
    rig.assets.add({"pictures": [], "clips": [], "narration": [], "track": track})
    out = await rig.call("check_video", {"html": PAGE})
    assert "The page played no audio, so the chat's track plays from 0 s" in out
    page = PAGE.replace("</div></body>", '<audio src="assets/song.mp3"></audio></div></body>')
    out = await rig.call("check_video", {"html": page})
    assert "played no audio" not in out


def test_a_page_that_rebuilds_jbfx_gets_a_hint_never_an_error() -> None:
    own = (
        "<script>function lerp(a,b,u){return a+(b-a)*u}\n"
        "const ease = (v) => v*v*(3-2*v); var fbm = function (x) { return x; };\n"
        "function graticule(a){}\nlet kenBurns = (el) => el;\n"
        "const b = JBAudio.bandsAt(t); for (const v of b) ctx.fillRect(0, 0, 4, v);</script>"
    )
    hint = jbfx_hint(own)
    assert hint is not None and hint.startswith("Hint (not an error): JBFX already has")
    for name in ("lerp", "ease", "fbm", "graticule", "slides", "spectrum"):
        assert f"JBFX.{name}" in hint
    v3 = jbfx_hint(
        "<script>function screenShake(el){}\nconst splitChars = (el) => [];\n"
        "function rgbSplit(){}\nlet letterbox = () => 0;</script>"
    )
    assert v3 is not None
    for name in ("shake", "kinetic", "chromatic", "letterbox"):
        assert f"JBFX.{name}" in v3
    # Using JBFX, or naming something else, says nothing.
    assert jbfx_hint("<script>JBFX.drawLoop(tl, (t) => JBFX.spectrum(ctx, t));</script>") is None
    assert jbfx_hint("<script>function drawCity(){} const lerpish = 1;</script>") is None


async def test_check_video_passes_the_hint_on_with_a_clean_lint() -> None:
    rig = _rig()
    out = await rig.call(
        "check_video",
        {"html": PAGE.replace("</body>", "<script>function fbm(x){}</script></body>")},
    )
    assert "Lint is clean." in out and "JBFX already has fbm; use JBFX.fbm" in out
    assert isinstance(out, ToolOutput) and out.result_brief == "lint clean · 4 stills"


def test_a_shader_cut_the_library_lacks_gets_a_hint() -> None:
    page = (
        "<script>JBFX.slides(tl, '#shots', {transition: 'gl:CrossWarp', cuts: [{}, "
        '{transition: "gl:inkbleed"}, {transition: `gl:Melty`}]});</script>'
    )
    hint = gl_cut_hint(page)
    assert hint is not None and hint.startswith(
        "Hint (not an error): no shader cut is called Melty,"
    )
    assert "CrossWarp" in hint and "it crossfades" in hint
    assert gl_cut_hint("<script>JBFX.slides(tl, s, {transition: 'gl:LensFlare'});</script>") is None
    own = gl_cut_hint(
        "<script>JBFX.glCut(tl, '#a', '#b', {start: 2, name: 'Wobble'});'GL:Fizz'</script>"
    )
    assert own is not None and "Wobble, Fizz" in own and "they crossfade" in own
    assert gl_cut_hint("<script>JBFX.glCut(tl, a, b, {name: 'gl:CrossWarp'});</script>") is None


_CLIPS = """<div id="root" class="clip" data-composition-id="main" data-start="0" data-duration="9">
<div id="a" class="clip" data-start="0" data-duration="3"><img src="assets/a.png"></div>
<div id="b" class="clip" data-start="3" data-duration="%s"><div class="f"><img src="b.png"></div>
</div><div id="c" class="clip" data-start="5.6" data-duration="3.4"><img src="c.png"></div>
<p id="l1" class="clip" data-start="6" data-duration="1">a line</p>
<p id="l2" class="clip" data-start="7" data-duration="1">the next</p></div>
<script>tl.fromTo('#b .f',{opacity:0},{opacity:1,duration:.4},3)</script>"""


def test_picture_clips_meeting_end_to_end_get_a_crossfade_hint() -> None:
    # Clips abutting at 3 s with the next one faded in from 0 dipped every cut of a lyric
    # video to black (2026-12-19); b runs on past c's start, so that cut is a real blend.
    hint = crossfade_gap_hint(_CLIPS % "3")
    assert hint is not None and "(#b starts as the one before it ends)" in hint
    assert "JBFX.slides" in hint
    # Text lines meeting end to end are ordinary; overlapping pictures need no hint.
    assert crossfade_gap_hint(_CLIPS.replace('data-start="3"', 'data-start="2.6"') % "3.4") is None
    # A page that fades nothing in from 0 cuts hard on purpose.
    assert crossfade_gap_hint((_CLIPS % "3").replace("opacity:0", "opacity:0.5")) is None
    assert crossfade_gap_hint("<div class='clip' data-start='x'><img></div>") is None
    # A self-closing or stray end tag inside a clip does not lose the clip.
    odd = (_CLIPS % "3").replace('<div class="f">', '<div class="f"><br/></b>')
    assert crossfade_gap_hint(odd) == hint


# --- a builder's videos (BUILDER_AGENTS_PLAN B4c) ---------------------------------------------

JERV_CHAT = uuid.UUID("0f0f0f0f-0000-4000-8000-00000000000f")


def _builder_ctx(rig: Rig, tree: Any) -> ToolContext:
    from dataclasses import replace
    from types import SimpleNamespace

    link = SimpleNamespace(chat=str(JERV_CHAT), child_id="c1", role="builder")
    return replace(rig.ctx(), depth=1, tree=tree, helper=link, agent_tools=frozenset({"pad_read"}))


async def test_a_builders_videos_render_one_at_a_time_count_three_and_notify_no_one(
    recipe_calls: list,
) -> None:
    from jbrain.agent.renderqueue import BUILDER_RENDERS, VIDEO_COST
    from jbrain.agent.tree import TreeState

    rig = _rig()
    tree = TreeState()
    ctx = _builder_ctx(rig, tree)
    made = 0
    while (made + 1) * VIDEO_COST <= BUILDER_RENDERS:
        running = [{"state": "running", "done": 30, "total": 900}] * 50
        rig.sidecar.scripts.append([*running, {"state": "done", "done": 900, "total": 900}])
        out = await rig.tools["make_video"]({"recipe": "slideshow"}, ctx)
        assert isinstance(out, ToolOutput) and out.result_brief == "rendering"
        assert "notified then" not in out and "notifies no one" in out
        video_id = list(rig.videos.rows)[-1]
        live = rig.service.live(video_id)
        assert live is not None and live["notify"] is False
        # One crew video at a time: the box's two video slots are not the crew's to hold.
        busy = await rig.tools["make_video"]({"recipe": "slideshow"}, ctx)
        assert isinstance(busy, str) and "one video at a time" in busy
        assert await rig.service.wait(video_id, 5.0)
        made += 1
    assert tree.crew_renders == made * VIDEO_COST
    refused = await rig.tools["make_video"]({"recipe": "slideshow"}, ctx)
    assert isinstance(refused, str) and refused.startswith("Nothing was rendered")
    assert len(rig.videos.rows) == made
    await rig.service.close()


async def test_a_builders_recipe_page_goes_on_the_desk(recipe_calls: list) -> None:
    from jbrain.agent.tree import TreeState

    rig = _rig()
    out = await rig.tools["check_video"](
        {"recipe": "slideshow", "aspect": "square"}, _builder_ctx(rig, TreeState())
    )
    name = "desk/recipe-slideshow.html"
    assert rig.pad.files[JERV_CHAT][name] == PAGE and f"pad_edit {name}" in out
