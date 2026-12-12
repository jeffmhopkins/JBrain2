"""Migrations 0281-0282 against real Postgres: the roster, campaigns, games and GM notes, and the
mandatory RLS isolation test for each table (CLAUDE.md rule 3)."""

import contextlib
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.engine import new_character
from jbrain.rpg.store import CHAR_LOG_MAX, MissingCampaignError, SqlRpg, StoreError, log_entry
from jbrain.rpg.tuning import Tuning
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SYSTEM_OWNER = SessionContext(principal_kind="owner")
TABLES = ("rpg_characters", "rpg_campaigns", "rpg_campaign_characters", "rpg_games", "rpg_gm_notes")


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, SYSTEM_OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_campaigns"))
        await session.execute(text("DELETE FROM app.rpg_characters"))
    yield made
    await engine.dispose()


def sheet(name: str = "Rook") -> dict:
    return new_character(
        name, "Pilot", {"fly": 2, "scan": 2, "sneak": 2, "charm": 1}, ("Pilot",)
    ).to_dict()


async def seeded(rpg: SqlRpg) -> tuple[int, int, int, int]:
    char = await rpg.add_character(OWNER, sheet=sheet(), story={"drive": "pay the debt"})
    camp = await rpg.add_campaign(
        OWNER, setting="kestrel_reach", title="Debts", state={"ship": {"name": "The Magpie"}}
    )
    await rpg.enrol(OWNER, camp, char)
    game = await rpg.add_game(OWNER, camp, kind="starter", title="The Lantern job", state={})
    note = await rpg.add_note(OWNER, camp, kind="npc", body={"name": "Ivo"}, game=game)
    return char, camp, game, note


async def test_a_character_outlives_its_games_and_carries_its_changes(
    maker: async_sessionmaker,
) -> None:
    rpg = SqlRpg(maker)
    char, camp, game, _ = await seeded(rpg)
    changed = {**sheet("Rook Vance"), "stress": 4}
    assert await rpg.save_character(OWNER, char, sheet=changed, portrait_key="rpg/1.webp")
    got = await rpg.character(OWNER, char)
    assert got is not None and got.name == "Rook Vance" and got.sheet["stress"] == 4
    assert got.story == {"drive": "pay the debt"} and got.portrait_key == "rpg/1.webp"
    assert [c.id for c in await rpg.characters(OWNER)] == [char]
    # Deleting the campaign takes its games and notes, never the character.
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_campaigns WHERE id = :c"), {"c": camp})
    assert await rpg.game(OWNER, game) is None
    assert await rpg.character(OWNER, char) is not None
    assert await rpg.delete_character(OWNER, char)
    assert await rpg.character(OWNER, char) is None


async def test_a_campaign_enrols_characters_and_moves_through_its_stages(
    maker: async_sessionmaker,
) -> None:
    rpg = SqlRpg(maker)
    char, camp, _, _ = await seeded(rpg)
    await rpg.enrol(OWNER, camp, char)
    got = await rpg.campaign(OWNER, camp)
    assert got is not None and got.character_ids == (char,) and got.stage == "early"
    with pytest.raises(StoreError, match="An early-stage campaign starts starter"):
        await rpg.add_game(OWNER, camp, kind="one_off", title="x", state={})
    assert await rpg.save_campaign(OWNER, camp, stage="mid", state={"heat": 2})
    await rpg.add_game(OWNER, camp, kind="one_off", title="Quick job", state={})
    with pytest.raises(StoreError, match="stage"):
        await rpg.save_campaign(OWNER, camp, stage="epilogue")
    with pytest.raises(StoreError, match="no such campaign"):
        await rpg.add_game(OWNER, camp + 1000, kind="starter", title="x", state={})
    empty = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="Empty", state={})
    got_empty = await rpg.campaign(OWNER, empty)
    assert got_empty is not None and got_empty.character_ids == ()
    assert await rpg.campaign(OWNER, camp + 1000) is None


async def test_a_game_made_as_its_campaign_is_deleted_is_missing_not_a_crash(
    maker: async_sessionmaker,
) -> None:
    rpg = SqlRpg(maker)
    camp = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="Gone", state={})
    found = await rpg.campaign(OWNER, camp)

    async def still_there(*_: object) -> object:
        return found

    # The delete lands between the stage check and the insert.
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_campaigns WHERE id = :c"), {"c": camp})
    rpg.campaign = still_there  # type: ignore[method-assign]
    with pytest.raises(MissingCampaignError):
        await rpg.add_game(OWNER, camp, kind="starter", title="Late", state={})
    rpg.campaign = SqlRpg(maker).campaign  # type: ignore[method-assign]
    with pytest.raises(MissingCampaignError):
        await rpg.add_game(OWNER, camp, kind="starter", title="Late", state={})


async def test_a_game_is_rewritten_as_it_runs(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    line = {"who": "gm", "text": "The reactor ticks\x00 \ud800"}
    assert await rpg.save_game(
        OWNER, game, state={"clocks": []}, transcript=[line], status="waiting", sessions=1
    )
    got = await rpg.game(OWNER, game)
    assert got is not None and got.status == "waiting" and got.sessions == 1
    assert got.transcript == [{"who": "gm", "text": "The reactor ticks ?"}]
    listed = await rpg.games(OWNER, camp)
    assert [g.id for g in listed] == [game] and listed[0].transcript is None
    with pytest.raises(StoreError, match="status"):
        await rpg.save_game(OWNER, game, state={}, transcript=[], status="exploded")


async def test_gm_notes_are_kept_by_kind(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    _, camp, _, note = await seeded(rpg)
    await rpg.add_note(OWNER, camp, kind="thread", body={"title": "The voices"})
    assert [n.id for n in await rpg.notes(OWNER, camp, "npc")] == [note]
    assert len(await rpg.notes(OWNER, camp)) == 2
    assert (await rpg.notes(OWNER, camp))[0].visibility == "gm"
    with pytest.raises(StoreError, match="note is one of"):
        await rpg.add_note(OWNER, camp, kind="secret", body={})
    with pytest.raises(StoreError, match="visibility"):
        await rpg.add_note(OWNER, camp, kind="note", body={}, visibility="everyone")
    # A note can only point at one of its own campaign's games.
    other = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="Other", state={})
    foreign = await rpg.add_game(OWNER, other, kind="starter", title="x", state={})
    with pytest.raises(DBAPIError):
        await rpg.add_note(OWNER, camp, kind="note", body={}, game=foreign)
    with pytest.raises(StoreError, match="needs a name"):
        await rpg.add_character(OWNER, sheet={"name": " "}, story={})


async def test_every_rpg_table_is_owner_only(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    char, camp, game, _ = await seeded(rpg)
    for ctx in NON_OWNERS:
        assert await rpg.character(ctx, char) is None, ctx
        assert await rpg.characters(ctx) == [], ctx
        assert await rpg.campaign(ctx, camp) is None, ctx
        assert await rpg.game(ctx, game) is None, ctx
        assert await rpg.games(ctx, camp) == [], ctx
        assert await rpg.notes(ctx, camp) == [], ctx
        assert not await rpg.save_character(ctx, char, sheet=sheet("Hijacked"))
        assert not await rpg.save_game(ctx, game, state={}, transcript=[], status="done")
        assert not await rpg.save_campaign(ctx, camp, stage="end")
        assert not await rpg.delete_character(ctx, char)
        for table in TABLES:
            async with scoped_session(maker, ctx) as session:
                got = await session.execute(text(f"SELECT count(*) FROM app.{table}"))
                assert got.scalar_one() == 0, (table, ctx)
    still = await rpg.character(OWNER, char)
    assert still is not None and still.name == "Rook"
    kept = await rpg.game(OWNER, game)
    assert kept is not None and kept.status == "setup"


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_a_non_owner_cannot_write_any_rpg_table(
    maker: async_sessionmaker, ctx: SessionContext
) -> None:
    rpg = SqlRpg(maker)
    _, camp, _, _ = await seeded(rpg)
    with pytest.raises(DBAPIError):
        await rpg.add_character(ctx, sheet=sheet(), story={})
    with pytest.raises(DBAPIError):
        await rpg.add_campaign(ctx, setting="kestrel_reach", title="x", state={})
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_games (campaign_id, kind, title)"
                    " VALUES (:c, 'starter', 'x')"
                ),
                {"c": camp},
            )
    with pytest.raises(DBAPIError):
        await rpg.add_note(ctx, camp, kind="note", body={})


async def test_a_character_keeps_a_log_per_campaign(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    char, camp, _, _ = await seeded(rpg)
    other = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="Other", state={})
    assert await rpg.campaign_log(OWNER, camp, char) == []
    assert await rpg.campaign_log(OWNER, other, char) is None  # not enrolled there
    assert not await rpg.add_log(OWNER, other, char, log_entry("x", by="owner"))
    first = log_entry("Owes Marr 200 Cr.", by="owner")
    assert await rpg.add_log(OWNER, camp, char, first)
    assert await rpg.add_log(OWNER, camp, char, log_entry("Met Ivo.", by="seat", game=3))
    seen = await rpg.campaign_log(OWNER, camp, char)
    assert seen is not None and [e["text"] for e in seen] == ["Owes Marr 200 Cr.", "Met Ivo."]
    assert seen[1]["game"] == 3 and seen[1]["by"] == "seat"
    # An edit against the log as read lands; one against an older read does not.
    assert await rpg.save_log(OWNER, camp, char, seen[1:], seen=seen)
    assert not await rpg.save_log(OWNER, camp, char, [], seen=seen)
    for ctx in NON_OWNERS:
        assert await rpg.campaign_log(ctx, camp, char) is None, ctx
        assert not await rpg.add_log(ctx, camp, char, first), ctx
        assert not await rpg.save_log(ctx, camp, char, [], seen=seen[1:]), ctx
    assert [e["text"] for e in await rpg.campaign_log(OWNER, camp, char) or []] == ["Met Ivo."]


async def test_a_full_campaign_log_drops_its_oldest_line(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    char, camp, _, _ = await seeded(rpg)
    full = [{"at": "t", "by": "seat", "text": f"n{i}"} for i in range(CHAR_LOG_MAX)]
    assert await rpg.save_log(OWNER, camp, char, full, seen=[])
    assert await rpg.add_log(OWNER, camp, char, log_entry("newest", by="owner"))
    got = await rpg.campaign_log(OWNER, camp, char) or []
    assert len(got) == CHAR_LOG_MAX
    assert got[0]["text"] == "n1" and got[-1]["text"] == "newest"


async def test_a_campaign_log_is_always_an_array(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    char, camp, _, _ = await seeded(rpg)
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, OWNER) as session:
            await session.execute(
                text(
                    "UPDATE app.rpg_campaign_characters SET log = '{}'::jsonb"
                    " WHERE campaign_id = :c AND character_id = :ch"
                ),
                {"c": camp, "ch": char},
            )


# ---------- migration 0282: hidden rolls, intakes and the roll log ----------

R2_TABLES = ("rpg_hidden_rolls", "rpg_intakes")


async def seed_r2(maker: async_sessionmaker, game: int) -> None:
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.rpg_hidden_rolls (game_id, pending_id, boards)"
                " VALUES (:g, 'p1', CAST('[[3, 1, 6, 2, 5, 4]]' AS jsonb))"
            ),
            {"g": game},
        )
        await session.execute(
            text("INSERT INTO app.rpg_intakes (setting) VALUES ('kestrel_reach')")
        )


async def test_a_roll_log_note_is_a_kind_of_its_own(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    logged = await rpg.add_note(
        OWNER, camp, kind="roll_log", body={"seat": "s2", "dice": [4, 2]}, game=game
    )
    assert [n.id for n in await rpg.notes(OWNER, camp, "roll_log")] == [logged]


async def test_an_aside_is_a_kind_of_its_own_on_its_game(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    kept = await rpg.add_note(OWNER, camp, kind="aside", body={"q": "How?", "a": "So."}, game=game)
    assert [n.id for n in await rpg.game_notes(OWNER, game, "aside")] == [kept]


async def test_a_game_reads_its_own_facts_and_the_campaign_s_kept_ones(
    maker: async_sessionmaker,
) -> None:
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    own = await rpg.add_note(
        OWNER, camp, kind="fact", body={"key": "door", "value": "shut"}, game=game
    )
    kept = await rpg.add_note(
        OWNER, camp, kind="fact", body={"key": "debt", "value": "Cr500", "keep": True}
    )
    await rpg.add_note(OWNER, camp, kind="fact", body={"key": "old", "value": "gone"})
    assert [n.id for n in await rpg.facts(OWNER, camp, game)] == [own, kept]


async def test_an_adventure_record_is_a_kind_of_its_own(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    _, camp, _, _ = await seeded(rpg)
    kept = await rpg.add_note(OWNER, camp, kind="adventure", body={"chapter": "open", "read": []})
    assert [n.id for n in await rpg.notes(OWNER, camp, "adventure")] == [kept]


async def test_a_pending_roll_deals_one_set_of_boards_and_goes_with_its_game(
    maker: async_sessionmaker,
) -> None:
    rpg = SqlRpg(maker)
    _, camp, game, _ = await seeded(rpg)
    await seed_r2(maker, game)
    with pytest.raises(DBAPIError):
        await seed_r2(maker, game)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_games WHERE id = :g"), {"g": game})
        left = await session.execute(text("SELECT count(*) FROM app.rpg_hidden_rolls"))
        assert left.scalar_one() == 0
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO app.rpg_hidden_rolls (game_id, pending_id, boards)"
                    " VALUES (:g, 'p2', '[]')"
                ),
                {"g": game},
            )


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_hidden_rolls_and_intakes_are_owner_only(
    maker: async_sessionmaker, ctx: SessionContext
) -> None:
    rpg = SqlRpg(maker)
    _, _, game, _ = await seeded(rpg)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_intakes"))
    await seed_r2(maker, game)
    for table in R2_TABLES:
        async with scoped_session(maker, ctx) as session:
            got = await session.execute(text(f"SELECT count(*) FROM app.{table}"))
            assert got.scalar_one() == 0, (table, ctx)
        async with scoped_session(maker, ctx) as session:
            got = await session.execute(text(f"UPDATE app.{table} SET created_at = now()"))
            assert not getattr(got, "rowcount", 0), (table, ctx)
        async with scoped_session(maker, ctx) as session:
            got = await session.execute(text(f"DELETE FROM app.{table}"))
            assert not getattr(got, "rowcount", 0), (table, ctx)
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_hidden_rolls (game_id, pending_id, boards)"
                    " VALUES (:g, 'x', '[]')"
                ),
                {"g": game},
            )
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(text("INSERT INTO app.rpg_intakes (setting) VALUES ('x')"))
    async with scoped_session(maker, OWNER) as session:
        for table in R2_TABLES:
            got = await session.execute(text(f"SELECT count(*) FROM app.{table}"))
            assert got.scalar_one() == 1, table


async def test_the_runner_reads_and_writes_by_game(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    _, camp, game, note = await seeded(rpg)
    assert await rpg.save_note(OWNER, note, body={"name": "Ivo", "wants": "the vault"})
    assert await rpg.save_note(OWNER, note, visibility="table")
    got = (await rpg.notes(OWNER, camp, "npc"))[0]
    assert got.body["wants"] == "the vault" and got.visibility == "table"
    with pytest.raises(StoreError, match="visibility"):
        await rpg.save_note(OWNER, note, visibility="everyone")
    for i in range(3):
        await rpg.add_note(OWNER, camp, kind="roll_log", body={"i": i}, game=game)
    logged = await rpg.game_notes(OWNER, game, "roll_log", limit=2)
    assert [n.body["i"] for n in logged] == [1, 2]
    await rpg.save_game(OWNER, game, state={}, transcript=[], status="done")
    assert [g.id for g in await rpg.unwritten_games(OWNER)] == [game]
    await rpg.save_game(
        OWNER, game, state={"table": {"written_back": True}}, transcript=[], status="done"
    )
    assert await rpg.unwritten_games(OWNER) == []
    await rpg.save_game(OWNER, game, state={}, transcript=[], status="playing")
    assert [g.id for g in await rpg.games_in(OWNER, "playing")] == [game]
    assert [g.id for g in await rpg.all_games(OWNER)] == [game]
    # Boards are dealt once per pending roll: a second deal returns the first.
    first = await rpg.deal_boards(OWNER, game, "p1", [[1, 2, 3, 4, 5, 6]])
    again = await rpg.deal_boards(OWNER, game, "p1", [[6, 5, 4, 3, 2, 1]])
    assert first == again == [[1, 2, 3, 4, 5, 6]]
    assert await rpg.save_picks(OWNER, game, "p1", [3])
    assert await rpg.boards(OWNER, game, "p1") == ([[1, 2, 3, 4, 5, 6]], [3])
    assert await rpg.boards(OWNER, game, "p2") is None
    for ctx in NON_OWNERS:
        assert await rpg.boards(ctx, game, "p1") is None
        assert not await rpg.save_picks(ctx, game, "p1", [1])
        assert not await rpg.save_note(ctx, note, body={})
        assert await rpg.game_notes(ctx, game, "roll_log") == []
        assert await rpg.games_in(ctx, "playing") == []
        assert await rpg.all_games(ctx) == []
        assert await rpg.unwritten_games(ctx) == []
        assert not await rpg.delete_game(ctx, game)
    await rpg.clear_boards(OWNER, game)
    assert await rpg.boards(OWNER, game, "p1") is None
    assert await rpg.delete_game(OWNER, game)
    assert await rpg.game(OWNER, game) is None


async def test_a_read_only_transaction_cannot_see_a_pending_roll_s_boards(
    maker: async_sessionmaker,
) -> None:
    # The debug SQL console's transactions are read-only (migration 0283).
    rpg = SqlRpg(maker)
    _, _, game, _ = await seeded(rpg)
    await rpg.deal_boards(OWNER, game, "p1", [[4, 1, 6, 2, 5, 3]])
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        got = await session.execute(text("SELECT count(*) FROM app.rpg_hidden_rolls"))
        assert got.scalar_one() == 0
    assert await rpg.boards(OWNER, game, "p1") == ([[4, 1, 6, 2, 5, 3]], [])


async def test_live_tuning_round_trips_resets_and_is_owner_only(
    maker: async_sessionmaker,
) -> None:
    rpg = SqlRpg(maker)
    await rpg.set_tuning(OWNER, Tuning({}, {}))
    assert await rpg.tuning(OWNER) == Tuning({}, {})
    tuned = Tuning({"gm": "You are the game master. Keep every turn short."}, {"speech_max": 200})
    await rpg.set_tuning(OWNER, tuned)
    assert await rpg.tuning(OWNER) == tuned
    for ctx in NON_OWNERS:
        assert await rpg.tuning(ctx) == Tuning({}, {}), ctx
        with contextlib.suppress(DBAPIError):
            await rpg.set_tuning(ctx, Tuning({}, {"speech_max": 61}))
        with contextlib.suppress(DBAPIError):
            await rpg.set_tuning(ctx, Tuning({}, {}))
    assert await rpg.tuning(OWNER) == tuned
    await rpg.set_tuning(OWNER, Tuning({}, {}))
    assert await rpg.tuning(OWNER) == Tuning({}, {})
