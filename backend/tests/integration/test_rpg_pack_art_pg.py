"""Migration 0311 against real Postgres: a pack's art rows follow its file, repaint only what
changed, are finished only while still wanted, and are owner-only (CLAUDE.md rule 3)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.store import SqlRpg
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_pg import maker  # noqa: F401
from tests.integration.test_rpg_seat_links_pg import GUEST_NON_OWNERS as NON_OWNERS

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

PIECES = [("mood", "feel", "A frozen corridor."), ("place", "hub", "The hub.")]


async def test_a_pack_s_art_follows_its_file(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    assert await rpg.sync_pack_art(OWNER, "station", PIECES) == []
    rows = await rpg.pack_art(OWNER, "station")
    assert [(r.kind, r.piece, r.status) for r in rows] == [
        ("mood", "feel", "waiting"),
        ("place", "hub", "waiting"),
    ]
    assert await rpg.finish_art(
        OWNER, "station", "mood", "feel", prompt="A frozen corridor.", image_key="a" * 64
    )
    assert await rpg.finish_art(
        OWNER, "station", "place", "hub", prompt="The hub.", image_key=None, reason="No room. " * 99
    )
    # Finished once only, and never for words the pack no longer asks for.
    assert not await rpg.finish_art(
        OWNER, "station", "mood", "feel", prompt="A frozen corridor.", image_key="b" * 64
    )
    assert not await rpg.finish_art(
        OWNER, "station", "mood", "feel", prompt="Old words.", image_key="b" * 64
    )
    feel, hub = await rpg.pack_art(OWNER, "station")
    assert feel.status == "ready" and feel.image_key == "a" * 64
    assert hub.status == "failed" and hub.reason is not None and len(hub.reason) == 500

    # The same file again keeps what is painted and tries the failed one again.
    assert await rpg.sync_pack_art(OWNER, "station", PIECES) == []
    feel, hub = await rpg.pack_art(OWNER, "station")
    assert feel.status == "ready" and hub.status == "waiting" and hub.reason is None
    # Changed words wait to be painted again, a piece gone is dropped, and their pictures
    # are handed back to be let go; another pack's art is untouched.
    await rpg.sync_pack_art(OWNER, "other", [("mood", "feel", "Elsewhere.")])
    stale = await rpg.sync_pack_art(OWNER, "station", [("place", "hub", "The hub, burning.")])
    assert stale == ["a" * 64]
    assert [(r.piece, r.prompt) for r in await rpg.pack_art(OWNER, "station")] == [
        ("hub", "The hub, burning.")
    ]
    assert await rpg.finish_art(
        OWNER, "station", "place", "hub", prompt="The hub, burning.", image_key="c" * 64
    )
    assert await rpg.sync_pack_art(OWNER, "station", []) == ["c" * 64]
    assert await rpg.pack_art(OWNER, "station") == []
    assert len(await rpg.pack_art(OWNER, "other")) == 1


async def test_no_one_but_the_owner_reaches_a_pack_s_art(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    await rpg.sync_pack_art(OWNER, "station", PIECES)
    for ctx in NON_OWNERS:
        assert await rpg.pack_art(ctx, "station") == [], ctx
        assert not await rpg.finish_art(
            ctx, "station", "mood", "feel", prompt="A frozen corridor.", image_key="a" * 64
        ), ctx
        async with scoped_session(maker, ctx) as session:
            got = await session.execute(text("SELECT count(*) FROM app.rpg_pack_art"))
            assert got.scalar_one() == 0, ctx
    assert {r.status for r in await rpg.pack_art(OWNER, "station")} == {"waiting"}


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_a_non_owner_cannot_write_a_pack_s_art(
    maker: async_sessionmaker,  # noqa: F811
    ctx: SessionContext,
) -> None:
    rpg = SqlRpg(maker)
    with pytest.raises(DBAPIError):
        await rpg.sync_pack_art(ctx, "station", PIECES)
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_pack_art (pack, kind, piece, prompt)"
                    " VALUES ('station', 'mood', 'feel', 'x')"
                )
            )
