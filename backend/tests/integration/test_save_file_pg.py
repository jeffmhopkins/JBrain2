"""`save_file` against real Postgres: a web picture becomes a `provenance='web_fetch'` chat
image, and any other file a chat attachment of that chat, stamped with the chat's firewall
domain exactly as an owner's upload is, so `video_assets` and the rest find it by id.

The fetcher is faked (no network); the persistence and RLS are real. `turn_attachments`
already has its isolation test (test_turn_attachments_rls.py); this pins that a saved file
lands under the same rule: a health chat's file is the health domain's, unseen elsewhere."""

import io
from collections.abc import AsyncIterator
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.savetools import build_save_file_handlers
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.web.fetch import FetchedFile
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

_MP3 = b"ID3\x04\x00" + b"\x00" * 256


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (200, 160, 40)).save(buf, format="PNG")
    return buf.getvalue()


class FakeFetcher:
    def __init__(self, body: bytes, content_type: str) -> None:
        self.got = FetchedFile(
            content_type=content_type,
            body=body,
            truncated=False,
            final_url="https://cdn.example/f",
            disposition="",
        )

    async def fetch_file(self, url: str, *, max_bytes: int, page_bytes: int) -> FetchedFile:
        return self.got


class FakeBlobs:
    async def put(self, data: bytes) -> str:
        return f"{len(data):064d}"


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


def _tool(maker: async_sessionmaker, body: bytes, content_type: str) -> Any:
    fetcher: Any = FakeFetcher(body, content_type)
    blobs: Any = FakeBlobs()
    attachments = TurnAttachmentRepo(maker, AgentSessionRepo(maker))
    handlers = build_save_file_handlers(fetcher, blobs, GeneratedImageRepo(), attachments, maker)
    return handlers["save_file"], attachments


async def test_a_picture_is_kept_as_a_chat_image(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await AgentSessionRepo(maker).create(owner, domain_scopes=[])
    tool, _ = _tool(maker, _png(), "image/png")
    out = await tool(
        {"url": "https://cdn.example/cheetah.png"},
        ToolContext(session=owner, scopes=(), agent_session_id=chat.id),
    )

    assert isinstance(out, ToolOutput) and out.view is not None
    assert out.view.view == "generated_image" and out.view.data["provenance"] == "web_fetch"
    image_id = str(out.view.data["image_id"])
    assert f"image_id {image_id}" in out and "video_assets `pictures`" in out
    async with scoped_session(maker, owner) as session:
        row = await GeneratedImageRepo().get(session, image_id)
    assert row is not None and (row.width, row.height) == (80, 60)


async def test_a_picture_saved_quietly_is_kept_with_no_card(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await AgentSessionRepo(maker).create(owner, domain_scopes=[])
    tool, _ = _tool(maker, _png(), "image/png")
    out = await tool(
        {"url": "https://cdn.example/cheetah.png", "show": False},
        ToolContext(session=owner, scopes=(), agent_session_id=chat.id),
    )

    # Still a generated_image view, so the shelf lists it; marked so the chat skips the card.
    assert isinstance(out, ToolOutput) and out.view is not None
    assert out.view.view == "generated_image" and out.view.data["shelf_only"] is True
    assert "without a card in the chat" in out
    async with scoped_session(maker, owner) as session:
        row = await GeneratedImageRepo().get(session, str(out.view.data["image_id"]))
    assert row is not None


async def test_a_song_is_kept_as_an_attachment_of_its_chat(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await AgentSessionRepo(maker).create(owner, domain_scopes=[])
    tool, attachments = _tool(maker, _MP3, "audio/mpeg")
    out = await tool(
        {"url": "https://cdn.example/roar.mp3", "name": "roar"},
        ToolContext(session=owner, scopes=(), agent_session_id=chat.id),
    )

    assert isinstance(out, ToolOutput) and out.view is not None
    aid = str(out.view.data["attachment_id"])
    general = read_context(str(owner.principal_id), ("general",))
    info = await attachments.get_by_prefix(general, chat.id, aid[:8])
    assert info is not None and info.id == aid
    assert (info.filename, info.media_type, info.size_bytes) == ("roar.mp3", "audio/mpeg", 261)
    # Not on any message: the card, not a user turn, is what puts it on the shelf.
    assert info.domain_code == "general" and info.turn_id is None


async def test_a_health_chats_file_stays_in_the_health_domain(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await AgentSessionRepo(maker).create(owner, domain_scopes=["health"])
    tool, attachments = _tool(maker, b"%PDF-1.4 results", "application/pdf")
    out = await tool(
        {"url": "https://cdn.example/labs.pdf"},
        ToolContext(session=owner, scopes=("health",), agent_session_id=chat.id),
    )

    assert isinstance(out, ToolOutput) and out.view is not None
    aid = str(out.view.data["attachment_id"])
    health = read_context(str(owner.principal_id), ("health",))
    general = read_context(str(owner.principal_id), ("general",))
    saved = await attachments.get(health, aid)
    assert saved is not None and saved.domain_code == "health"
    assert await attachments.get(general, aid) is None
