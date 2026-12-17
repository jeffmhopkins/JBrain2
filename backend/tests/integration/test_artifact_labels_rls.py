"""Artifact labels against real Postgres: RLS isolation per CLAUDE.md rule 3.

A label carries the tool-artifact firewall (`has_domain_scope` on its stamped domain): a
health chat's label is invisible to a general read, a scoped principal cannot stamp an
out-of-scope domain, and jerv's empty-scoped chat round-trips its own 'general' labels.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.artifact_labels import ArtifactLabelRepo, Label, LabelConflict, artifact_finder
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.models.music import GeneratedMusicRepo
from jbrain.models.video import GeneratedVideoRepo
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    _session,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
def sessions(maker: async_sessionmaker) -> AgentSessionRepo:  # noqa: F811
    return AgentSessionRepo(maker)


@pytest.fixture
def repo(maker: async_sessionmaker, sessions: AgentSessionRepo) -> ArtifactLabelRepo:  # noqa: F811
    return ArtifactLabelRepo(maker, sessions)


async def test_label_domain_firewall(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    resolved = await repo.session_context(owner, session_id)
    assert resolved is not None
    health, domain = resolved
    assert domain == "health"
    await repo.set(health, session_id, "img:x", domain_code=domain, name="scan", role="final")

    assert await repo.list(health, session_id) == [Label("img:x", "scan", "", "final")]
    assert await repo.list(read_context(pid, ("general",)), session_id) == []
    assert await repo.list(read_context(pid, ("finance",)), session_id) == []
    assert await repo.list(UNSCOPED, session_id) == []
    assert len(await repo.list(owner, session_id)) == 1


async def test_scoped_principal_cannot_stamp_out_of_scope_domain(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    general = read_context(pid, ("general",))
    session_id = await _session(sessions, owner, ("general",))
    with pytest.raises(ProgrammingError):
        await repo.set(general, session_id, "img:y", domain_code="health", name="n")


async def test_a_general_label_cannot_be_rewritten_from_out_of_scope(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    health = read_context(pid, ("health",))
    await repo.set(health, session_id, "img:z", domain_code="health", name="kept")
    # A general-only context can't see the health row, so its write is a fresh insert that
    # the WITH CHECK clause refuses: the health label is never touched.
    with pytest.raises(ProgrammingError):
        await repo.set(
            read_context(pid, ("general",)), session_id, "img:z", domain_code="health", name="x"
        )
    assert await repo.list(health, session_id) == [Label("img:z", "kept", "")]


async def test_empty_scoped_chat_round_trips_and_clears_its_labels(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ())
    resolved = await repo.session_context(owner, session_id)
    assert resolved is not None
    ctx, domain = resolved
    assert domain == "general"

    first = await repo.set(ctx, session_id, "music:m", domain_code=domain, name="  theme  song ")
    assert first == Label("music:m", "theme song", "")
    # A field left out keeps its value.
    second = await repo.set(ctx, session_id, "music:m", domain_code=domain, note="the intro")
    assert second == Label("music:m", "theme song", "the intro")
    await repo.set(ctx, session_id, "img:a", domain_code=domain, role="final")
    # Newest change first.
    assert [lb.key for lb in await repo.list(ctx, session_id)] == ["img:a", "music:m"]

    # Cleared of everything, the label is gone; clearing one never written makes no row.
    assert await repo.set(ctx, session_id, "music:m", domain_code=domain, name="", note="") is None
    assert await repo.set(ctx, session_id, "img:new", domain_code=domain, role="") is None
    assert [lb.key for lb in await repo.list(ctx, session_id)] == ["img:a"]

    # Another owner-visible chat's labels stay its own.
    other = await _session(sessions, owner, ())
    assert await repo.list(ctx, other) == []


async def test_a_source_keeps_its_link_to_its_final_and_only_a_source_does(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ())
    resolved = await repo.session_context(owner, session_id)
    assert resolved is not None
    ctx, domain = resolved

    await repo.set(ctx, session_id, "genvideo:v", domain_code=domain, role="final")
    song = await repo.set(ctx, session_id, "music:m", domain_code=domain, source_for="genvideo:v")
    assert song == Label("music:m", "", "", "source", "genvideo:v")
    # Marked final, it leaves its final behind; a draft again, the label is gone.
    lifted = await repo.set(ctx, session_id, "music:m", domain_code=domain, role="final")
    assert lifted == Label("music:m", "", "", "final", "")
    assert await repo.set(ctx, session_id, "music:m", domain_code=domain, role="") is None
    with pytest.raises(ValueError):
        await repo.set(ctx, session_id, "img:k", domain_code=domain, role="keeper")


async def test_the_table_refuses_a_role_it_does_not_know(
    maker: async_sessionmaker,  # noqa: F811
    sessions: AgentSessionRepo,
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ())
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, read_context(pid, ("general",))) as session:
            await session.execute(
                text(
                    "INSERT INTO app.artifact_labels (id, session_id, domain_code,"
                    " artifact_key, role) VALUES (gen_random_uuid(), :s, 'general', 'img:q',"
                    " 'keeper')"
                ),
                {"s": session_id},
            )


async def test_session_context_hides_a_chat_the_caller_cannot_see(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("general",))
    assert await repo.session_context(UNSCOPED, session_id) is None


async def test_the_finder_reads_a_fresh_render_by_prefix(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    async with scoped_session(maker, owner) as session:
        row = await GeneratedImageRepo().insert(
            session,
            blob_sha256="ab" * 32,
            kind="generate",
            model="m",
            prompt="a heron at dawn\nsecond line",
            source_sha256=None,
            width=8,
            height=8,
            steps=1,
            seed=1,
        )
        image_id = str(row.id)
    find = artifact_finder(maker)
    hit = await find(owner, image_id[:8])
    assert hit is not None and hit.key == f"img:{image_id}" and hit.title == "a heron at dawn"
    assert await find(owner, f"img:{image_id}") == hit
    assert await find(owner, "latest") is None
    assert await find(UNSCOPED, image_id) is None
    assert await find(owner, f"music:{image_id}") is None


async def test_the_finder_names_a_track_or_video_made_this_turn(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    # The pig-mud chat named its fresh render `b95d729d`, then `video:b95d729d`: both missed,
    # because the stored transcript did not hold the video yet and only images had a fallback.
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    async with scoped_session(maker, owner) as session:
        track = await GeneratedMusicRepo().insert(
            session,
            blob_sha256="cd" * 32,
            media_type="audio/mpeg",
            model="m",
            prompt="kids pop, bouncy",
            duration_s=60.0,
            bpm=120,
            keyscale="C major",
            timesignature="4",
            steps=8,
            seed=1,
            render_seconds=10.0,
        )
        video = await GeneratedVideoRepo().insert(
            session,
            html_sha256="ef" * 32,
            width=8,
            height=8,
            fps=30,
            quality="standard",
            title="Pbbbtt in the Mud",
        )
        track_id, video_id = str(track.id), str(video.id)
    find = artifact_finder(maker)
    for ref in (video_id[:8], f"video:{video_id[:8]}", f"genvideo:{video_id}"):
        hit = await find(owner, ref)
        assert hit is not None and hit.key == f"genvideo:{video_id}", ref
        assert hit.kind == "video" and hit.title == "Pbbbtt in the Mud"
    hit = await find(owner, f"music:{track_id[:8]}")
    assert hit is not None and hit.key == f"music:{track_id}" and hit.kind == "audio"
    assert await find(owner, f"img:{video_id[:8]}") is None
    assert await find(owner, f"doc:{video_id[:8]}") is None
    assert await find(UNSCOPED, video_id) is None


async def test_a_multi_scope_chat_stamps_and_reads_general(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health", "finance"))
    resolved = await repo.session_context(owner, session_id)
    assert resolved is not None
    ctx, domain = resolved
    assert domain == "general"
    await repo.set(ctx, session_id, "img:m", domain_code=domain, name="both")
    assert await repo.list(ctx, session_id) == [Label("img:m", "both", "")]
    assert await repo.list(read_context(pid, ("health",)), session_id) == []


async def test_a_rescoped_chat_cannot_overwrite_its_hidden_label(
    repo: ArtifactLabelRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    session_id = await _session(sessions, owner, ("health",))
    health = read_context(pid, ("health",))
    await repo.set(health, session_id, "img:h", domain_code="health", name="scan")
    # The chat now reads general only: its health label is hidden, and a new label on the
    # same key is refused as a conflict, never a 500 and never a write through the firewall.
    general = read_context(pid, ("general",))
    with pytest.raises(LabelConflict):
        await repo.set(general, session_id, "img:h", domain_code="general", name="x")
    assert await repo.list(health, session_id) == [Label("img:h", "scan", "")]
