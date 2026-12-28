"""Jerv's `card_values` against real Postgres (docs/plans/CARD_VALUES_PLAN.md W3): it lists
and reads the owner's card stacks in `general` with no chat card (data only), and starts a
scan only of a video or photos attached in this chat, filed in `general`, in a chat that reads
nothing firewalled."""

import hashlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.cardtools import CARD_VALUES, build_card_handlers
from jbrain.agent.loop import ToolContext
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.cards.catalog import Lookup
from jbrain.cards.job import CARD_SCAN_KIND
from jbrain.cards.repo import CardStackRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.jshare import store as jshare_store
from jbrain.jshare.content import new_slug
from jbrain.queue import PgJobQueue
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_card_stacks_rls import match, scanned
from tests.integration.test_food_api_pg import maker as maker  # noqa: F401
from tests.integration.test_note_conversation_rls import owner_ctx
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


class _World:
    def __init__(self, maker: async_sessionmaker, owner: SessionContext, blobs: FsBlobStore):
        self.maker = maker
        self.owner = owner
        self.jerv = read_context(owner.principal_id, ())
        self.sessions = AgentSessionRepo(maker)
        self.attachments = TurnAttachmentRepo(maker, self.sessions)
        self.blobs = blobs

        async def base() -> str:
            return "https://box.example"

        self.tool = build_card_handlers(
            maker=maker,
            jobs=PgJobQueue(maker),
            attachments=self.attachments,
            blobs=blobs,
            public_base=base,
        )[CARD_VALUES]

    async def chat(self, scopes: tuple[str, ...] = ()) -> str:
        return (await self.sessions.create(self.owner, domain_scopes=scopes, agent="jerv")).id

    async def attach(self, sid: str, media_type: str, *, domain: str | None = None) -> str:
        data = uuid.uuid4().bytes * 8
        sha = await self.blobs.put(data)
        write = await self.attachments.session_write_context(self.owner, sid)
        assert write is not None
        ctx, stamped = write
        if domain is not None and domain != stamped:
            ctx = read_context(self.owner.principal_id, (domain,))
        info = await self.attachments.add(
            ctx,
            sid,
            sha256=sha,
            filename="cards.mp4" if media_type.startswith("video/") else "card.jpg",
            media_type=media_type,
            size_bytes=len(data),
            domain_code=domain or stamped,
        )
        assert hashlib.sha256(data).hexdigest() == sha
        return info.id

    async def call(
        self, sid: str | None, args: dict, scopes: tuple[str, ...] = (), run: str = "run-1"
    ) -> str:
        session = read_context(self.owner.principal_id, scopes) if scopes else self.jerv
        out = await self.tool(
            args, ToolContext(session=session, scopes=scopes, agent_session_id=sid, run_id=run)
        )
        assert getattr(out, "view", None) is None, "data only: no chat card"
        return str(out)

    async def queued(self) -> list[str]:
        async with scoped_session(self.maker, self.owner) as s:
            rows = await s.execute(
                text("SELECT payload->>'stack_id' FROM app.jobs WHERE kind = :k"),
                {"k": CARD_SCAN_KIND},
            )
            return [r[0] for r in rows]


@pytest.fixture
async def world(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> AsyncIterator[_World]:
    yield _World(maker, await owner_ctx(maker), FsBlobStore(tmp_path))


async def test_list_and_read_give_the_values_and_the_open_question(world: _World) -> None:
    sid = await world.chat()
    assert "No card stacks yet" in await world.call(sid, {"action": "list"})
    repo = CardStackRepo(world.maker)
    stack = await repo.create(
        world.owner, title="Holiday", source_kind="video", source_sha256s=["a" * 64]
    )
    ask = Lookup(None, (match("a-1", "Mewtwo ex", 3.0),), "more than one printing fits")
    await repo.save_scan(
        world.owner,
        stack.id,
        [
            (scanned("Gyarados", Lookup(match("base1-6", "Gyarados", 50.0)), condition="LP"), None),
            (scanned("Mewtwo ex", ask), None),
        ],
        frames=10,
        stills=2,
    )
    listed = await world.call(sid, {"action": "list"})
    assert '"Holiday"' in listed and "$40.00" in listed and "1 open question" in listed

    read = await world.call(sid, {"action": "read", "stack_id": stack.id[:8]})
    assert "<" in read and 'source="card-values"' in read, "card text is framed as data"
    assert "Gyarados (Base Set 6/102, LP): $40.00" in read
    assert "not settled (more than one printing fits); candidates: Base Set 6 $3.00" in read
    assert "No share page yet" in read
    mewtwo = next(c for c in (await repo.get(world.owner, stack.id)).cards if c.match is None)  # type: ignore[union-attr]
    await repo.update_card(world.owner, stack.id, mewtwo.id, unmatch=True)
    rejected = await world.call(sid, {"action": "read", "stack_id": stack.id})
    assert "none of the catalog's printings; no price" in rejected
    assert "0 open question(s)" in rejected

    item = await jshare_store.add(
        world.maker,
        world.owner,
        slug=(slug := new_slug()),
        title="Holiday",
        kind="site",
        filename="cards.zip",
        media_type="application/zip",
        size_bytes=1,
        blob_sha256="b" * 64,
        site_root="",
    )
    await repo.claim_share(world.owner, stack.id, item.id)
    shared = await world.call(sid, {"action": "read", "stack_id": stack.id})
    assert f"Share page: https://box.example/s/{slug}/" in shared
    assert await world.call(sid, {"action": "read", "stack_id": "abc"}) != shared
    assert "No stack has that id" in await world.call(
        sid, {"action": "read", "stack_id": str(uuid.uuid4())}
    )


async def test_scan_takes_only_this_chats_general_video_or_photos(world: _World) -> None:
    sid = await world.chat()
    clip = await world.attach(sid, "video/mp4")
    started = await world.call(
        sid, {"action": "scan", "attachments": [clip[:8]], "title": "Binder"}
    )
    assert 'Started scanning "Binder"' in started
    queued = await world.queued()
    assert len(queued) == 1 and queued[0] in started

    photo = await world.attach(sid, "image/jpeg")
    mixed = await world.call(sid, {"action": "scan", "attachments": [clip, photo]})
    assert "one video on its own" in mixed

    other = await world.chat()
    theirs = await world.attach(other, "image/jpeg")
    assert "isn't a video or photo" in await world.call(
        sid, {"action": "scan", "attachments": [theirs]}
    )

    health_chat = await world.chat(("health",))
    refused = await world.call(
        health_chat,
        {"action": "scan", "attachments": [await world.attach(health_chat, "image/jpeg")]},
        scopes=("health",),
    )
    assert "private records" in refused
    assert "action must be" in await world.call(sid, {"action": "dance"})
    assert len(await world.queued()) == 1

    # One turn can't queue the same clip's vision job over and over.
    for _ in range(2):
        await world.call(sid, {"action": "scan", "attachments": [clip]})
    capped = await world.call(sid, {"action": "scan", "attachments": [clip]})
    assert "enough scans for one turn" in capped
    assert len(await world.queued()) == 3
    assert "Started" in await world.call(sid, {"action": "scan", "attachments": [clip]}, run="r2")
