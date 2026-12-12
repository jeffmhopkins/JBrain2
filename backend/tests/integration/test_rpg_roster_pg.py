"""The roster reads the character routes lean on, against real Postgres: whether a game that is
not done seats a character, and whether any character still shows a portrait; neither answers
for a principal that is not the owner."""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.rpg.store import SqlRpg
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_pg import maker, seeded, sheet  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


def _seats(*ids: int) -> dict:
    return {
        "seats": [
            {"seat": f"s{i + 1}", "kind": "owner", "character_id": c} for i, c in enumerate(ids)
        ]
    }


async def test_a_character_is_seated_until_its_game_writes_it_back(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    char, _, game, _ = await seeded(rpg)
    other = await rpg.add_character(OWNER, sheet=sheet("Ivo"), story={})
    # The game R1 seeds has an empty state: nothing in it is seated.
    assert not await rpg.character_seated(OWNER, char)
    await rpg.save_game(OWNER, game, state=_seats(char), transcript=[], status="waiting")
    assert await rpg.character_seated(OWNER, char)
    assert not await rpg.character_seated(OWNER, other)
    for ctx in NON_OWNERS:
        assert not await rpg.character_seated(ctx, char), ctx
    # Done, but held until its write-back has put the sheets home.
    await rpg.save_game(OWNER, game, state=_seats(char), transcript=[], status="done")
    assert await rpg.character_seated(OWNER, char)
    written = {**_seats(char), "table": {"sheets_written": True}}
    await rpg.save_game(OWNER, game, state=written, transcript=[], status="done")
    assert not await rpg.character_seated(OWNER, char)
    # A state whose seats are not a list (a hand-edited row) seats no one rather than failing.
    await rpg.save_game(OWNER, game, state={"seats": "s1"}, transcript=[], status="playing")
    assert not await rpg.character_seated(OWNER, char)


async def test_a_save_that_raced_another_is_refused(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    char = await rpg.add_character(OWNER, sheet=sheet("Ivo"), story={})
    read = await rpg.character(OWNER, char)
    assert read is not None
    assert await rpg.save_character(OWNER, char, sheet=sheet("Ivo"), seen=read.updated_at)
    # The first write moved updated_at on: a second write from the same read is stale.
    assert not await rpg.save_character(OWNER, char, sheet=sheet("Ivy"), seen=read.updated_at)
    again = await rpg.character(OWNER, char)
    assert again is not None and again.name == "Ivo"


async def test_a_portrait_is_in_use_while_a_character_shows_it(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    char, _, _, _ = await seeded(rpg)
    key = "a" * 64
    assert not await rpg.portrait_in_use(OWNER, key)
    await rpg.save_character(OWNER, char, portrait_key=key)
    assert await rpg.portrait_in_use(OWNER, key)
    for ctx in NON_OWNERS:
        assert not await rpg.portrait_in_use(ctx, key), ctx
    await rpg.delete_character(OWNER, char)
    assert not await rpg.portrait_in_use(OWNER, key)
