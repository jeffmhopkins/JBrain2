"""Migration 0300 against real Postgres: a game's scene pictures are kept beside it, finished
ready or failed, swept at boot, gone with their game, and owner-only (CLAUDE.md rule 3); the
game's own switch is on by default and set without touching its state."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.store import SqlRpg, StoreError
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_pg import maker, seeded  # noqa: F401
from tests.integration.test_rpg_seat_links_pg import GUEST_NON_OWNERS as NON_OWNERS

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def test_a_game_s_pictures_paint_finish_and_go_with_it(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    row = await rpg.game(OWNER, game)
    assert row is not None and row.pictures and await rpg.game_pictures_on(OWNER, game)
    assert await rpg.set_game_pictures(OWNER, game, on=False)
    off = await rpg.game(OWNER, game)
    assert off is not None and not off.pictures and off.state == row.state
    assert not await rpg.game_pictures_on(OWNER, game)
    assert not await rpg.set_game_pictures(OWNER, 999_999, on=True)
    assert not await rpg.game_pictures_on(OWNER, 999_999)

    first = await rpg.add_picture(OWNER, game, at=4, source="scene", prompt="Dock nine.")
    second = await rpg.add_picture(OWNER, game, at=-1, source="asked", prompt="x" * 3000)
    assert first is not None and second is not None
    assert await rpg.add_picture(OWNER, 999_999, at=0, source="scene", prompt="x") is None
    with pytest.raises(StoreError):
        await rpg.add_picture(OWNER, game, at=0, source="whenever", prompt="x")
    got = await rpg.picture(OWNER, game, first)
    assert got is not None and got.status == "painting" and got.at == 4 and got.image_key is None
    assert await rpg.finish_picture(OWNER, first, image_key="a" * 64)
    assert await rpg.finish_picture(OWNER, second, image_key=None, reason="No room. " * 100)
    ready, failed = await rpg.pictures(OWNER, game)
    assert ready.status == "ready" and ready.image_key == "a" * 64
    assert failed.status == "failed" and failed.at == 0 and len(failed.prompt) == 2000
    assert failed.reason is not None and len(failed.reason) == 500
    assert await rpg.picture(OWNER, game + 1, first) is None
    assert await rpg.picture_keys(OWNER, game) == ["a" * 64]

    # A scene's pictures of the GM's own words, by line not by age, both ends counted: never
    # a failed one, one still painting, an owner's ask, or another game's.
    later = await rpg.add_picture(OWNER, game, at=6, source="moment", prompt="Later.")
    early = await rpg.add_picture(OWNER, game, at=2, source="moment", prompt="Early.")
    gone = await rpg.add_picture(OWNER, game, at=3, source="moment", prompt="Failed.")
    asked = await rpg.add_picture(OWNER, game, at=5, source="asked", prompt="Elsewhere.")
    still = await rpg.add_picture(OWNER, game, at=5, source="moment", prompt="Painting.")
    assert later and early and gone and asked and still
    assert await rpg.finish_picture(OWNER, later, image_key="b" * 64)
    # The plain picture painted in place of an edit keeps its own prompt.
    assert await rpg.finish_picture(OWNER, early, image_key="c" * 64, prompt="Plain.")
    assert await rpg.finish_picture(OWNER, gone, image_key=None, reason="No room.")
    assert await rpg.finish_picture(OWNER, asked, image_key="d" * 64)
    other = await rpg.add_game(OWNER, camp, kind="starter", title="Other", state={})
    beside = await rpg.add_picture(OWNER, other, at=4, source="moment", prompt="Other.")
    assert beside is not None and await rpg.finish_picture(OWNER, beside, image_key="e" * 64)
    scene = await rpg.scene_pictures(OWNER, game, start=2, at=6)
    assert [(p.at, p.image_key) for p in scene] == [(2, "c" * 64), (4, "a" * 64), (6, "b" * 64)]
    assert scene[0].prompt == "Plain." and scene[2].prompt == "Later."
    assert await rpg.scene_pictures(OWNER, game, start=3, at=5) == scene[1:2]
    assert await rpg.finish_picture(OWNER, still, image_key=None, reason="Stopped.")

    # A restart sweeps what was left painting.
    third = await rpg.add_picture(OWNER, game, at=5, source="moment", prompt="A wreck.")
    assert third is not None
    assert await rpg.fail_painting(OWNER, "The box restarted.") == 1
    swept = await rpg.picture(OWNER, game, third)
    assert swept is not None and swept.status == "failed" and swept.reason == "The box restarted."

    assert await rpg.delete_game(OWNER, game)
    assert await rpg.pictures(OWNER, game) == []
    assert not await rpg.finish_picture(OWNER, first, image_key="b" * 64)


async def test_no_one_but_the_owner_reaches_a_game_s_pictures(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    _, _, game, _ = await seeded(rpg)
    made = await rpg.add_picture(OWNER, game, at=0, source="scene", prompt="Dock.")
    assert made is not None
    await rpg.finish_picture(OWNER, made, image_key="c" * 64)
    for ctx in NON_OWNERS:
        assert await rpg.pictures(ctx, game) == [], ctx
        assert await rpg.picture(ctx, game, made) is None, ctx
        assert await rpg.picture_keys(ctx, game) == [], ctx
        assert await rpg.scene_pictures(ctx, game, start=0, at=9) == [], ctx
        assert await rpg.add_picture(ctx, game, at=0, source="asked", prompt="x") is None, ctx
        assert not await rpg.finish_picture(ctx, made, image_key=None, reason="x"), ctx
        assert await rpg.fail_painting(ctx, "x") == 0, ctx
        assert not await rpg.set_game_pictures(ctx, game, on=False), ctx
        async with scoped_session(maker, ctx) as session:
            got = await session.execute(text("SELECT count(*) FROM app.rpg_pictures"))
            assert got.scalar_one() == 0, ctx
    kept = await rpg.picture(OWNER, game, made)
    assert kept is not None and kept.status == "ready"
    assert await rpg.game_pictures_on(OWNER, game)


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_a_non_owner_cannot_write_a_picture(
    maker: async_sessionmaker,  # noqa: F811
    ctx: SessionContext,
) -> None:
    rpg = SqlRpg(maker)
    _, _, game, _ = await seeded(rpg)
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_pictures (game_id, at, source, prompt)"
                    " VALUES (:g, 0, 'asked', 'x')"
                ),
                {"g": game},
            )
