"""Migration 0428 against real Postgres: the Minecraft bot's time-lapse media is owner-only
(CLAUDE.md rule 3), goes with its run, shares a blob between identical frames without losing
it on one row's delete, keeps a few stills once the video is made, and the sweep keeps the
newest goals' only."""

import hashlib
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import media
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.minecraft import timelapse
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, SessionContext(principal_kind="owner")) as s:
        await s.execute(text("DELETE FROM app.bot_media"))
    yield made
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _run(maker: async_sessionmaker, owner: SessionContext) -> str:
    info = await AgentSessionRepo(maker).create(owner, domain_scopes=[], title="Bot goal: wood")
    return await AgentRunLog(maker).start(owner, session_id=info.id, prompt_version="v")


def _jpeg(shade: int) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (shade, shade, shade)).save(buf, "JPEG")
    return buf.getvalue()


async def test_media_is_owner_only_and_goes_with_its_run(
    maker: async_sessionmaker, tmp_path: Path
) -> None:
    owner = await _owner(maker)
    blobs = FsBlobStore(tmp_path)
    store = timelapse.Media(maker, blobs)
    run = await _run(maker, owner)
    await store.add(owner, run, "frame", 0, _jpeg(10))
    assert [m["n"] for m in await store.listing(owner, run)] == [0]
    assert await store.listing(NON_OWNER, run) == []
    assert await store.get(NON_OWNER, run, "frame", 0) is None
    with pytest.raises(Exception):  # noqa: B017 — RLS refuses the insert
        await store.add(NON_OWNER, run, "frame", 1, _jpeg(20))
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "INSERT INTO app.bot_media (run_id, kind, n, sha256, bytes)"
                    " VALUES (CAST(:r AS uuid), 'frame', 5, 'not-a-digest', 1)"
                ),
                {"r": run},
            )
    # Nor can a non-owner delete it: the row and its blob stay.
    assert await store.delete_run(NON_OWNER, run) == 0
    assert await store.get(owner, run, "frame", 0) == _jpeg(10)
    sha = hashlib.sha256(_jpeg(10)).hexdigest()
    async with scoped_session(maker, owner) as s:
        await s.execute(text("DELETE FROM app.runs WHERE id = CAST(:r AS uuid)"), {"r": run})
    assert await store.listing(owner, run) == []
    # The rows went with the run; the file is collected once it is old enough to be sure.
    assert await store.collect_orphans(owner) == 0 and await blobs.exists(sha)
    later = time.time() + timelapse.ORPHAN_AGE_S + 60
    # A non-owner sees no rows, so it may not judge any file garbage.
    with pytest.raises(PermissionError):
        await store.collect_orphans(NON_OWNER, now=later)
    with pytest.raises(PermissionError):
        await store.sweep(NON_OWNER)
    assert await blobs.exists(sha)
    assert await store.collect_orphans(owner, now=later) == 1
    assert not await blobs.exists(sha)


async def test_identical_frames_share_a_blob_until_the_last_row_goes(
    maker: async_sessionmaker, tmp_path: Path
) -> None:
    owner = await _owner(maker)
    blobs = FsBlobStore(tmp_path)
    store = timelapse.Media(maker, blobs)
    a, b = await _run(maker, owner), await _run(maker, owner)
    same = _jpeg(30)
    await store.add(owner, a, "frame", 0, same)
    await store.add(owner, b, "frame", 0, same)
    await store.add(owner, a, "frame", 0, _jpeg(99))  # the same slot again: kept as it was
    assert await store.get(owner, a, "frame", 0) == same
    assert await store.delete_run(owner, a) == 1
    assert await store.get(owner, b, "frame", 0) == same
    assert await store.delete_run(owner, b) == 1
    assert not await blobs.exists(hashlib.sha256(same).hexdigest())


@pytest.mark.skipif(not media.ffmpeg_available(), reason="needs ffmpeg")
async def test_a_stitched_goal_keeps_its_video_and_a_few_stills(
    maker: async_sessionmaker, tmp_path: Path
) -> None:
    owner = await _owner(maker)
    store = timelapse.Media(maker, FsBlobStore(tmp_path))
    run = await _run(maker, owner)
    for n in range(20):
        await store.add(owner, run, "frame", n, _jpeg(n * 10))
    assert await store.stitch(owner, run)
    video = await store.get(owner, run, "video", 0)
    assert video is not None and video[4:8] == b"ftyp"
    frames = [m["n"] for m in await store.listing(owner, run) if m["kind"] == "frame"]
    assert len(frames) == timelapse.STILLS_KEPT and frames[0] == 0 and frames[-1] == 19


async def test_the_sweep_keeps_the_newest_goals_under_the_cap(
    maker: async_sessionmaker, tmp_path: Path
) -> None:
    owner = await _owner(maker)
    store = timelapse.Media(maker, FsBlobStore(tmp_path))
    runs = []
    for i in range(4):
        run = await _run(maker, owner)
        await store.add(owner, run, "frame", 0, _jpeg(i * 40 + 1))
        runs.append(run)
    assert await store.sweep(owner, runs_kept=3) == 1
    assert await store.listing(owner, runs[0]) == []
    size = (await store.listing(owner, runs[3]))[0]["bytes"]
    assert await store.sweep(owner, runs_kept=3, bytes_kept=size) == 2
    assert [bool(await store.listing(owner, r)) for r in runs] == [False, False, False, True]
