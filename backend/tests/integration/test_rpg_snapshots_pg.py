"""Migration 0293 against real Postgres: a character's save points are taken whole, the oldest
automatic ones drop past the cap, a revert puts the character and their campaign logs back after
saving what it replaced, and the table is owner-only (CLAUDE.md rule 3)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.store import (
    SNAPSHOT_AUTO_KEEP,
    SNAPSHOT_PINNED_MAX,
    SeatedError,
    SqlRpg,
    StoreError,
    log_entry,
)
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_pg import maker, seeded, sheet  # noqa: F401
from tests.integration.test_rpg_seat_links_pg import GUEST_NON_OWNERS as NON_OWNERS

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def test_a_save_point_copies_the_character_and_their_logs(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    char, camp, game, _ = await seeded(rpg)
    await rpg.add_log(OWNER, camp, char, log_entry("Owes Marr 200 Cr.", by="owner"))
    await rpg.save_character(OWNER, char, portrait_key="a" * 64)
    first = await rpg.add_snapshot(
        OWNER, char, kind="game_start", label="Before  the Lantern job", campaign_id=camp
    )
    assert first is not None
    snap = await rpg.snapshot(OWNER, char, first)
    assert snap is not None and snap.kind == "game_start" and not snap.pinned
    assert snap.label == "Before the Lantern job" and snap.campaign_id == camp
    assert snap.name == "Rook" and snap.sheet["name"] == "Rook"
    assert snap.story == {"drive": "pay the debt"} and snap.portrait_key == "a" * 64
    assert [e["text"] for e in snap.logs[str(camp)]] == ["Owes Marr 200 Cr."]
    # A seat's sheet stands in for the roster's while a game holds the character.
    seat = {**sheet(), "stress": 5}
    second = await rpg.add_snapshot(
        OWNER, char, kind="manual", label="Mid", sheet=seat, game_id=game
    )
    got = await rpg.snapshot(OWNER, char, second or 0)
    assert got is not None and got.sheet["stress"] == 5 and got.pinned and got.game_id == game
    assert [s.id for s in await rpg.snapshots(OWNER, char)] == [second, first]
    latest = await rpg.latest_snapshot(OWNER, char)
    assert latest is not None and latest.id == second
    # The picture a save point holds is kept, as a revert may bring it back.
    await rpg.save_character(OWNER, char, portrait_key="b" * 64)
    assert await rpg.portrait_in_use(OWNER, "a" * 64)
    assert await rpg.add_snapshot(OWNER, 999_999, kind="manual", label="x") is None
    # Pending dice never go into a save point.
    dealt = await rpg.add_snapshot(
        OWNER, char, kind="manual", label="Dealt", sheet={**sheet(), "roll": {"boards": [[1]]}}
    )
    got_dealt = await rpg.snapshot(OWNER, char, dealt or 0)
    assert got_dealt is not None and got_dealt.sheet["roll"] is None
    with pytest.raises(StoreError):
        await rpg.add_snapshot(OWNER, char, kind="whenever", label="x")
    assert await rpg.snapshot(OWNER, char + 1, first) is None
    assert await rpg.delete_snapshot(OWNER, char, first)
    assert not await rpg.delete_snapshot(OWNER, char, first)


async def test_the_oldest_automatic_save_points_drop_and_the_owner_s_are_capped(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    char, _, _, _ = await seeded(rpg)
    mine = await rpg.add_snapshot(OWNER, char, kind="manual", label="Keep")
    for i in range(SNAPSHOT_AUTO_KEEP + 3):
        await rpg.add_snapshot(OWNER, char, kind="healing", label=f"h{i}")
    kept = await rpg.snapshots(OWNER, char)
    auto = [s for s in kept if not s.pinned]
    assert len(auto) == SNAPSHOT_AUTO_KEEP and auto[-1].label == "h3"
    assert any(s.id == mine for s in kept)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.rpg_character_snapshots"
                " (character_id, kind, label, pinned, name, sheet)"
                " SELECT :ch, 'manual', 'm', true, 'Rook', '{}'::jsonb"
                " FROM generate_series(1, :n)"
            ),
            {"ch": char, "n": SNAPSHOT_PINNED_MAX - 1},
        )
    with pytest.raises(StoreError, match="delete one"):
        await rpg.add_snapshot(OWNER, char, kind="manual", label="One more")


async def test_a_revert_puts_the_character_back_and_can_be_undone(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    rpg = SqlRpg(maker)
    char, camp, game, _ = await seeded(rpg)
    await rpg.add_log(OWNER, camp, char, log_entry("Before.", by="owner"))
    saved = await rpg.add_snapshot(OWNER, char, kind="manual", label="Rich")
    assert saved is not None
    await rpg.save_character(
        OWNER, char, sheet={**sheet("Rook Vane"), "stress": 7}, story={"drive": "spend it"}
    )
    await rpg.add_log(OWNER, camp, char, log_entry("After.", by="seat"))
    # A game that is not done holds the sheet: no revert under it.
    await rpg.save_game(
        OWNER,
        game,
        state={"seats": [{"seat": "s1", "character_id": char, "sheet": sheet()}]},
        transcript=[],
        status="playing",
    )
    seated = await rpg.seated_sheet(OWNER, char)
    assert seated is not None and seated[0] == game and seated[1]["name"] == "Rook"
    with pytest.raises(SeatedError):
        await rpg.revert_character(OWNER, char, saved, label="x")
    # Done but not yet written back: the write-back would still land over a revert.
    held = {"seats": [{"seat": "s1", "character_id": char, "sheet": sheet()}], "table": {}}
    await rpg.save_game(OWNER, game, state=held, transcript=[], status="done")
    assert await rpg.seated_sheet(OWNER, char) is not None
    with pytest.raises(SeatedError):
        await rpg.revert_character(OWNER, char, saved, label="x")
    held["table"] = {"sheets_written": True}
    await rpg.save_game(OWNER, game, state=held, transcript=[], status="done")
    assert await rpg.seated_sheet(OWNER, char) is None
    undo = await rpg.revert_character(OWNER, char, saved, label="Before going back")
    assert undo is not None
    row = await rpg.character(OWNER, char)
    assert row is not None and row.name == "Rook" and row.sheet.get("stress") == 0
    assert row.story == {"drive": "pay the debt"}
    assert [e["text"] for e in await rpg.campaign_log(OWNER, camp, char) or []] == ["Before."]
    safety = await rpg.snapshot(OWNER, char, undo)
    assert safety is not None and safety.kind == "revert" and safety.name == "Rook Vane"
    assert [e["text"] for e in safety.logs[str(camp)]] == ["Before.", "After."]
    assert await rpg.revert_character(OWNER, char, undo, label="Undo")
    again = await rpg.character(OWNER, char)
    assert again is not None and again.name == "Rook Vane"
    assert len(await rpg.campaign_log(OWNER, camp, char) or []) == 2
    assert await rpg.revert_character(OWNER, char, 999_999, label="x") is None
    assert await rpg.revert_character(OWNER, 999_999, saved, label="x") is None


async def test_save_points_are_owner_only(maker: async_sessionmaker) -> None:  # noqa: F811
    rpg = SqlRpg(maker)
    char, _, _, _ = await seeded(rpg)
    saved = await rpg.add_snapshot(OWNER, char, kind="manual", label="Mine")
    assert saved is not None
    for ctx in NON_OWNERS:
        assert await rpg.snapshots(ctx, char) == [], ctx
        assert await rpg.snapshot(ctx, char, saved) is None, ctx
        assert await rpg.latest_snapshot(ctx, char) is None, ctx
        assert await rpg.add_snapshot(ctx, char, kind="manual", label="x") is None, ctx
        assert not await rpg.delete_snapshot(ctx, char, saved), ctx
        assert await rpg.revert_character(ctx, char, saved, label="x") is None, ctx
        async with scoped_session(maker, ctx) as session:
            got = await session.execute(text("SELECT count(*) FROM app.rpg_character_snapshots"))
            assert got.scalar_one() == 0, ctx
    assert len(await rpg.snapshots(OWNER, char)) == 1


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_a_non_owner_cannot_write_a_save_point(
    maker: async_sessionmaker,  # noqa: F811
    ctx: SessionContext,
) -> None:
    rpg = SqlRpg(maker)
    char, _, _, _ = await seeded(rpg)
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_character_snapshots"
                    " (character_id, kind, label, name, sheet)"
                    " VALUES (:ch, 'manual', 'x', 'x', '{}'::jsonb)"
                ),
                {"ch": char},
            )
