"""Migration 0286 against real Postgres: the ruleset on characters, campaigns and games, the book
corpus's search and its visibility, and the mandatory RLS isolation test for both new tables
(CLAUDE.md rule 3), a seat link's guest included. Invented text only."""

import contextlib
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.store import SqlRpg, StoreError
from jbrain.rpg.traveller.books import BOOKS_MAX, BookError, SqlBooks, make_book
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_rpg_seat_links_pg import GUEST_NON_OWNERS as NON_OWNERS

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SYSTEM_OWNER = SessionContext(principal_kind="owner")
TABLES = ("rpg_books", "rpg_book_sections")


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


RULES = make_book(
    {
        "book": "starwright",
        "title": "The Starwright Book",
        "visibility": "rules",
        "sections": [
            {
                "section": "Fold drives",
                "pages": "12-13",
                "text": "A fold drive moves a ship between systems in one week of folded time.",
            },
            {
                "section": "Hull welding",
                "pages": 40,
                "text": "Welders join hull plates in vacuum; a fold drive needs a sealed hull.",
            },
            {"section": "Trade", "pages": "70", "text": "Cargo is bought low and sold high."},
        ],
    }
)
ADVENTURE = make_book(
    {
        "book": "lost_beacon",
        "title": "The Lost Beacon",
        "visibility": "gm",
        "sections": [
            {
                "section": "The twist",
                "pages": "5",
                "text": "The beacon was a fold drive all along, and the patron lied.",
            }
        ],
    }
)


async def test_a_book_is_stored_whole_and_replaced_whole(maker: async_sessionmaker) -> None:
    books = SqlBooks(maker)
    row = await books.put(OWNER, RULES)
    assert (row.id, row.visibility, row.sections) == ("starwright", "rules", 3)
    assert row.chars == sum(len(s.text) for s in RULES.sections)
    smaller = make_book(
        {
            "book": "starwright",
            "title": "The Starwright Book, Revised",
            "visibility": "rules",
            "sections": [{"section": "Trade", "pages": "71", "text": "Buy low."}],
        }
    )
    again = await books.put(OWNER, smaller)
    assert again.sections == 1 and again.title == "The Starwright Book, Revised"
    assert await books.sections(OWNER, "starwright") == [("Trade", "71")]
    assert [b.id for b in await books.books(OWNER)] == ["starwright"]
    assert await books.delete(OWNER, "starwright")
    assert not await books.delete(OWNER, "starwright")
    async with scoped_session(maker, OWNER) as session:
        left = await session.execute(text("SELECT count(*) FROM app.rpg_book_sections"))
        assert left.scalar_one() == 0


async def test_search_ranks_by_section_and_reads_only_the_visibilities_asked(
    maker: async_sessionmaker,
) -> None:
    books = SqlBooks(maker)
    await books.put(OWNER, RULES)
    await books.put(OWNER, ADVENTURE)
    hits = await books.search(OWNER, "fold drive")
    # The section named for it ranks above the one that only mentions it, and the GM's book,
    # which holds the same words, is never read by default.
    assert [h.section for h in hits] == ["Fold drives", "Hull welding"]
    assert hits[0].pages == "12-13" and "**" in hits[0].snippet
    both = await books.search(OWNER, "fold drive", visibility=("rules", "gm"))
    assert {h.book for h in both} == {"starwright", "lost_beacon"}
    gm_only = await books.search(OWNER, "fold", visibility=("gm",), books=("lost_beacon",))
    assert [h.section for h in gm_only] == ["The twist"]
    assert await books.search(OWNER, "fold", books=("lost_beacon",)) == []
    assert await books.search(OWNER, '"fold drive" -welders') != []
    assert await books.search(OWNER, "   ") == []
    assert len(await books.search(OWNER, "fold", limit=1)) == 1
    with pytest.raises(BookError):
        await books.search(OWNER, "fold", visibility=("everyone",))


async def test_the_rules_books_read_whole_never_the_gms(maker: async_sessionmaker) -> None:
    books = SqlBooks(maker)
    await books.put(OWNER, RULES)
    await books.put(OWNER, ADVENTURE)
    whole = await books.whole(OWNER)
    assert [b.id for b in whole] == ["starwright"]
    assert [s.section for s in whole[0].sections] == ["Fold drives", "Hull welding", "Trade"]
    assert whole[0].sections[1].pages == "40"
    bare = await books.whole(OWNER, bodies=False)
    assert [s.section for s in bare[0].sections] == ["Fold drives", "Hull welding", "Trade"]
    assert all(s.text == "" for s in bare[0].sections)
    both = await books.whole(OWNER, visibility=("rules", "gm"))
    assert [b.id for b in both] == ["lost_beacon", "starwright"]
    for ctx in NON_OWNERS:
        assert await books.whole(ctx) == []


async def test_a_section_is_read_by_name_within_its_visibility(maker: async_sessionmaker) -> None:
    books = SqlBooks(maker)
    await books.put(OWNER, RULES)
    await books.put(OWNER, ADVENTURE)
    got = await books.section(OWNER, "starwright", "  FOLD   drives ")
    assert got is not None and got.pages == "12-13" and got.text.startswith("A fold drive")
    assert await books.section(OWNER, "lost_beacon", "The twist") is None
    hidden = await books.section(OWNER, "lost_beacon", "The twist", visibility=("gm",))
    assert hidden is not None and "patron lied" in hidden.text
    assert await books.sections(OWNER, "lost_beacon") == []
    assert await books.sections(OWNER, "lost_beacon", visibility=("gm",)) == [("The twist", "5")]


async def test_the_corpus_is_capped_and_a_section_name_finds_one_section(
    maker: async_sessionmaker,
) -> None:
    books = SqlBooks(maker)
    for i in range(BOOKS_MAX):
        await books.put(OWNER, make_book({**_raw(RULES), "book": f"book_{i:02d}"}))
    with pytest.raises(BookError, match="at most"):
        await books.put(OWNER, RULES)
    # A book already there is replaced even at the cap.
    await books.put(OWNER, make_book({**_raw(RULES), "book": "book_00", "title": "Again"}))
    async with scoped_session(maker, OWNER) as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO app.rpg_book_sections (book, ord, section, pages, body)"
                    " VALUES ('book_00', 99, 'FOLD DRIVES', '1', 'x')"
                )
            )


def _raw(book: object) -> dict:
    return {
        "book": book.id,  # type: ignore[attr-defined]
        "title": book.title,  # type: ignore[attr-defined]
        "visibility": book.visibility,  # type: ignore[attr-defined]
        "sections": [
            {"section": s.section, "pages": s.pages, "text": s.text}
            for s in book.sections  # type: ignore[attr-defined]
        ],
    }


async def test_a_game_runs_on_its_campaigns_ruleset(maker: async_sessionmaker) -> None:
    rpg = SqlRpg(maker)
    fitd = await rpg.add_character(OWNER, sheet={"name": "Rook"}, story={})
    ash = await rpg.add_character(OWNER, sheet={"name": "Ash"}, story={}, ruleset="traveller")
    assert (await rpg.character(OWNER, fitd)).ruleset == "fitd"  # type: ignore[union-attr]
    assert (await rpg.character(OWNER, ash)).ruleset == "traveller"  # type: ignore[union-attr]
    assert {c.ruleset for c in await rpg.characters(OWNER)} == {"fitd", "traveller"}
    camp = await rpg.add_campaign(
        OWNER, setting="far_lanes", title="Lanes", state={}, ruleset="traveller"
    )
    assert (await rpg.campaign(OWNER, camp)).ruleset == "traveller"  # type: ignore[union-attr]
    assert [c.ruleset for c in await rpg.campaigns(OWNER)] == ["traveller"]
    game = await rpg.add_game(OWNER, camp, kind="starter", title="First", state={})
    assert (await rpg.game(OWNER, game)).ruleset == "traveller"  # type: ignore[union-attr]
    assert [g.ruleset for g in await rpg.games(OWNER, camp)] == ["traveller"]
    with pytest.raises(StoreError, match="ruleset is one of"):
        await rpg.add_character(OWNER, sheet={"name": "X"}, story={}, ruleset="gurps")
    with pytest.raises(StoreError, match="ruleset is one of"):
        await rpg.add_campaign(OWNER, setting="x", title="x", state={}, ruleset="gurps")
    async with scoped_session(maker, OWNER) as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text("UPDATE app.rpg_games SET ruleset = 'gurps' WHERE id = :g"), {"g": game}
            )


async def test_the_book_tables_are_owner_only(maker: async_sessionmaker) -> None:
    books = SqlBooks(maker)
    await books.put(OWNER, RULES)
    await books.put(OWNER, ADVENTURE)
    for ctx in NON_OWNERS:
        assert await books.books(ctx) == [], ctx
        assert await books.search(ctx, "fold", visibility=("rules", "gm")) == [], ctx
        assert await books.section(ctx, "starwright", "Trade") is None, ctx
        assert not await books.delete(ctx, "starwright"), ctx
        for table in TABLES:
            async with scoped_session(maker, ctx) as session:
                got = await session.execute(text(f"SELECT count(*) FROM app.{table}"))
                assert got.scalar_one() == 0, (table, ctx)
    assert len(await books.books(OWNER)) == 2


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_a_non_owner_cannot_write_the_book_tables(
    maker: async_sessionmaker, ctx: SessionContext
) -> None:
    books = SqlBooks(maker)
    await books.put(OWNER, RULES)
    with pytest.raises((DBAPIError, BookError)):
        await books.put(ctx, ADVENTURE)
    with contextlib.suppress(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_book_sections (book, ord, section, pages, body)"
                    " VALUES ('starwright', 50, 'Sneaked', '1', 'x')"
                )
            )
    async with scoped_session(maker, OWNER) as session:
        got = await session.execute(text("SELECT count(*) FROM app.rpg_book_sections"))
        assert got.scalar_one() == len(RULES.sections)
