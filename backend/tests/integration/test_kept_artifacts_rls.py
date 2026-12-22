"""Kept artifacts against real Postgres (migration 0343, docs/archive/CHAT_PANEL_TABS_PLAN.md W3).

What the owner tagged Keep is copied to the Kept shelf before its chat is deleted, and the shelf
holds the chat's firewall: a kept file from a health chat is stamped health and invisible to a
general read, and no non-owner principal sees the shelf at all (CLAUDE.md rule 3).
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.artifact_labels import ArtifactLabelRepo
from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.chat_retention import sweep_chat_retention
from jbrain.agent.kept_artifacts import KeptArtifactRepo
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, scoped_session
from jbrain.queue import SYSTEM_CTX
from tests.conftest import docker_available
from tests.integration.test_rls import UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

DOC = {"view": "markdown_document", "data": {"title": "Go-bag list", "markdown": "# Bag\n- water"}}


class World:
    def __init__(self, maker: async_sessionmaker) -> None:  # noqa: F811
        self.sessions = AgentSessionRepo(maker)
        self.attachments = TurnAttachmentRepo(maker, self.sessions)
        self.transcript = AgentTranscript(maker, self.attachments)
        self.labels = ArtifactLabelRepo(maker, self.sessions)
        self.kept = KeptArtifactRepo(
            maker, self.sessions, self.labels, self.transcript, self.attachments
        )

    async def chat(self, owner: SessionContext, scopes: tuple[str, ...], *views: dict) -> str:
        sid = (
            await self.sessions.create(
                owner, domain_scopes=list(scopes), title="Storm prep", agent="jerv", origin="pwa"
            )
        ).id
        ctx, _ = await self.labels.session_context(owner, sid) or (owner, "")
        await self.transcript.record_exchange(
            ctx,
            session_id=sid,
            run_id=None,
            user_text="make it",
            assistant_text="done",
            tools=[
                {"id": f"t{i}", "name": "x", "ok": True, "view": v} for i, v in enumerate(views)
            ],
        )
        return sid

    async def tag(self, owner: SessionContext, sid: str, key: str, **kw: object) -> None:
        resolved = await self.labels.session_context(owner, sid)
        assert resolved is not None
        await self.labels.set(resolved[0], sid, key, domain_code=resolved[1], **kw)  # type: ignore[arg-type]


@pytest.fixture
def world(maker: async_sessionmaker) -> World:  # noqa: F811
    return World(maker)


async def _owner(maker: async_sessionmaker) -> tuple[str, SessionContext]:  # noqa: F811
    pid = await _owner_principal(maker)
    return pid, SessionContext(principal_id=pid, principal_kind="owner")


async def test_a_kept_card_and_file_outlive_their_chat(
    world: World,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    sid = await world.chat(owner, (), DOC)
    ctx, domain = await world.labels.session_context(owner, sid) or (owner, "")
    att = await world.attachments.add(
        ctx,
        sid,
        sha256="ab" * 32,
        filename="routes.pdf",
        media_type="application/pdf",
        size_bytes=1200,
        domain_code=domain,
    )
    saved = {"view": "saved_file", "data": {"attachment_id": att.id, "filename": "routes.pdf"}}
    await world.transcript.record_exchange(
        ctx,
        session_id=sid,
        run_id=None,
        user_text="save it",
        assistant_text="saved",
        tools=[{"id": "s", "name": "save_file", "ok": True, "view": saved}],
    )
    await world.tag(owner, sid, "doc:Go-bag list", kept=True, name="Bag", role="final")
    await world.tag(owner, sid, f"att:{att.id}", kept=True)
    # Final alone is not Keep, and a kept key the chat no longer shows is a dead label.
    await world.tag(owner, sid, "img:gone", kept=True)
    ids = await world.kept.save_from_chat(owner, sid)
    assert len(ids) == 2
    # A delete retried after a failure copies nothing twice.
    assert await world.kept.save_from_chat(owner, sid) == []
    await world.sessions.delete(owner, sid)
    shelf = {k.key: k for k in await world.kept.list(owner) if k.id in ids}
    assert set(shelf) == {"doc:Go-bag list", f"att:{att.id}"}
    doc = shelf["doc:Go-bag list"]
    assert (doc.view, doc.name, doc.role, doc.chat_title) == (DOC, "Bag", "final", "Storm prep")
    f = shelf[f"att:{att.id}"]
    assert (f.sha256, f.filename, f.media_type) == ("ab" * 32, "routes.pdf", "application/pdf")
    # Shown from the shelf's own copy: the card would read the chat's attachment, now gone.
    assert f.view is None

    await world.kept.remove(owner, [doc.id])
    assert [k.key for k in await world.kept.list(owner) if k.id in ids] == [f"att:{att.id}"]


async def test_the_shelf_keeps_the_chats_firewall(
    world: World,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    sid = await world.chat(owner, ("health",), DOC)
    await world.tag(owner, sid, "doc:Go-bag list", kept=True)
    ids = set(await world.kept.save_from_chat(owner, sid))
    await world.sessions.delete(owner, sid)

    # The database is shared across tests: only this test's copies count.
    async def mine(ctx: SessionContext) -> list[str]:
        return [k.key for k in await world.kept.list(ctx) if k.id in ids]

    assert await mine(read_context(pid, ("health",))) == ["doc:Go-bag list"]
    assert await mine(read_context(pid, ("general",))) == []
    assert await mine(UNSCOPED) == []
    token = SessionContext(principal_kind="capability_token", domain_scopes=("health",))
    assert await mine(token) == []


async def test_the_sweep_saves_what_is_kept_and_only_when_it_deletes(
    world: World,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    sid = await world.chat(owner, (), DOC)
    await world.tag(owner, sid, "doc:Go-bag list", kept=True)
    await world.sessions.set_retention(owner, sid, 7, "delete")
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_sessions SET last_active_at = now() - interval '10 days',"
                " kept_from = now() - interval '10 days' WHERE id = CAST(:id AS uuid)"
            ),
            {"id": sid},
        )
    before = len(await world.kept.list(owner))
    assert await sweep_chat_retention(world.sessions, SYSTEM_CTX, None, world.kept) == (0, 1)
    shelf = await world.kept.list(owner)
    assert len(shelf) == before + 1
    assert shelf[0].key == "doc:Go-bag list"


async def test_a_kept_file_keeps_its_own_domain_and_another_chats_file_isnt_taken(
    world: World,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    sid = await world.chat(owner, ("health",))
    health = read_context(pid, ("health",))
    att = await world.attachments.add(
        health,
        sid,
        sha256="cd" * 32,
        filename="scan.pdf",
        media_type="application/pdf",
        size_bytes=10,
        domain_code="health",
    )
    other = await world.chat(owner, ("health",))
    stray = await world.attachments.add(
        health,
        other,
        sha256="ef" * 32,
        filename="theirs.pdf",
        media_type="application/pdf",
        size_bytes=10,
        domain_code="health",
    )
    for a in (att, stray):
        view = {"view": "saved_file", "data": {"attachment_id": a.id, "filename": a.filename}}
        await world.transcript.record_exchange(
            health,
            session_id=sid,
            run_id=None,
            user_text="save",
            assistant_text="saved",
            tools=[{"id": a.id, "name": "save_file", "ok": True, "view": view}],
        )
        await world.tag(owner, sid, f"att:{a.id}", kept=True)
    # Re-scoped since: the chat's own stamp would now be general.
    await world.sessions.set_scopes(owner, sid, ["health", "finance"])
    ids = set(await world.kept.save_from_chat(owner, sid))
    keys = {k.key for k in await world.kept.list(health) if k.id in ids}
    assert keys == {f"att:{att.id}"}
    general = read_context(pid, ("general",))
    assert not [k for k in await world.kept.list(general) if k.id in ids]
