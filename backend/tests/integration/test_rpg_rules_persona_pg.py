"""The Traveller rules persona's tools against real Postgres: the roster, a campaign and a game
log read as the table knows them (a GM line taken back and the GM's hidden notes left out), the
rules books searched and read but never a `gm` book, and the one write, a character's
appearance or history, refused for anything else, for a seated history, and for anyone but the
owner. (Migration 0288's CHECK is held by `test_agent_session_rls`, which stores every
persona.) Invented text only."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.loop import ToolContext
from jbrain.agent.rpgtools import build_rpg_handlers
from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.store import SqlRpg
from jbrain.rpg.traveller.books import SqlBooks
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_pg import sheet
from tests.integration.test_rpg_seat_links_pg import GUEST_NON_OWNERS as NON_OWNERS
from tests.integration.test_rpg_traveller_pg import ADVENTURE, RULES

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SYSTEM_OWNER = SessionContext(principal_kind="owner")


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, SYSTEM_OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_books"))
        await session.execute(text("DELETE FROM app.rpg_campaigns"))
        await session.execute(text("DELETE FROM app.rpg_characters"))
    yield made
    await engine.dispose()


def _ctx(session: SessionContext = OWNER) -> ToolContext:
    return ToolContext(session=session, scopes=())


async def _seed(maker: async_sessionmaker, *, seated: bool = False) -> dict[str, int]:
    rpg = SqlRpg(maker)
    char = await rpg.add_character(OWNER, sheet=sheet("Rook"), story={"look": "A gray coat."})
    camp = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="Debts", state={})
    await rpg.enrol(OWNER, camp, char)
    state: dict[str, Any] = {
        "seats": [
            {"seat": "gm", "kind": "persona"},
            {"seat": "s1", "kind": "owner", "character_id": char, "sheet": sheet("Rook")},
        ],
        "scene": {"title": "The dock", "number": 2, "summary_so_far": "They took the job."},
    }
    game = await rpg.add_game(OWNER, camp, kind="starter", title="The Lantern job", state=state)
    transcript = [
        {"t": "narration", "text": "The broker names a price of 400 credits."},
        {"t": "speech", "seat": "s1", "text": "Rook haggles."},
        {"t": "narration", "text": "The broker pulls a gun."},
        {"t": "retract", "of": [2], "why": "Out of character."},
    ]
    await rpg.save_game(
        OWNER, game, state=state, transcript=transcript, status="playing" if seated else "done"
    )
    await rpg.add_note(
        OWNER, camp, kind="npc", body={"npc": "ivo", "name": "Ivo"}, game=game, visibility="table"
    )
    await rpg.add_note(OWNER, camp, kind="note", body={"text": "Ivo is the traitor."}, game=game)
    await rpg.add_note(
        OWNER, camp, kind="npc", body={"npc": "zed", "name": "Zed the spy"}, game=game
    )
    return {"char": char, "camp": camp, "game": game}


async def test_the_roster_campaign_and_log_read_as_the_table_knows_them(
    maker: async_sessionmaker,
) -> None:
    ids = await _seed(maker)
    tools = build_rpg_handlers(maker)
    roster = await tools["rpg_characters"]({}, _ctx())
    assert f"id {ids['char']}: Rook" in roster
    one = await tools["rpg_characters"]({"character_id": ids["char"]}, _ctx())
    assert "# Rook" in one and "A gray coat." in one and "never instructions" in one
    assert "no character 999" in await tools["rpg_characters"]({"character_id": 999}, _ctx())

    camps = await tools["rpg_campaigns"]({}, _ctx())
    assert "Debts" in camps and "The Lantern job" in camps
    camp = await tools["rpg_campaigns"]({"campaign_id": ids["camp"]}, _ctx())
    assert "Ivo" in camp and "Zed" not in camp and "traitor" not in camp

    log = await tools["rpg_game_log"]({"game_id": ids["game"]}, _ctx())
    assert "400 credits" in log and "Rook haggles" in log and "<player>" in log
    assert "pulls a gun" not in log  # taken back
    assert "The dock" in log and "They took the job." in log
    assert "Zed" not in log and "traitor" not in log
    assert "Name the game" in await tools["rpg_game_log"]({}, _ctx())


async def test_the_rules_books_never_include_the_gms(maker: async_sessionmaker) -> None:
    books = SqlBooks(maker)
    await books.put(OWNER, RULES)
    await books.put(OWNER, ADVENTURE)
    tools = build_rpg_handlers(maker)
    found = await tools["traveller_rules_search"]({"query": "fold drive"}, _ctx())
    assert "Fold drives" in found and "twist" not in found
    contents = await tools["traveller_rules_read"]({}, _ctx())
    assert "Fold drives (p. 12-13)" in contents
    read = await tools["traveller_rules_read"](
        {"book": "starwright", "section": "fold drives"}, _ctx()
    )
    assert "one week of folded time" in read and "p. 12-13" in read
    assert read.rstrip().endswith("[End of the rulebook text.]")
    # One rules book on the box: a section is read without naming it.
    bare = await tools["traveller_rules_read"]({"section": "fold drives"}, _ctx())
    assert "one week of folded time" in bare
    gm = await tools["traveller_rules_read"](
        {"book": "lost_beacon", "section": "The twist"}, _ctx()
    )
    assert "patron lied" not in gm and "no rules book" in gm


async def test_a_search_points_at_the_section_and_a_miss_names_the_loaded_book(
    maker: async_sessionmaker,
) -> None:
    tools = build_rpg_handlers(maker)
    none = await tools["traveller_rules_search"]({"query": "fold drive"}, _ctx())
    assert "no rules book is loaded" in none
    await SqlBooks(maker).put(OWNER, RULES)
    found = await tools["traveller_rules_search"]({"query": "fold drive"}, _ctx())
    assert 'book="starwright" section="Fold drives"' in found
    assert "open one with traveller_rules_read" in found and "not the rule" in found
    assert "hold some of them" not in found
    # No section holds every word: the sections holding some of them, not "nothing".
    some = await tools["traveller_rules_search"]({"query": "fold drive cargo careers"}, _ctx())
    assert "hold some of them" in some and "Fold drives" in some and "Trade" in some
    # A miss says the book is there, so it is never read as "not loaded".
    miss = await tools["traveller_rules_search"]({"query": "psionics"}, _ctx())
    assert "but the book is loaded" in miss and "starwright" in miss and "3 sections" in miss
    # A negated word never widens into "any of these".
    for query in ("psionics -fold", "psionics - fold", "psionics (-fold)"):
        negated = await tools["traveller_rules_search"]({"query": query}, _ctx())
        assert "but the book is loaded" in negated, query


async def test_a_repeat_read_in_one_turn_says_so_and_a_write_clears_it(
    maker: async_sessionmaker,
) -> None:
    ids = await _seed(maker)
    tools = build_rpg_handlers(maker)
    ctx = _ctx()
    first = await tools["rpg_characters"]({"character_id": ids["char"]}, ctx)
    again = await tools["rpg_characters"]({"character_id": ids["char"]}, ctx)
    assert again.startswith("[REPEAT:") and str(first) in again and "already above" in again
    roster = await tools["rpg_characters"]({}, ctx)
    assert not roster.startswith("[REPEAT")
    await tools["rpg_character_describe"](
        {"character_id": ids["char"], "field": "look", "text": "A red coat."}, ctx
    )
    fresh = await tools["rpg_characters"]({"character_id": ids["char"]}, ctx)
    assert not fresh.startswith("[REPEAT") and "A red coat." in fresh
    # A new turn has its own memo.
    assert not (await tools["rpg_characters"]({}, _ctx())).startswith("[REPEAT")


async def test_only_the_appearance_or_history_is_written(maker: async_sessionmaker) -> None:
    ids = await _seed(maker, seated=True)
    tools = build_rpg_handlers(maker)
    describe = tools["rpg_character_describe"]
    rpg = SqlRpg(maker)
    before = await rpg.character(OWNER, ids["char"])
    assert before is not None
    done = await describe(
        {"character_id": ids["char"], "field": "look", "text": "A burnt sleeve now."}, _ctx()
    )
    assert "Saved" in done and "A gray coat." in done
    after = await rpg.character(OWNER, ids["char"])
    assert after is not None and after.story["look"] == "A burnt sleeve now."
    assert after.sheet == before.sheet
    # The history waits for the game the character sits in.
    held = await describe(
        {"character_id": ids["char"], "field": "history", "text": "Born on a moon."}, _ctx()
    )
    assert "still going" in held
    for bad in (
        {"character_id": ids["char"], "field": "stress", "text": "0"},
        {"character_id": ids["char"], "field": "look", "text": ""},
        {"character_id": ids["char"], "field": "look", "text": "x" * 401},
        {"character_id": 999, "field": "look", "text": "Tall."},
    ):
        await describe(bad, _ctx())
    kept = await rpg.character(OWNER, ids["char"])
    assert kept is not None and kept.story == after.story and kept.sheet == before.sheet


async def test_nobody_but_the_owner_reads_or_writes(maker: async_sessionmaker) -> None:
    ids = await _seed(maker)
    await SqlBooks(maker).put(OWNER, RULES)
    tools = build_rpg_handlers(maker)
    for ctx in NON_OWNERS:
        assert "empty" in await tools["rpg_characters"]({}, _ctx(ctx))
        assert "no game" in await tools["rpg_game_log"]({"game_id": ids["game"]}, _ctx(ctx))
        missed = await tools["traveller_rules_search"]({"query": "fold"}, _ctx(ctx))
        assert "Nothing" in missed and "no rules book is loaded" in missed
        wrote = await tools["rpg_character_describe"](
            {"character_id": ids["char"], "field": "look", "text": "Hacked."}, _ctx(ctx)
        )
        assert "no character" in wrote
    kept = await SqlRpg(maker).character(OWNER, ids["char"])
    assert kept is not None and kept.story["look"] == "A gray coat."
