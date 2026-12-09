"""Migration 0285 against real Postgres: seat share links and guest moves, and the RLS isolation
that makes a guest's context the firewall (SCIFI_RPG_PLAN §3b; CLAUDE.md rule 3).

A guest's context reads its own live link and inserts a move for that link's game and seat.
Everything else (other links, other games, GM notes, hidden rolls, intakes, the roster, its
own moves read back) is shut at the database, whatever SQL runs under it."""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, rpg_seat_context, scoped_session
from jbrain.rpg.engine import new_character
from jbrain.rpg.seat_links import (
    LinkDeadError,
    MoveGoneError,
    OutOfTurnsError,
    SeatBusyError,
    SeatLink,
    SqlSeatLinks,
    token_hash,
)
from jbrain.rpg.store import SqlRpg
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SYSTEM_OWNER = SessionContext(principal_kind="owner")
# Every table a guest must not reach, beside the two of its own.
FIREWALLED = (
    "rpg_games",
    "rpg_gm_notes",
    "rpg_hidden_rolls",
    "rpg_intakes",
    "rpg_characters",
    "rpg_campaigns",
    "rpg_campaign_characters",
    "rpg_books",
    "rpg_book_sections",
    "settings",
)
GUEST_NON_OWNERS = [*NON_OWNERS, rpg_seat_context(token_hash("not-a-real-token"))]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, SYSTEM_OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_campaigns"))
        await session.execute(text("DELETE FROM app.rpg_characters"))
        await session.execute(text("DELETE FROM app.rpg_intakes"))
    yield made
    await engine.dispose()


def sheet(name: str) -> dict:
    return new_character(
        name, "Pilot", {"fly": 2, "scan": 2, "sneak": 2, "charm": 1}, ("Pilot",)
    ).to_dict()


async def world(maker: async_sessionmaker) -> tuple[SqlRpg, int, int]:
    """Two games in one campaign, each with a GM note of each visibility, a hidden roll, and
    an intake in progress."""
    rpg = SqlRpg(maker)
    a = await rpg.add_character(OWNER, sheet=sheet("Rook"), story={"drive": "secret past"})
    b = await rpg.add_character(OWNER, sheet=sheet("Vex"), story={})
    camp = await rpg.add_campaign(OWNER, setting="kestrel_reach", title="Debts", state={})
    await rpg.enrol(OWNER, camp, a)
    await rpg.enrol(OWNER, camp, b)
    games = []
    for title in ("Mine", "Other"):
        g = await rpg.add_game(OWNER, camp, kind="starter", title=title, state={})
        await rpg.add_note(OWNER, camp, kind="note", body={"text": "the GM's secret"}, game=g)
        await rpg.add_note(
            OWNER, camp, kind="npc", body={"known": "a buyer"}, game=g, visibility="table"
        )
        await rpg.deal_boards(OWNER, g, "p1", [[1, 2, 3, 4, 5, 6]])
        games.append(g)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text("INSERT INTO app.rpg_intakes (setting) VALUES ('kestrel_reach')")
        )
    return rpg, games[0], games[1]


async def minted(
    links: SqlSeatLinks, game: int, seat: str = "s1", budget: int = 40
) -> tuple[str, SeatLink]:
    token, link = await links.mint(OWNER, game, seat, hours=24, turn_budget=budget)
    return token_hash(token), link


async def count(maker: async_sessionmaker, ctx: SessionContext, table: str) -> int:
    async with scoped_session(maker, ctx) as session:
        return int((await session.execute(text(f"SELECT count(*) FROM app.{table}"))).scalar_one())


async def test_a_link_is_minted_listed_superseded_and_revoked(maker: async_sessionmaker) -> None:
    _, game, _ = await world(maker)
    links = SqlSeatLinks(maker)
    first_hash, first = await minted(links, game)
    assert first.status == "live" and first.turns_left == 40 and first.seat == "s1"
    second_hash, second = await minted(links, game)
    # The token is never stored, only its hash, and a second mint for the seat revokes the first.
    async with scoped_session(maker, OWNER) as session:
        stored = (await session.execute(text("SELECT token_sha256 FROM app.rpg_seat_links"))).all()
    assert {r[0] for r in stored} == {first_hash, second_hash}
    listed = {lk.id: lk.status for lk in await links.links(OWNER, game)}
    assert listed == {first.id: "revoked", second.id: "live"}
    assert await links.resolve(first_hash) is None
    assert (await links.resolve(second_hash)) == second
    got = await links.revoke(OWNER, second.id)
    assert got is not None and got[0].id == second.id and got[1] is True
    again = await links.revoke(OWNER, second.id)
    assert again is not None and again[1] is False
    assert await links.revoke(OWNER, str(uuid.uuid4())) is None
    assert await links.revoke(OWNER, "not-a-uuid") is None
    assert await links.resolve(second_hash) is None


async def test_a_dead_link_resolves_to_nothing_and_sees_nothing(
    maker: async_sessionmaker,
) -> None:
    rpg, game, other = await world(maker)
    links = SqlSeatLinks(maker)
    suspended_hash, _ = await minted(links, game, "s1")
    assert await links.suspend(OWNER, game, "s1")
    assert await links.resolve(suspended_hash) is None
    expired_hash, expired = await minted(links, game, "s2")
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "UPDATE app.rpg_seat_links SET expires_at = now() - interval '1 minute'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": expired.id},
        )
    assert await links.resolve(expired_hash) is None
    assert {lk.shown_status(lk.expires_at) for lk in await links.links(OWNER, game)} >= {
        "suspended",
        "expired",
    }
    # Saving the game done ends its links in the database, whatever the code remembers.
    ended_hash, ended = await minted(links, other, "s3")
    assert await links.resolve(ended_hash) is not None
    assert await rpg.save_game(OWNER, other, state={}, transcript=[], status="done")
    assert [lk.status for lk in await links.links(OWNER, other)] == ["ended"]
    # For a day the ended link still resolves, so its guest can read the ending; it can
    # read nothing else, and move not at all.
    graced = await links.resolve(ended_hash)
    assert graced is not None and graced.status == "ended" and graced.id == ended.id
    ctx = rpg_seat_context(ended_hash)
    assert await count(maker, ctx, "rpg_seat_links") == 1
    for table in (*FIREWALLED, "rpg_seat_moves"):
        assert await count(maker, ctx, table) == 0, table
    with pytest.raises(LinkDeadError):
        await links.add_move(ended_hash, graced, "choose", {})
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "UPDATE app.rpg_seat_links SET updated_at = now() - interval '25 hours'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": ended.id},
        )
    assert await links.resolve(ended_hash) is None
    for hashed in (suspended_hash, expired_hash, ended_hash):
        ctx = rpg_seat_context(hashed)
        for table in (*FIREWALLED, "rpg_seat_links", "rpg_seat_moves"):
            assert await count(maker, ctx, table) == 0, (table, hashed)


async def test_ending_a_game_gives_no_grace_to_a_link_already_cut_off(
    maker: async_sessionmaker,
) -> None:
    # The ended grace re-opens the transcript for a day, so only a link still playable at the
    # end may earn it: a suspended or expired guest must not read its way back in.
    rpg, game, _ = await world(maker)
    links = SqlSeatLinks(maker)
    suspended_hash, suspended = await minted(links, game, "s1")
    assert await links.suspend(OWNER, game, "s1")
    expired_hash, expired = await minted(links, game, "s2")
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "UPDATE app.rpg_seat_links SET expires_at = now() - interval '1 minute'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": expired.id},
        )
    live_hash, live = await minted(links, game, "s3")
    assert await rpg.save_game(OWNER, game, state={}, transcript=[], status="done")
    statuses = {lk.id: lk.status for lk in await links.links(OWNER, game)}
    assert statuses == {suspended.id: "revoked", expired.id: "revoked", live.id: "ended"}
    for hashed in (suspended_hash, expired_hash):
        assert await links.resolve(hashed) is None
        ctx = rpg_seat_context(hashed)
        for table in (*FIREWALLED, "rpg_seat_links", "rpg_seat_moves"):
            assert await count(maker, ctx, table) == 0, (table, hashed)
    graced = await links.resolve(live_hash)
    assert graced is not None and graced.status == "ended" and graced.id == live.id


async def test_a_guest_reads_its_own_link_and_nothing_else(maker: async_sessionmaker) -> None:
    rpg, game, other = await world(maker)
    links = SqlSeatLinks(maker)
    mine_hash, mine = await minted(links, game, "s1")
    await minted(links, game, "s2")
    await minted(links, other, "s1")
    guest = rpg_seat_context(mine_hash)
    async with scoped_session(maker, guest) as session:
        ids = (await session.execute(text("SELECT id FROM app.rpg_seat_links"))).all()
    assert [str(r[0]) for r in ids] == [mine.id]
    for table in (*FIREWALLED, "rpg_seat_moves"):
        assert await count(maker, guest, table) == 0, table
    # The store's own reads see nothing for it either.
    assert await rpg.game(guest, game) is None
    assert await rpg.notes(guest, (await rpg.game(OWNER, game)).campaign_id) == []  # type: ignore[union-attr]
    assert await rpg.boards(guest, game, "p1") is None


async def test_a_guest_can_change_nothing(maker: async_sessionmaker) -> None:
    rpg, game, _ = await world(maker)
    links = SqlSeatLinks(maker)
    hashed, link = await minted(links, game, "s1", budget=3)
    camp = (await rpg.game(OWNER, game)).campaign_id  # type: ignore[union-attr]
    move = await links.add_move(hashed, link, "move", {"text": "I go"})
    guest = rpg_seat_context(hashed)
    statements = (
        "UPDATE app.rpg_seat_links SET turns_used = 0, turn_budget = 200,"
        " expires_at = now() + interval '1 year', seat = 's2'",
        "DELETE FROM app.rpg_seat_links",
        "UPDATE app.rpg_seat_moves SET seat = 's2', consumed_at = now()",
        "DELETE FROM app.rpg_seat_moves",
        "UPDATE app.rpg_games SET status = 'done', state = '{}'::jsonb",
        "DELETE FROM app.rpg_games",
        "UPDATE app.rpg_gm_notes SET visibility = 'table'",
        "DELETE FROM app.rpg_hidden_rolls",
        "UPDATE app.rpg_characters SET sheet = '{}'::jsonb",
    )
    for sql in statements:
        async with scoped_session(maker, guest) as session:
            got = await session.execute(text(sql))
            assert getattr(got, "rowcount", 0) == 0, sql
    for sql in (
        "INSERT INTO app.rpg_gm_notes (campaign_id, kind, body)"
        f" VALUES ({camp}, 'note', '{{}}'::jsonb)",
        "INSERT INTO app.rpg_seat_links (game_id, seat, token_sha256, expires_at, turn_budget)"
        f" VALUES ({game}, 's2', '{'a' * 64}', now() + interval '1 day', 5)",
        "INSERT INTO app.rpg_hidden_rolls (game_id, pending_id, boards)"
        f" VALUES ({game}, 'x', '[]')",
    ):
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, guest) as session:
                await session.execute(text(sql))
    after = await links.links(OWNER, game)
    assert [(lk.seat, lk.turn_budget, lk.turns_used, lk.status) for lk in after] == [
        ("s1", 3, 0, "live")
    ]
    claimed = await links.claim(OWNER, move)
    assert claimed.seat == "s1" and claimed.game_id == game
    assert (await rpg.game(OWNER, game)) is not None


async def test_a_guest_moves_only_for_its_own_link_game_and_seat(
    maker: async_sessionmaker,
) -> None:
    _, game, other = await world(maker)
    links = SqlSeatLinks(maker)
    hashed, link = await minted(links, game, "s1", budget=1)
    _, theirs = await minted(links, game, "s2")
    forged = (
        SeatLink(**{**link.__dict__, "seat": "s2"}),
        SeatLink(**{**link.__dict__, "game_id": other}),
        SeatLink(**{**link.__dict__, "id": theirs.id}),
        theirs,
    )
    for bad in forged:
        with pytest.raises(LinkDeadError):
            await links.add_move(hashed, bad, "choose", {})
    # No consumed or pre-judged move, and no kind the table does not have.
    for sql in (
        "INSERT INTO app.rpg_seat_moves (link_id, game_id, seat, kind, body, consumed_at)"
        f" VALUES (CAST(:l AS uuid), {game}, 's1', 'move', '{{}}', now())",
        "INSERT INTO app.rpg_seat_moves (link_id, game_id, seat, kind, body, outcome)"
        f" VALUES (CAST(:l AS uuid), {game}, 's1', 'move', '{{}}', 'applied')",
        "INSERT INTO app.rpg_seat_moves (link_id, game_id, seat, kind, body)"
        f" VALUES (CAST(:l AS uuid), {game}, 's1', 'end_game', '{{}}')",
    ):
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, rpg_seat_context(hashed)) as session:
                await session.execute(text(sql), {"l": link.id})
    # One move in flight at a time, and none past the turn budget.
    first = await links.add_move(hashed, link, "move", {"text": "go"})
    with pytest.raises(SeatBusyError):
        await links.add_move(hashed, link, "choose", {})
    await links.claim(OWNER, first)
    await links.settle(OWNER, first, "applied", refund=False)
    spent = await links.resolve(hashed)
    assert spent is not None and spent.turns_left == 0
    # A spent live link is out of turns (the page's 429), not dead (its 401).
    with pytest.raises(OutOfTurnsError):
        await links.add_move(hashed, spent, "move", {"text": "again"})
    # The rest of a turn (a roll's choices and picks) still goes through.
    rest = await links.add_move(hashed, spent, "pick", {"section": 1})
    assert (await links.claim(OWNER, rest)).kind == "pick"
    # A dead link's guest cannot move at all.
    await links.revoke(OWNER, link.id)
    with pytest.raises(LinkDeadError):
        await links.add_move(hashed, spent, "pick", {})


async def used(links: SqlSeatLinks, hashed: str) -> int:
    got = await links.resolve(hashed)
    assert got is not None
    return got.turns_used


async def test_the_owner_claims_settles_and_sweeps_moves(maker: async_sessionmaker) -> None:
    _, game, _ = await world(maker)
    links = SqlSeatLinks(maker)
    hashed, link = await minted(links, game, "s2", budget=2)
    move = await links.add_move(hashed, link, "move", {"pending_id": "p", "text": "I run"})
    claimed = await links.claim(OWNER, move)
    assert (claimed.link_id, claimed.game_id, claimed.seat, claimed.kind) == (
        link.id,
        game,
        "s2",
        "move",
    )
    assert claimed.body == {"pending_id": "p", "text": "I run"}
    # The claim counted the turn, in its own transaction; a refusal gives it back.
    assert await used(links, hashed) == 1
    await links.settle(OWNER, move, "refused", refund=True)
    assert await used(links, hashed) == 0
    with pytest.raises(MoveGoneError):
        await links.claim(OWNER, move)
    # Settling twice changes nothing and gives nothing back twice.
    await links.settle(OWNER, move, "refused", refund=True)
    assert await used(links, hashed) == 0
    # A choice, a pick or a help spends no turn.
    helped = await links.add_move(hashed, link, "help", {"help": True})
    await links.claim(OWNER, helped)
    await links.settle(OWNER, helped, "refused", refund=True)
    assert await used(links, hashed) == 0
    stuck = await links.add_move(hashed, link, "help", {"help": True})
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "UPDATE app.rpg_seat_moves SET created_at = now() - interval '5 minutes'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": stuck},
        )
    await links.sweep_stale(OWNER, link.id)
    with pytest.raises(MoveGoneError):
        await links.claim(OWNER, stuck)
    fresh = await links.add_move(hashed, link, "move", {"text": "again"})
    await links.sweep_stale(OWNER, link.id)
    assert (await links.claim(OWNER, fresh)).id == fresh
    # The guest hung up mid-move, so its settle never ran, and the sweep took the move: the
    # turn it applied stays spent, and no sweep or late settle gives it back.
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "UPDATE app.rpg_seat_moves SET created_at = now() - interval '5 minutes'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": fresh},
        )
    await links.sweep_stale(OWNER, link.id)
    await links.settle(OWNER, fresh, "refused", refund=True)
    assert await used(links, hashed) == 1
    # The last turn can be claimed once, never twice.
    last = await links.add_move(hashed, link, "move", {"text": "last"})
    await links.claim(OWNER, last)
    await links.settle(OWNER, last, "applied", refund=False)
    assert await used(links, hashed) == 2
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.rpg_seat_moves (link_id, game_id, seat, kind, body)"
                " VALUES (CAST(:l AS uuid), :g, 's2', 'move', '{}') RETURNING id"
            ),
            {"l": link.id, "g": game},
        )
        over = str(
            (
                await session.execute(
                    text(
                        "SELECT id FROM app.rpg_seat_moves WHERE link_id = CAST(:l AS uuid)"
                        " AND consumed_at IS NULL"
                    ),
                    {"l": link.id},
                )
            ).scalar_one()
        )
    with pytest.raises(OutOfTurnsError):
        await links.claim(OWNER, over)
    await links.settle(OWNER, over, "refused", refund=False)
    # The runner's re-check: only the seat's live link is current.
    assert await links.link_is_current(OWNER, game, "s2", link.id)
    assert not await links.link_is_current(OWNER, game, "s1", link.id)
    assert not await links.link_is_current(OWNER, game, "s2", "not-a-uuid")
    _, newer = await minted(links, game, "s2")
    assert not await links.link_is_current(OWNER, game, "s2", link.id)
    assert await links.link_is_current(OWNER, game, "s2", newer.id)
    # A link revoked after the insert is refused at the claim.
    late_hash, late = await minted(links, game, "s1")
    late_move = await links.add_move(late_hash, late, "choose", {})
    await links.revoke(OWNER, late.id)
    with pytest.raises(LinkDeadError):
        await links.claim(OWNER, late_move)
    with pytest.raises(LinkDeadError):
        await links.claim(OWNER, str(uuid.uuid4()))
    # Deleting the game takes its links and moves with it.
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.rpg_games WHERE id = :g"), {"g": game})
    assert await count(maker, OWNER, "rpg_seat_links") == 0
    assert await count(maker, OWNER, "rpg_seat_moves") == 0


@pytest.mark.parametrize("ctx", GUEST_NON_OWNERS)
async def test_no_one_but_the_owner_and_the_pinned_guest_reaches_seat_links(
    maker: async_sessionmaker, ctx: SessionContext
) -> None:
    _, game, _ = await world(maker)
    links = SqlSeatLinks(maker)
    hashed, link = await minted(links, game)
    await links.add_move(hashed, link, "move", {})
    for table in ("rpg_seat_links", "rpg_seat_moves"):
        assert await count(maker, ctx, table) == 0, table
    assert await links.links(ctx, game) == []
    assert await links.revoke(ctx, link.id) is None
    assert await links.suspend(ctx, game, "s1") == []
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_seat_moves (link_id, game_id, seat, kind, body)"
                    " VALUES (CAST(:l AS uuid), :g, 's1', 'choose', '{}')"
                ),
                {"l": link.id, "g": game},
            )
    with pytest.raises(DBAPIError):
        await links.mint(ctx, game, "s2", hours=1, turn_budget=1)
    assert [lk.status for lk in await links.links(OWNER, game)] == ["live"]
