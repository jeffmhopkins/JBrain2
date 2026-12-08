"""Campaigns against real Postgres: the store calls thread D added (`campaigns`, `save_note`)
and one campaign carried from a starter through a mid game, its thread clock and downtime."""

import random
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.rpg import campaign as cm
from jbrain.rpg.store import CampaignBusyError, SqlRpg, StoreError
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_pg import maker, sheet  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


class Maker:
    def __init__(self, rpg: SqlRpg) -> None:
        self.rpg = rpg

    async def create_game(self, ctx: Any, campaign_id: int, **kw: Any) -> int:
        return await self.rpg.add_game(
            ctx, campaign_id, kind=kw["kind"], title=kw["title"], state={}
        )


async def test_save_note_and_the_campaign_list(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    a = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="A", state={})
    b = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="B", state={})
    char = await rpg.add_character(OWNER, sheet=sheet(), story={})
    await rpg.enrol(OWNER, b, char)
    assert [(c.id, c.character_ids) for c in await rpg.campaigns(OWNER)] == [(b, (char,)), (a, ())]
    note = await rpg.add_note(OWNER, a, kind="thread", body={"name": "T"})
    assert await rpg.save_note(OWNER, note, visibility="table")
    assert await rpg.save_note(OWNER, note, body={"name": "T2"})
    got = (await rpg.notes(OWNER, a, "thread"))[0]
    assert (got.body, got.visibility) == ({"name": "T2"}, "table")
    assert not await rpg.save_note(OWNER, 999_999, body={})
    with pytest.raises(StoreError):
        await rpg.save_note(OWNER, note, visibility="everyone")


async def test_a_campaign_carries_a_thread_and_downtime_across_games(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    svc = cm.Campaigns(rpg, cm.SettingLibrary(), random.Random(1))
    make = Maker(rpg)
    rook = await rpg.add_character(OWNER, sheet={**sheet(), "setting": "kestrel_reach"}, story={})
    camp = await svc.create(OWNER, setting_id="kestrel_reach", title="Debts")
    await svc.enrol(OWNER, camp, rook)
    seats = [{"seat": "s1", "kind": "owner", "character_id": rook}]
    first = await svc.build_game(OWNER, make, camp, kind="starter", gm_persona="jerv", seats=seats)
    found = await rpg.game(OWNER, first)
    assert found is not None
    await rpg.save_game(
        OWNER, first, state={}, transcript=[{"t": "end", "summary": "Got out."}], status="done"
    )
    await svc.after_game(OWNER, camp, first)
    got = await svc.downtime(OWNER, camp, rook, "train", {"track": "insight"})
    assert got["left"] == 1
    assert (await rpg.character(OWNER, rook)).sheet["setting"] == "kestrel_reach"  # type: ignore[union-attr]
    await svc.move_stage(OWNER, camp, "mid")
    mid = await svc.build_game(OWNER, make, camp, kind="mid", gm_persona="jerv", seats=seats)
    clock = (await svc.brief(OWNER, camp, mid))["clocks"][-1]
    await rpg.save_game(
        OWNER, mid, state={"clocks": [{**clock, "filled": 4}]}, transcript=[], status="done"
    )
    await svc.after_game(OWNER, camp, mid)
    threads = await svc.threads(OWNER, camp, table_only=True)
    assert [(t.name, t.clock["filled"]) for t in threads] == [("The Graveyard wakes", 4)]
    recap = await svc.recap(OWNER, camp)
    assert [s["text"] for s in recap["story"]] == ["Got out."]
    assert [g["kind"] for g in recap["games"]] == ["starter", "mid"]


async def test_rename_and_delete_keep_the_roster(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    camp = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="A", state={})
    char = await rpg.add_character(OWNER, sheet=sheet(), story={})
    await rpg.enrol(OWNER, camp, char)
    game = await rpg.add_game(OWNER, camp, kind="starter", title="G", state={})
    await rpg.add_note(OWNER, camp, kind="thread", body={}, game=game)
    with pytest.raises(CampaignBusyError):
        await rpg.delete_campaign(OWNER, camp)
    await rpg.save_game(OWNER, game, state={}, transcript=[], status="done")
    assert await rpg.save_campaign(OWNER, camp, title=" B ")
    assert (await rpg.campaign(OWNER, camp)).title == "B"  # type: ignore[union-attr]
    with pytest.raises(StoreError):
        await rpg.save_campaign(OWNER, camp, title=" ")
    assert await rpg.delete_campaign(OWNER, camp)
    assert await rpg.campaign(OWNER, camp) is None and await rpg.game(OWNER, game) is None
    assert await rpg.notes(OWNER, camp) == []
    assert await rpg.character(OWNER, char) is not None
    assert not await rpg.delete_campaign(OWNER, camp)
