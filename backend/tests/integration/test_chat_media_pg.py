"""A deleted chat's media against real Postgres (docs/archive/CHAT_PANEL_TABS_PLAN.md W3b).

The pictures, tracks and videos a chat and its crew made go with it, files and all, unless
tagged Keep, filed in the Music library, or shown in another chat; another chat's media and
bytes anything else holds are never touched.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.artifact_labels import ArtifactLabelRepo
from jbrain.agent.chat_media import ChatMediaReaper
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.models.music import GeneratedMusicRepo
from jbrain.models.video import GeneratedVideoRepo
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def _image(maker: async_sessionmaker, owner: SessionContext, sid: str, sha: str) -> str:  # noqa: F811
    async with scoped_session(maker, owner) as s:
        row = await GeneratedImageRepo().insert(
            s,
            blob_sha256=sha,
            kind="generate",
            model="m",
            prompt="p",
            source_sha256=None,
            width=8,
            height=8,
            steps=1,
            seed=1,
            agent_session_id=sid,
        )
        return str(row.id)


async def _track(
    maker: async_sessionmaker,  # noqa: F811
    owner: SessionContext,
    sid: str,
    sha: str,
    *,
    in_library: bool,
) -> str:
    async with scoped_session(maker, owner) as s:
        row = await GeneratedMusicRepo().insert(
            s,
            blob_sha256=sha,
            media_type="audio/mpeg",
            model="m",
            prompt="p",
            duration_s=1.0,
            bpm=90,
            keyscale="C major",
            timesignature="4",
            steps=1,
            seed=1,
            render_seconds=1.0,
            in_library=in_library,
            agent_session_id=sid,
        )
        return str(row.id)


async def _video(maker: async_sessionmaker, owner: SessionContext, sid: str, sha: str) -> str:  # noqa: F811
    async with scoped_session(maker, owner) as s:
        row = await GeneratedVideoRepo().insert(
            s,
            html_sha256=sha,
            width=8,
            height=8,
            fps=1,
            quality="draft",
            agent_session_id=uuid.UUID(sid),
        )
        return str(row.id)


async def _left(maker: async_sessionmaker, owner: SessionContext) -> set[str]:  # noqa: F811
    async with scoped_session(maker, owner) as s:
        found = await s.execute(
            text(
                "SELECT id::text FROM app.generated_images UNION ALL"
                " SELECT id::text FROM app.generated_music UNION ALL"
                " SELECT id::text FROM app.generated_videos"
            )
        )
        return set(found.scalars())


async def test_a_deleted_chats_media_go_with_it_unless_something_keeps_them(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    sessions = AgentSessionRepo(maker)
    labels = ArtifactLabelRepo(maker, sessions)
    transcript = AgentTranscript(maker)
    blobs = FsBlobStore(tmp_path)
    reaper = ChatMediaReaper(maker, blobs)

    chat = (await sessions.create(owner, domain_scopes=[], title="Storm", agent="jerv")).id
    crew = (
        await sessions.create(
            owner, domain_scopes=[], agent="artist", parent_session_id=chat, depth=1
        )
    ).id
    other = (await sessions.create(owner, domain_scopes=[], title="Other", agent="jerv")).id

    shas = {
        n: await blobs.put(n.encode())
        for n in ("pic", "crew", "kept", "lib", "loose", "shown", "vid", "theirs")
    }
    pic = await _image(maker, owner, chat, shas["pic"])
    by_crew = await _image(maker, owner, crew, shas["crew"])
    kept = await _image(maker, owner, chat, shas["kept"])
    filed = await _track(maker, owner, chat, shas["lib"], in_library=True)
    loose = await _track(maker, owner, chat, shas["loose"], in_library=False)
    shown = await _image(maker, owner, chat, shas["shown"])
    vid = await _video(maker, owner, chat, shas["vid"])
    theirs = await _image(maker, owner, other, shas["theirs"])
    # The same bytes as the chat's picture, held by another chat's picture.
    twin = await _image(maker, owner, other, shas["pic"])

    resolved = await labels.session_context(owner, chat)
    assert resolved is not None
    await labels.set(resolved[0], chat, f"img:{kept}", domain_code=resolved[1], kept=True)
    await transcript.record_exchange(
        owner,
        session_id=other,
        run_id=None,
        user_text="show it",
        assistant_text="here",
        tools=[
            {
                "id": "t",
                "name": "x",
                "ok": True,
                "view": {"view": "image", "data": {"image_id": shown}},
            }
        ],
    )

    plan = await reaper.plan(owner, chat)
    assert (plan.count("generated_images"), plan.count("generated_music")) == (2, 1)
    assert (plan.count("generated_videos"), plan.kept) == (1, 1)

    await sessions.delete(owner, chat)
    assert await reaper.apply(owner, plan) == 4
    left = await _left(maker, owner)
    assert {pic, by_crew, loose, vid}.isdisjoint(left)
    assert {kept, filed, shown, theirs, twin} <= left
    # Bytes nothing else holds are gone; the twin's stay.
    assert not await blobs.exists(shas["crew"])
    assert not await blobs.exists(shas["vid"])
    assert await blobs.exists(shas["pic"])
    assert await blobs.exists(shas["kept"])


async def test_nothing_is_reaped_for_a_non_owner(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    sessions = AgentSessionRepo(maker)
    chat = (await sessions.create(owner, domain_scopes=[], agent="jerv")).id
    pic = await _image(maker, owner, chat, await FsBlobStore(tmp_path).put(b"x"))
    token = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    plan = await ChatMediaReaper(maker, FsBlobStore(tmp_path)).plan(token, chat)
    assert plan.count("generated_images") == 0
    assert pic in await _left(maker, owner)
