"""The /api/cards surface end to end against real Postgres, with the scan itself stubbed:
upload, a stack and its queued job, the job's save, the owner's answers, the showcase page at
a JShare link that keeps its address when rebuilt and 404s when taken down, and a delete
that frees the stack's bytes (docs/plans/CARD_VALUES_PLAN.md W2-W3)."""

import hashlib
import io
import zipfile
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import queue
from jbrain.api import cards as cards_api
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.cards import job as card_job
from jbrain.cards.catalog import Lookup
from jbrain.cards.job import CARD_SCAN_KIND, CardScanJob
from jbrain.cards.pipeline import ScanResult, SourceKind
from jbrain.cards.repo import CardStackRepo
from jbrain.cards.trace import ScanTrace
from jbrain.cards.uploads import sweep_uploads
from jbrain.config import Settings
from jbrain.db.session import scoped_session
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.main import create_app
from jbrain.models.video import GeneratedVideo, GeneratedVideoRepo
from jbrain.storage import FsBlobStore
from jbrain.video.render import VideoBusyError
from jbrain.worker import resolve_exec_context
from tests.conftest import docker_available
from tests.integration.test_card_stacks_rls import match, scanned
from tests.integration.test_rls import OWNER, database_url, scoped_owner  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

CLIP = b"\x00\x00\x00\x18ftypmp42" + b"\x01" * 2048


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _jpeg(color: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (63, 88), color).save(buf, format="JPEG")
    return buf.getvalue()


class _StubbedScan(CardScanJob):
    """The real job around a canned scan: what was found is the pipeline's own tests' job."""

    def __init__(self, *args: object, result: ScanResult, **kw: object) -> None:
        super().__init__(*args, **kw)  # pyright: ignore[reportArgumentType]
        self.result = result
        self.kinds: list[str] = []
        self.seen: list[list[tuple[SourceKind, bytes | Path]]] = []

    async def _scan(
        self, sources: list[tuple[SourceKind, bytes | Path]], trace: ScanTrace, known: object = None
    ) -> ScanResult:
        self.kinds.extend(kind for kind, _ in sources)
        self.seen.append(sources)
        # The clip by its stored file, never read into the worker's memory.
        for kind, source in sources:
            if kind == "video":
                assert isinstance(source, Path) and source.read_bytes() == CLIP  # noqa: ASYNC240
        async with trace.step("read", "Reading still 1 of 2") as step:
            step.think("a Gyarados, held still")
        return self.result


def _result(*, red: bytes, blue: bytes) -> ScanResult:
    ask = Lookup(
        None,
        (match("a-1", "Mewtwo ex", 3.0), match("b-2", "Mewtwo ex", 9.0)),
        "more than one printing fits what was read",
    )
    cards = [
        scanned("Gyarados", Lookup(match("base1-6", "Gyarados", 50.0)), condition="LP", crop=red),
        scanned("Mewtwo ex", ask, crop=blue),
    ]
    return ScanResult(cards=cards, frames=120, stills=2, reads=2)


async def _run_scans(maker: async_sessionmaker, tmp_path: Path, result: ScanResult) -> None:
    """Every queued scan, the way the worker would run it: under the job's own scope."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = (
            await s.execute(
                text(
                    "UPDATE app.jobs SET status = 'done' WHERE kind = :kind"
                    " AND status = 'queued' RETURNING id, payload, principal_id, domain_code"
                ),
                {"kind": CARD_SCAN_KIND},
            )
        ).all()
    assert rows, "a scan was queued"
    job = _StubbedScan(
        maker,
        FsBlobStore(tmp_path),
        LlmRouter({"local": FakeLlmClient([])}, {}),
        result=result,
    )
    for row in rows:
        ctx = resolve_exec_context(
            queue.Job(
                id=str(row.id),
                kind=CARD_SCAN_KIND,
                payload=row.payload,
                attempts=0,
                max_attempts=1,
                principal_id=str(row.principal_id),
                domain_code=row.domain_code,
            )
        )
        assert ctx.owner_scoped and tuple(ctx.domain_scopes) == ("general",)
        await job.run(row.payload, ctx)
    assert job.kinds == ["video"] * len(rows)


async def test_scan_answer_share_and_delete(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    blobs = FsBlobStore(tmp_path)
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code == 204

        refused = client.post(
            "/api/cards/uploads", params={"media_type": "text/plain"}, content=b"hi"
        )
        assert refused.status_code == 415
        up = client.post("/api/cards/uploads", params={"media_type": "video/mp4"}, content=CLIP)
        assert up.status_code == 201, up.text
        clip = up.json()
        assert clip["size_bytes"] == len(CLIP)

        missing = {"uploads": [{"sha256": "f" * 64, "media_type": "video/mp4"}]}
        assert client.post("/api/cards/stacks", json=missing).status_code == 409
        mixed = {
            "uploads": [
                {"sha256": clip["sha256"], "media_type": "video/mp4"},
                {"sha256": clip["sha256"], "media_type": "image/jpeg"},
            ]
        }
        assert client.post("/api/cards/stacks", json=mixed).status_code == 422

        made = client.post(
            "/api/cards/stacks",
            json={"uploads": [{"sha256": clip["sha256"], "media_type": "video/mp4"}]},
        )
        assert made.status_code == 201, made.text
        stack = made.json()
        assert (stack["status"], stack["title"], stack["source_kind"]) == (
            "scanning",
            "New stack",
            "video",
        )
        sid = stack["id"]

        # Its scan is queued, so a second one is refused.
        assert client.post(f"/api/cards/stacks/{sid}/scan").status_code == 409
        red, blue = _jpeg("red"), _jpeg("blue")
        await _run_scans(maker, tmp_path, _result(red=red, blue=blue))

        got = client.get(f"/api/cards/stacks/{sid}").json()
        assert got["status"] == "ready" and (got["frames"], got["stills"]) == (120, 2)
        assert got["card_count"] == 2 and got["open_questions"] == 1
        assert got["total_value"] == 40.0
        gyarados, mewtwo = got["cards"]
        assert gyarados["name"] == "Gyarados" and gyarados["value"] == 40.0
        assert gyarados["match"]["price"]["currency"] == "USD"
        assert mewtwo["question"] == "more than one printing fits what was read"
        assert [c["catalog_id"] for c in mewtwo["candidates"]] == ["a-1", "b-2"]
        # Its working stays on it: the step and its thinking, then the last word.
        read, done = got["trace"]
        assert read["title"] == "Reading still 1 of 2" and read["state"] == "done"
        assert read["reasoning"] == "a Gyarados, held still"
        assert done["kind"] == "done" and done["title"] == "Done: 2 cards, 1 priced, $40.00 in all."
        # The list leaves the working out.
        listed = client.get("/api/cards/stacks").json()
        assert all(s["trace"] == [] for s in listed)

        crop = client.get(f"/api/cards/stacks/{sid}/crops/{gyarados['crop_sha256']}")
        assert crop.status_code == 200 and crop.content == red
        # Only a picture of this stack's own cards, never any blob by its digest.
        foreign = client.get(f"/api/cards/stacks/{sid}/crops/{clip['sha256']}")
        assert foreign.status_code == 404
        assert client.get("/api/cards/stacks/not-a-uuid").status_code == 404

        card_url = f"/api/cards/stacks/{sid}/cards/{mewtwo['id']}"
        assert client.patch(card_url, json={"catalog_id": "zzz"}).status_code == 422
        both = client.patch(card_url, json={"catalog_id": "b-2", "none_of_these": True})
        assert both.status_code == 422
        picked = client.patch(card_url, json={"catalog_id": "b-2"})
        assert picked.status_code == 200, picked.text
        assert picked.json()["match"]["catalog_id"] == "b-2" and picked.json()["question"] == ""

        renamed = client.patch(f"/api/cards/stacks/{sid}", json={"title": "Holiday stack"})
        assert renamed.json()["title"] == "Holiday stack"

        shared = client.post(f"/api/cards/stacks/{sid}/share")
        assert shared.status_code == 200, shared.text
        url = shared.json()["share_url"]
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        page = client.get(f"/s/{slug}/")
        assert page.status_code == 200, (url, page.text)
        assert "Holiday stack" in page.text and "Gyarados" in page.text and "$49.00" in page.text
        first_page = await _page_sha(maker, sid)
        assert zipfile.ZipFile(io.BytesIO(await blobs.get(first_page))).namelist()

        # A rebuilt page keeps its address and frees the old page's bytes.
        client.patch(card_url, json={"condition": "HP"})
        again = client.post(f"/api/cards/stacks/{sid}/share").json()
        assert again["share_url"] == url
        assert await _page_sha(maker, sid) != first_page
        assert not await blobs.exists(first_page)
        listed = client.get("/api/cards/stacks").json()
        assert [s["share_url"] for s in listed if s["id"] == sid] == [url]

        down = client.delete(f"/api/cards/stacks/{sid}/share")
        assert down.status_code == 200 and down.json()["share_url"] is None
        assert client.get(f"/s/{slug}/").status_code == 404

        assert client.post(f"/api/cards/stacks/{sid}/scan").json()["status"] == "scanning"
        assert client.post(f"/api/cards/stacks/{sid}/scan").status_code == 409
        assert client.post(f"/api/cards/stacks/{sid}/share").status_code == 409
        # The job failed: right away the stack is still refused (a double tap's job may not be
        # committed yet), and once it has sat it is taken over, not stuck for good.
        await _drop_queued_scans(maker)
        assert client.post(f"/api/cards/stacks/{sid}/scan").status_code == 409
        await _age(maker, sid)
        retaken = client.post(f"/api/cards/stacks/{sid}/scan")
        assert retaken.status_code == 200 and retaken.json()["status"] == "scanning"
        await _run_scans(maker, tmp_path, _result(red=_jpeg("green"), blue=blue))
        # The rescan's own picture replaced the red one, which nothing else holds.
        assert not await blobs.exists(gyarados["crop_sha256"])
        assert await blobs.exists(mewtwo["crop_sha256"])

        reshared = client.post(f"/api/cards/stacks/{sid}/share").json()["share_url"]
        assert reshared != url
        reslug = reshared.rstrip("/").rsplit("/", 1)[-1]
        assert client.delete(f"/api/cards/stacks/{sid}").status_code == 204
        assert client.get(f"/api/cards/stacks/{sid}").status_code == 404
        assert client.get(f"/s/{reslug}/").status_code == 404
        # The clip's upload row holds it until the day-later sweep frees it.
        assert await blobs.exists(clip["sha256"])
        freed = await sweep_uploads(maker, OWNER, blobs, older_than=timedelta(0))
        assert clip["sha256"] in freed and not await blobs.exists(clip["sha256"])
        assert not await blobs.exists(mewtwo["crop_sha256"])


async def _drop_queued_scans(maker: async_sessionmaker) -> None:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text("UPDATE app.jobs SET status = 'failed' WHERE kind = :k AND status = 'queued'"),
            {"k": CARD_SCAN_KIND},
        )


async def _age(maker: async_sessionmaker, stack_id: str) -> None:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text(
                "UPDATE app.card_stacks SET updated_at = now() - interval '5 minutes'"
                " WHERE id = cast(:id AS uuid)"
            ),
            {"id": stack_id},
        )


async def _page_sha(maker: async_sessionmaker, stack_id: str) -> str:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        return (
            await s.execute(
                text(
                    "SELECT i.blob_sha256 FROM app.card_stacks c JOIN app.jshare_items i"
                    " ON i.id = c.share_item_id WHERE c.id = cast(:id AS uuid)"
                ),
                {"id": stack_id},
            )
        ).scalar_one()


class _BrokenScan(CardScanJob):
    def __init__(self, *args: object, error: Exception) -> None:
        super().__init__(*args)  # pyright: ignore[reportArgumentType]
        self.error = error

    async def _scan(
        self, sources: list[tuple[SourceKind, bytes | Path]], trace: ScanTrace, known: object = None
    ) -> ScanResult:
        async with trace.step("frames", "Pulling the held, sharp frames from the clip"):
            raise self.error


async def test_a_failed_scan_says_why_and_a_deleted_stack_is_skipped(
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    blobs = FsBlobStore(tmp_path)
    sha = await blobs.put(CLIP)
    repo = CardStackRepo(maker)
    stack = await repo.create(OWNER, title="t", source_kind="video", source_sha256s=[sha])
    router = LlmRouter({"local": FakeLlmClient([])}, {})
    ctx = scoped_owner("general")

    await _BrokenScan(maker, blobs, router, error=RuntimeError("ffmpeg could not read it")).run(
        {"stack_id": stack.id}, ctx
    )
    failed = await repo.get(OWNER, stack.id)
    assert failed is not None and failed.status == "failed"
    assert failed.error == "ffmpeg could not read it"
    # The trace shows where it stopped and why.
    frames, stopped = failed.trace
    assert frames["state"] == "failed" and frames["detail"] == "ffmpeg could not read it"
    assert stopped["kind"] == "stopped" and stopped["detail"] == "ffmpeg could not read it"
    # A new scan starts with a clean slate.
    restarted = await repo.start_scan(OWNER, stack.id)
    assert restarted is not None
    fresh = await repo.get(OWNER, stack.id)
    assert fresh is not None and fresh.trace == ()
    await repo.set_trace(OWNER, stack.id, [{"kind": "read", "title": "Reading photo 1 of 1"}])
    live = await repo.get(OWNER, stack.id)
    assert live is not None and live.trace[0]["title"] == "Reading photo 1 of 1"
    # Taken over: the old scan's writes no longer land on the new one.
    old_scan = live.scan_id
    await _age(maker, stack.id)
    taken = await repo.start_scan(OWNER, stack.id, take_over=True)
    assert taken is not None and taken.scan_id != old_scan
    await repo.set_trace(OWNER, stack.id, [{"kind": "read", "title": "stale"}], old_scan)
    assert await repo.save_scan(OWNER, stack.id, [], frames=1, stills=1, scan_id=old_scan) is None
    await repo.fail_scan(OWNER, stack.id, "stale", scan_id=old_scan)
    held = await repo.get(OWNER, stack.id)
    assert held is not None and held.status == "scanning" and held.trace == ()

    await _BrokenScan(maker, blobs, router, error=OSError("disk")).run({"stack_id": stack.id}, ctx)
    again = await repo.get(OWNER, stack.id)
    assert again is not None and again.error == "the scan stopped (OSError)"

    # Every still read and every read failed: the model is down, not the table empty.
    dead = ScanResult(frames=50, stills=3, reads=0, failed_reads=3)
    stub = _StubbedScan(maker, blobs, router, result=dead)
    await stub.run({"stack_id": stack.id}, ctx)
    down = await repo.get(OWNER, stack.id)
    assert down is not None and down.error == "the vision model did not answer"

    # A save Postgres refuses (an HP no int4 holds) fails the stack and stores no pictures.
    hostile = scanned("Gyarados", Lookup(None), crop=_jpeg("purple"))
    hostile = replace(hostile, read=replace(hostile.read, hp=2**40))
    crop_sha = hashlib.sha256(hostile.crop_jpeg or b"").hexdigest()
    await _StubbedScan(
        maker, blobs, router, result=ScanResult(cards=[hostile], stills=1, reads=1)
    ).run({"stack_id": stack.id}, ctx)
    refused = await repo.get(OWNER, stack.id)
    assert refused is not None and refused.status == "failed" and refused.cards == ()
    assert not await blobs.exists(crop_sha)

    await repo.delete(OWNER, stack.id)
    gone = _StubbedScan(maker, blobs, router, result=ScanResult())
    await gone.run({"stack_id": stack.id}, ctx)
    assert gone.kinds == []


async def test_a_photo_over_the_cap_fails_the_scan_before_it_is_read(
    maker: async_sessionmaker,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The cap is checked at upload by the declared type; a stack naming a clip's digest as a
    # photo still never gets it read whole into the worker.
    monkeypatch.setattr(card_job, "MAX_PHOTO_BYTES", len(CLIP) - 1)
    blobs = FsBlobStore(tmp_path)
    sha = await blobs.put(CLIP)
    repo = CardStackRepo(maker)
    stack = await repo.create(OWNER, title="t", source_kind="photos", source_sha256s=[sha])
    router = LlmRouter({"local": FakeLlmClient([])}, {})
    job = _StubbedScan(maker, blobs, router, result=ScanResult())
    await job.run({"stack_id": stack.id}, scoped_owner("general"))
    failed = await repo.get(OWNER, stack.id)
    assert failed is not None and failed.error == "a photo is larger than 50 MB"
    assert job.kinds == []


class _FakeRenders:
    """The box's video renderer, with the render itself left out: a real `rendering` row in
    the reel's chat, the page and manifest it was handed kept for the test to read."""

    enabled = True

    def __init__(self, maker: async_sessionmaker) -> None:
        self.maker = maker
        self.calls: list[dict[str, object]] = []
        self.busy = False

    async def start_render(self, ctx: object, **kw: object) -> GeneratedVideo:
        if self.busy:
            raise VideoBusyError("full")
        self.calls.append(kw)
        async with scoped_session(self.maker, ctx) as s:  # pyright: ignore[reportArgumentType]
            return await GeneratedVideoRepo().insert(
                s,
                html_sha256="0" * 64,
                width=int(kw["width"]),  # pyright: ignore[reportArgumentType]
                height=int(kw["height"]),  # pyright: ignore[reportArgumentType]
                fps=30,
                quality=str(kw["quality"]),
                agent_session_id=kw["agent_session_id"],  # pyright: ignore[reportArgumentType]
                manifest_id=kw["manifest_id"],  # pyright: ignore[reportArgumentType]
                title=str(kw["title"]),
                recipe="slideshow",
            )


async def test_make_reel_renders_a_countdown_and_the_share_page_carries_it(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    blobs = FsBlobStore(tmp_path)
    said: list[list[str]] = []

    async def speak(lines: list[str]) -> list[dict[str, object]]:
        said.append(lines)
        return [
            {"sha256": await blobs.put(t.encode()), "text": t, "duration_s": 2.0} for t in lines
        ]

    app.dependency_overrides[cards_api.reel_speaker] = lambda: speak
    with TestClient(app) as client:
        assert client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        up = client.post("/api/cards/uploads", params={"media_type": "video/mp4"}, content=CLIP)
        made = client.post(
            "/api/cards/stacks",
            json={"uploads": [{"sha256": up.json()["sha256"], "media_type": "video/mp4"}]},
        )
        sid = made.json()["id"]
        real = app.state.video_render
        # Not before the scan has finished, and not on a box that cannot render.
        assert client.post(f"/api/cards/stacks/{sid}/reel").status_code == 409
        await _run_scans(maker, tmp_path, _result(red=_jpeg("red"), blue=_jpeg("blue")))
        app.state.video_render = type("Off", (), {"enabled": False})()
        off = client.post(f"/api/cards/stacks/{sid}/reel")
        assert off.status_code == 409 and "off" in off.json()["detail"]

        renders = _FakeRenders(maker)
        app.state.video_render = renders
        try:
            await _reel_flow(client, maker, blobs, sid, renders, said)
        finally:
            app.state.video_render = real


async def _reel_flow(
    client: TestClient,
    maker: async_sessionmaker,
    blobs: FsBlobStore,
    sid: str,
    renders: _FakeRenders,
    said: list[list[str]],
) -> None:
    # One Make reel per stack at a time.
    cards_api._REELS_STARTING.add(sid)
    try:
        twice = client.post(f"/api/cards/stacks/{sid}/reel")
        assert twice.status_code == 409 and "already starting" in twice.json()["detail"]
    finally:
        cards_api._REELS_STARTING.discard(sid)

    # A crop that is no longer a picture is said plainly, not a server error.
    crop = Path(blobs.path_for(hashlib.sha256(_jpeg("red")).hexdigest()))
    good = crop.read_bytes()  # noqa: ASYNC240
    crop.write_bytes(b"not a picture")  # noqa: ASYNC240
    try:
        unreadable = client.post(f"/api/cards/stacks/{sid}/reel")
        assert unreadable.status_code == 409 and "could not be read" in unreadable.json()["detail"]
    finally:
        crop.write_bytes(good)  # noqa: ASYNC240

    # A full render queue refuses the reel but keeps its chat, so the retry makes no other.
    renders.busy = True
    full = client.post(f"/api/cards/stacks/{sid}/reel")
    assert full.status_code == 409 and "busy" in full.json()["detail"]
    async with scoped_session(maker, OWNER) as s:
        kept = (
            await s.execute(
                text("SELECT reel_session_id FROM app.card_stacks WHERE id = cast(:id AS uuid)"),
                {"id": sid},
            )
        ).scalar_one()
    assert kept is not None
    renders.busy = False
    reel = client.post(f"/api/cards/stacks/{sid}/reel")
    assert reel.status_code == 200, reel.text
    video_id = reel.json()["reel_video_id"]
    assert video_id
    # The one priced card, said and shown; the unpriced Mewtwo is left out.
    assert said[-1] == ["The best of 2 cards. Gyarados, about 40 dollars."]
    (call,) = renders.calls
    assert (call["width"], call["height"], call["quality"]) == (1080, 1920, "standard")
    assert "#1 · Gyarados · $40.00" in str(call["html"])
    chat = str(call["agent_session_id"])
    assert chat == str(kept)
    async with scoped_session(maker, OWNER) as s:
        title, origin, note = (
            await s.execute(
                text(
                    "SELECT a.title, a.origin, t.content FROM app.agent_sessions a"
                    " JOIN app.agent_turns t ON t.session_id = a.id"
                    " WHERE a.id = cast(:id AS uuid)"
                ),
                {"id": chat},
            )
        ).one()
    assert (title, origin) == ("Card reel: Gyarados and 1 more", "pwa")
    assert "narrated" in note and "add music" in note

    # One reel at a time.
    busy = client.post(f"/api/cards/stacks/{sid}/reel")
    assert busy.status_code == 409 and "still rendering" in busy.json()["detail"]

    mp4 = b"\x00\x00\x00\x18ftypisom" + b"\x02" * 512
    sha = await blobs.put(mp4)
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "UPDATE app.generated_videos SET status = 'ready', blob_sha256 = :sha"
                " WHERE id = cast(:id AS uuid)"
            ),
            {"sha": sha, "id": video_id},
        )
    shared = client.post(f"/api/cards/stacks/{sid}/share")
    assert shared.status_code == 200, shared.text
    with zipfile.ZipFile(io.BytesIO(await blobs.get(await _page_sha(maker, sid)))) as zf:
        assert zf.read("reel.mp4") == mp4
        assert b'src="reel.mp4"' in zf.read("index.html")
    assert shared.json()["shared_reel_video_id"] == video_id
    # The reel plays on a phone: its page answers byte ranges.
    slug = shared.json()["share_url"].rstrip("/").rsplit("/", 1)[-1]
    part = client.get(f"/s/{slug}/reel.mp4", headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == mp4[:4]

    # A second reel lands in the same chat, and the stack points at it.
    again = client.post(f"/api/cards/stacks/{sid}/reel")
    assert again.status_code == 200, again.text
    assert again.json()["reel_video_id"] != video_id
    assert str(renders.calls[1]["agent_session_id"]) == chat
    # The page still carries the first reel until it is updated.
    assert again.json()["shared_reel_video_id"] == video_id
