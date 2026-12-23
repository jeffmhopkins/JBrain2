"""Migrations 0309, 0310 and 0314 against real Postgres: `generated_videos`, `video_assets` and
`video_drafts` are owner-only (the mandatory RLS isolation test for each, rule 3), their grants
hold (only a video's render outcome and title, and a draft's page and round, take an UPDATE),
the repos round-trip, a video's full-quality original is an outcome column kept whole and owner
only, a chat's deletion takes its assets and drafts but leaves its videos, and
`blob_referenced` finds a digest held only inside a manifest or as a video's original."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.blob_refs import blob_referenced
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.video import GeneratedVideoRepo, VideoAssetsRepo, VideoDraftRepo
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
PICTURE_SHA = "7" * 64
AUDIO_DATA_SHA = "8" * 64


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    m = async_sessionmaker(engine, expire_on_commit=False)
    await service.rotate_owner_key(SqlAuthRepo(m))
    yield m
    async with scoped_session(m, SessionContext(principal_kind="owner")) as s:
        for table in ("generated_videos", "video_drafts", "video_assets"):
            await s.execute(text(f"DELETE FROM app.{table}"))
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as s:
        pid = (
            await s.execute(
                text("SELECT id FROM app.principals WHERE kind = 'owner' AND revoked_at IS NULL")
            )
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(maker: async_sessionmaker, owner: SessionContext) -> Any:
    async with scoped_session(maker, owner) as s:
        return (
            await s.execute(
                text(
                    "INSERT INTO app.agent_sessions (id, principal_id, domain_scopes)"
                    " VALUES (gen_random_uuid(), CAST(:pid AS uuid), ARRAY['general'])"
                    " RETURNING id"
                ),
                {"pid": owner.principal_id},
            )
        ).scalar()


def _manifest() -> dict[str, Any]:
    return {
        "pictures": [{"name": "p1.jpg", "sha256": PICTURE_SHA, "media_type": "image/jpeg"}],
        "clips": [],
        "track": {"name": "t.mp3", "sha256": "9" * 64, "audio_data_sha256": AUDIO_DATA_SHA},
        "narration": [],
    }


async def _video(maker: async_sessionmaker, owner: SessionContext, chat: Any) -> str:
    async with scoped_session(maker, owner) as s:
        row = await GeneratedVideoRepo().insert(
            s,
            html_sha256="a" * 64,
            width=1280,
            height=720,
            fps=30,
            quality="draft",
            agent_session_id=chat,
            title="Beach day",
        )
        return str(row.id)


async def test_a_video_round_trips_and_takes_its_render_outcome(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    video_id = await _video(maker, owner, chat)
    repo = GeneratedVideoRepo()
    async with scoped_session(maker, owner) as s:
        got = await repo.get(s, video_id)
        assert got is not None and (got.status, got.progress, got.quality) == (
            "rendering",
            0.0,
            "draft",
        )
        assert [str(r.id) for r in await repo.rendering(s)] == [video_id]
        done = await repo.update_outcome(
            s,
            video_id,
            status="ready",
            blob_sha256="b" * 64,
            poster_sha256="c" * 64,
            size_bytes=1234,
            duration_s=3.0,
            progress=1.0,
            title="Renamed",
        )
        assert done is not None and (done.status, done.size_bytes, done.title) == (
            "ready",
            1234,
            "Renamed",
        )
        assert await repo.holds_blob(s, "b" * 64)
        assert await repo.rendering(s) == []
        assert [str(r.id) for r in await repo.recent(s, limit=5)] == [video_id]


async def test_a_stop_fails_only_a_video_still_rendering(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    rendering, finished = await _video(maker, owner, chat), await _video(maker, owner, chat)
    repo = GeneratedVideoRepo()
    at = datetime.now(UTC)
    async with scoped_session(maker, owner) as s:
        await repo.update_outcome(s, finished, status="ready", blob_sha256="b" * 64)
        assert await repo.rendering_for_update(s, uuid.UUID(finished)) is None
        locked = await repo.rendering_for_update(s, uuid.UUID(rendering))
        assert locked is not None and str(locked.id) == rendering
    async with scoped_session(maker, owner) as s:
        assert await repo.fail_rendering(s, uuid.UUID(rendering), error="stopped", at=at)
        assert not await repo.fail_rendering(s, uuid.UUID(finished), error="stopped", at=at)
        stopped, kept = await repo.get(s, rendering), await repo.get(s, finished)
        assert stopped is not None and (stopped.status, stopped.error) == ("failed", "stopped")
        assert stopped.finished_at is not None
        assert kept is not None and (kept.status, kept.error) == ("ready", None)
    async with scoped_session(maker, NON_OWNER) as s:
        assert not await repo.fail_rendering(s, uuid.UUID(rendering), error="x", at=at)


async def test_what_a_video_was_asked_for_refuses_an_update(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    video_id = await _video(maker, owner, await _chat(maker, owner))
    for column, value in (("html_sha256", "'x'"), ("quality", "'standard'"), ("width", "1")):
        with pytest.raises(ProgrammingError):
            async with scoped_session(maker, owner) as s:
                await s.execute(
                    text(
                        f"UPDATE app.generated_videos SET {column} = {value}"
                        " WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": video_id},
                )


async def test_a_ready_video_needs_its_blob(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    video_id = await _video(maker, owner, await _chat(maker, owner))
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, owner) as s:
            await GeneratedVideoRepo().update_outcome(s, video_id, status="ready")


async def test_a_non_owner_sees_no_videos_and_cannot_write_one(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    video_id = await _video(maker, owner, await _chat(maker, owner))
    repo = GeneratedVideoRepo()
    async with scoped_session(maker, NON_OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.generated_videos"))).scalar() == 0
        assert await repo.get(s, video_id) is None
        assert await repo.update_outcome(s, video_id, status="failed") is None
        assert await repo.delete(s, video_id) is False
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as s:
            await repo.insert(s, html_sha256="a" * 64, width=1, height=1, fps=1, quality="draft")
    async with scoped_session(maker, owner) as s:
        row = await repo.get(s, video_id)
        assert row is not None and row.status == "rendering"
        assert await repo.delete(s, video_id) is True


async def test_assets_are_owner_only_and_the_newest_is_current(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = VideoAssetsRepo()
    async with scoped_session(maker, owner) as s:
        await repo.save(s, chat, {"pictures": []})
        newer = await repo.save(s, chat, _manifest())
    async with scoped_session(maker, owner) as s:
        latest = await repo.latest(s, chat)
        assert latest is not None and latest.id == newer.id
        assert latest.manifest["pictures"][0]["sha256"] == PICTURE_SHA
    async with scoped_session(maker, NON_OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.video_assets"))).scalar() == 0
        assert await repo.get(s, newer.id) is None
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as s:
            await repo.save(s, chat, {})
    # A manifest is immutable: a new one is a new row.
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as s:
            await s.execute(text("UPDATE app.video_assets SET manifest = '{}'::jsonb"))


async def test_drafts_are_owner_only_and_count_their_rounds(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = VideoDraftRepo()
    async with scoped_session(maker, owner) as s:
        draft = await repo.create(s, agent_session_id=chat, html_sha256="a" * 64)
        assert draft.rounds == 0
        revised = await repo.revise(s, draft.id, agent_session_id=chat, html_sha256="b" * 64)
        revised = await repo.revise(s, draft.id, agent_session_id=chat, html_sha256="c" * 64)
        assert revised is not None and (revised.rounds, revised.html_sha256) == (2, "c" * 64)
        assert await repo.get(s, draft.id, agent_session_id=chat) is not None
    other_chat = await _chat(maker, owner)
    async with scoped_session(maker, owner) as s:
        assert await repo.get(s, draft.id, agent_session_id=other_chat) is None
        # Another chat's revision matches nothing in SQL: no round counted, no row handed back.
        theirs = await repo.revise(s, draft.id, agent_session_id=other_chat, html_sha256="e" * 64)
        assert theirs is None
        mine = await repo.get(s, draft.id, agent_session_id=chat)
        assert mine is not None and (mine.rounds, mine.html_sha256) == (2, "c" * 64)
    async with scoped_session(maker, NON_OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.video_drafts"))).scalar() == 0
        assert await repo.revise(s, draft.id, agent_session_id=chat, html_sha256="d" * 64) is None
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as s:
            await repo.create(s, agent_session_id=chat, html_sha256="a" * 64)
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as s:
            await s.execute(text("UPDATE app.video_drafts SET agent_session_id = NULL"))


async def test_a_chats_pages_and_videos_list_newest_first_and_only_its_own(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat, other = await _chat(maker, owner), await _chat(maker, owner)
    drafts = VideoDraftRepo()
    async with scoped_session(maker, owner) as s:
        first = await drafts.create(s, agent_session_id=chat, html_sha256="a" * 64)
    async with scoped_session(maker, owner) as s:
        second = await drafts.create(s, agent_session_id=chat, html_sha256="b" * 64)
        await drafts.create(s, agent_session_id=other, html_sha256="c" * 64)
    # A revision makes the older page the one last worked on.
    async with scoped_session(maker, owner) as s:
        await drafts.revise(s, first.id, agent_session_id=chat, html_sha256="d" * 64)
    older, newer = await _video(maker, owner, chat), await _video(maker, owner, chat)
    await _video(maker, owner, other)
    async with scoped_session(maker, owner) as s:
        assert [d.id for d in await drafts.in_chat(s, chat, limit=5)] == [first.id, second.id]
        assert [d.id for d in await drafts.in_chat(s, chat, limit=1)] == [first.id]
        made = await GeneratedVideoRepo().in_chat(s, chat, limit=5)
        assert [str(v.id) for v in made] == [newer, older]
    async with scoped_session(maker, NON_OWNER) as s:
        assert await drafts.in_chat(s, chat, limit=5) == []
        assert await GeneratedVideoRepo().in_chat(s, chat, limit=5) == []


async def test_a_drafts_origin_is_set_at_creation(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = VideoDraftRepo()
    async with scoped_session(maker, owner) as s:
        checked = await repo.create(s, agent_session_id=chat, html_sha256="a" * 64)
        # read_video's copies of finished videos are marked apart from check_video's pages.
        read = await repo.create(s, agent_session_id=chat, html_sha256="b" * 64, origin="read")
        assert (checked.origin, read.origin) == ("check", "read")
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as s:
            await s.execute(text("UPDATE app.video_drafts SET origin = 'check'"))
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, owner) as s:
            await repo.create(s, agent_session_id=chat, html_sha256="a" * 64, origin="other")


async def test_a_chats_deletion_takes_its_assets_and_drafts_but_not_its_videos(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    async with scoped_session(maker, owner) as s:
        await VideoAssetsRepo().save(s, chat, _manifest())
        await VideoDraftRepo().create(s, agent_session_id=chat, html_sha256="a" * 64)
    video_id = await _video(maker, owner, chat)
    async with scoped_session(maker, owner) as s:
        await s.execute(text("DELETE FROM app.agent_sessions WHERE id = :id"), {"id": chat})
    async with scoped_session(maker, owner) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.video_assets"))).scalar() == 0
        assert (await s.execute(text("SELECT count(*) FROM app.video_drafts"))).scalar() == 0
        row = await GeneratedVideoRepo().get(s, video_id)
        assert row is not None and row.agent_session_id is None


async def test_a_digest_held_only_inside_a_manifest_is_in_use(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    async with scoped_session(maker, owner) as s:
        assert await blob_referenced(s, PICTURE_SHA) is False
        await VideoAssetsRepo().save(s, chat, _manifest())
    async with scoped_session(maker, owner) as s:
        assert await blob_referenced(s, PICTURE_SHA) is True
        assert await blob_referenced(s, AUDIO_DATA_SHA) is True
        assert await blob_referenced(s, "6" * 64) is False
    await _video(maker, owner, chat)
    async with scoped_session(maker, owner) as s:
        assert await blob_referenced(s, "a" * 64) is True  # the page a video was made from


async def test_a_videos_original_is_an_owner_only_outcome_and_holds_its_blob(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    video_id = await _video(maker, owner, await _chat(maker, owner))
    repo = GeneratedVideoRepo()
    source = "d" * 64
    async with scoped_session(maker, owner) as s:
        assert await blob_referenced(s, source) is False
        done = await repo.update_outcome(
            s,
            video_id,
            status="ready",
            blob_sha256="b" * 64,
            size_bytes=1234,
            source_sha256=source,
            source_size_bytes=371_000_000,
        )
        assert done is not None
        assert (done.source_sha256, done.source_size_bytes) == (source, 371_000_000)
    async with scoped_session(maker, owner) as s:
        assert await blob_referenced(s, source) is True
    # The original and its size come together or not at all.
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, owner) as s:
            await repo.update_outcome(s, video_id, source_size_bytes=None)
    async with scoped_session(maker, NON_OWNER) as s:
        assert await repo.update_outcome(s, video_id, source_sha256="f" * 64) is None
        hidden = await s.execute(
            text("SELECT count(*) FROM app.generated_videos WHERE source_sha256 IS NOT NULL")
        )
        assert hidden.scalar() == 0
    async with scoped_session(maker, owner) as s:
        row = await repo.get(s, video_id)
        assert row is not None and row.source_sha256 == source
        assert await repo.delete(s, video_id) is True
    async with scoped_session(maker, owner) as s:
        assert await blob_referenced(s, source) is False


async def test_a_videos_sound_check_is_an_owner_only_outcome(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    video_id = await _video(maker, owner, await _chat(maker, owner))
    repo = GeneratedVideoRepo()
    check = {"lufs": -16.2, "true_peak_dbtp": -1.3, "ok": True, "notes": []}
    async with scoped_session(maker, owner) as s:
        done = await repo.update_outcome(
            s,
            video_id,
            status="ready",
            blob_sha256="b" * 64,
            size_bytes=1234,
            audio_check=check,
        )
        assert done is not None and done.audio_check == check
    async with scoped_session(maker, NON_OWNER) as s:
        assert await repo.update_outcome(s, video_id, audio_check={"ok": False}) is None
        hidden = await s.execute(
            text("SELECT count(*) FROM app.generated_videos WHERE audio_check IS NOT NULL")
        )
        assert hidden.scalar() == 0
    async with scoped_session(maker, owner) as s:
        row = await repo.get(s, video_id)
        assert row is not None and row.audio_check == check


async def test_a_child_reaches_only_its_crews_videos_and_what_was_handed_over(
    maker: async_sessionmaker,
) -> None:
    """A builder reads a made video (owner 2026-12-23: "take all artifacts") only if a child
    session of its chat made it or jerv handed it over; jerv's own, another chat's crew's and an
    unstamped video read as missing, and a non-owner reaches none."""
    from tests.integration.test_generated_images_rls import _session

    owner = await _owner(maker)
    repo = GeneratedVideoRepo()
    chat = await _session(maker, owner)
    child = await _session(maker, owner, parent=chat)
    other_child = await _session(maker, owner, parent=await _session(maker, owner))
    crew_made = uuid.UUID(await _video(maker, owner, child))
    jervs = uuid.UUID(await _video(maker, owner, chat))
    elsewhere = uuid.UUID(await _video(maker, owner, other_child))
    unstamped = uuid.UUID(await _video(maker, owner, None))

    async def _reach(
        video_id: str, granted: frozenset[uuid.UUID] = frozenset(), who: SessionContext = owner
    ) -> uuid.UUID | None:
        async with scoped_session(maker, who) as session:
            found = await repo.get_in_crew(session, video_id, chat=uuid.UUID(chat), granted=granted)
        return found.id if found is not None else None

    assert await _reach(str(crew_made)) == crew_made
    assert await _reach(str(crew_made)[:8]) == crew_made
    for out_of_reach in (jervs, elsewhere, unstamped):
        assert await _reach(str(out_of_reach)) is None
    assert await _reach(str(jervs), frozenset({jervs})) == jervs
    assert await _reach(str(crew_made), frozenset({crew_made}), NON_OWNER) is None
