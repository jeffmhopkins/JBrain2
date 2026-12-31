"""Migration 0302 against real Postgres: a game's voice switch is off by default and set
without touching its state; a campaign's NPC voices are kept once given, first write wins; the
voice settings row round-trips; and none of it is reachable but by the owner (rule 3)."""

from __future__ import annotations

import contextlib

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.rpg import voice
from jbrain.rpg.store import SqlRpg
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_pg import NON_OWNERS as SETTINGS_NON_OWNERS
from tests.integration.test_rpg_pg import maker, seeded  # noqa: F401
from tests.integration.test_rpg_seat_links_pg import GUEST_NON_OWNERS as NON_OWNERS

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def test_the_switch_npc_voices_and_settings_keep(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    row = await rpg.game(OWNER, game)
    assert row is not None and not await rpg.game_voice_on(OWNER, game)
    assert await rpg.set_game_voice(OWNER, game, on=True)
    assert await rpg.game_voice_on(OWNER, game)
    after = await rpg.game(OWNER, game)
    assert after is not None and after.state == row.state
    assert not await rpg.set_game_voice(OWNER, 999_999, on=True)

    assert await rpg.npc_voices(OWNER, camp) == {}
    got = await rpg.add_npc_voices(OWNER, camp, {"ivo": "kokoro-am_puck"})
    assert got == {"ivo": "kokoro-am_puck"}
    # A second write for the same NPC loses to the first; a new one joins.
    got = await rpg.add_npc_voices(OWNER, camp, {"ivo": "kokoro-am_adam", "sela": "kokoro-af_sky"})
    assert got == {"ivo": "kokoro-am_puck", "sela": "kokoro-af_sky"}
    assert await rpg.npc_voices(OWNER, camp) == got
    assert await rpg.npc_voices(OWNER, 999_999) == {}

    await rpg.set_voices(OWNER, voice.Voices())
    assert await rpg.voices(OWNER) == voice.Voices()
    chosen = voice.Voices(
        gm=voice.GmVoice("kokoro-af_nicole", -1.0, 0.9),
        crew={4: voice.CrewVoice("kokoro-am_adam", -2.0, 1.5)},
    )
    await rpg.set_voices(OWNER, chosen)
    assert await rpg.voices(OWNER) == chosen


async def test_no_one_but_the_owner_reaches_the_voices(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    await rpg.set_game_voice(OWNER, game, on=True)
    await rpg.add_npc_voices(OWNER, camp, {"ivo": "kokoro-am_puck"})
    await rpg.set_voices(OWNER, voice.Voices(gm=voice.GmVoice("kokoro-af_nicole")))
    for ctx in NON_OWNERS:
        assert not await rpg.game_voice_on(ctx, game), ctx
        assert not await rpg.set_game_voice(ctx, game, on=False), ctx
        assert await rpg.npc_voices(ctx, camp) == {}, ctx
        assert await rpg.add_npc_voices(ctx, camp, {"ivo": "kokoro-am_adam"}) == {}, ctx
        assert not await rpg.set_npc_voice(ctx, camp, "ivo", "kokoro-am_adam", picked=True), ctx
        assert await rpg.npc_picked(ctx, camp) == set(), ctx
    # The settings row is app.settings', owner-only like the tuning row beside it.
    for ctx in SETTINGS_NON_OWNERS:
        assert (await rpg.voices(ctx)).gm == voice.GmVoice(), ctx
        # A write is refused or reaches nothing; the owner's row is untouched either way.
        with contextlib.suppress(DBAPIError):
            await rpg.set_voices(ctx, voice.Voices(gm=voice.GmVoice("kokoro-am_puck")))
    assert (await rpg.voices(OWNER)).gm == voice.GmVoice("kokoro-af_nicole")
    assert await rpg.game_voice_on(OWNER, game)
    assert await rpg.npc_voices(OWNER, camp) == {"ivo": "kokoro-am_puck"}


async def test_an_npc_voice_is_set_and_a_late_made_one_never_overwrites(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    _, camp, _, _ = await seeded(rpg)
    await rpg.add_npc_voices(OWNER, camp, {"ivo": "kokoro-am_puck"})
    made = "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666"
    # Made while Ivo still speaks in his stand-in: it takes.
    assert await rpg.set_npc_voice(OWNER, camp, "ivo", made, replacing="kokoro-am_puck")
    assert (await rpg.npc_voices(OWNER, camp))["ivo"] == made
    # The owner picked another meanwhile: a late voice is refused.
    assert not await rpg.set_npc_voice(OWNER, camp, "ivo", "qwen3-ryan", replacing="kokoro-am_puck")
    # The owner's own pick always lands, a new NPC's too.
    assert await rpg.set_npc_voice(OWNER, camp, "sela", "qwen3-serena")
    assert await rpg.npc_voices(OWNER, camp) == {"ivo": made, "sela": "qwen3-serena"}
    assert not await rpg.set_npc_voice(OWNER, 999_999, "ivo", made)
    # A pick on the Cast sheet is marked, and the mark never reads as an NPC.
    assert await rpg.npc_picked(OWNER, camp) == set()
    assert await rpg.set_npc_voice(OWNER, camp, "sela", "kokoro-af_sky", picked=True)
    assert await rpg.npc_picked(OWNER, camp) == {"sela"}
    assert await rpg.npc_voices(OWNER, camp) == {"ivo": made, "sela": "kokoro-af_sky"}
    got = await rpg.add_npc_voices(OWNER, camp, {"tam": "kokoro-am_adam"})
    assert got == {"ivo": made, "sela": "kokoro-af_sky", "tam": "kokoro-am_adam"}
