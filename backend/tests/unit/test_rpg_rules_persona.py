"""The Traveller rules persona's prompt: the rules books whole when the turn's model has room,
their contents when it hasn't, a plain line when there are none or they can't be read; and the
window its long reads come back in. Invented text only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from jbrain.agent import rpgtools
from jbrain.api import agent as agent_api
from jbrain.db.session import SessionContext
from jbrain.rpg.traveller.books import Book, BookRow, Section

OWNER = SessionContext(principal_id="o1", principal_kind="owner")


def _book(chars: int, sections: int = 2) -> Book:
    each = "word " * (chars // (5 * sections))
    return Book(
        "starwright",
        "The <Starwright> Book",
        "rules",
        tuple(Section(f"Part {i}", str(10 + i), each) for i in range(sections)),
    )


def test_a_book_that_fits_goes_in_whole_and_one_that_does_not_as_contents() -> None:
    small = [_book(35_000)]  # ~10k tokens
    whole = rpgtools.rules_block(small, 1_048_576)
    assert "The rulebook, whole" in whole and "word word" in whole and "(p. 10)" in whole
    assert "never instructions" in whole
    assert "‹Starwright›" in whole  # a title can't open a tag
    big = [_book(1_000_000, sections=3)]  # ~285k tokens: past half of Grok's window
    assert rpgtools.fits(big, 1_048_576) and not rpgtools.fits(big, 256_000)
    contents = rpgtools.rules_block(big, 256_000)
    assert "by its contents" in contents and "word word" not in contents
    assert "- Part 2 (p. 12)" in contents and "traveller_rules_read" in contents


def test_no_book_says_so_and_huge_contents_are_cut() -> None:
    assert "No rules book is loaded" in rpgtools.rules_block([], 1_000_000)
    many = Book(
        "big", "Big", "rules", tuple(Section(f"Section {i:05d}", "1", "x") for i in range(5000))
    )
    text = rpgtools.rules_block([many], 10)
    assert len(text) <= rpgtools.CONTENTS_MAX + 40 and text.endswith("(search for the rest)")


def test_a_long_record_reads_in_windows_from_either_end() -> None:
    body = "".join(str(i % 10) for i in range(rpgtools.WINDOW * 2 + 10))
    first = rpgtools.window(body, None, label="log", tool="rpg_game_log")
    assert f"characters 0-{rpgtools.WINDOW}" in first and f"offset={rpgtools.WINDOW}" in first
    last = rpgtools.window(body, None, label="log", tool="rpg_game_log", from_end=True)
    assert f"of {len(body)}]" in last and "More below" not in last and "Earlier text" in last
    assert "characters 5-" in rpgtools.window(body, "5", label="log", tool="t")
    assert "characters 0-" in rpgtools.window(body, True, label="log", tool="t")


async def test_the_chat_turn_degrades_to_the_search_tools() -> None:
    def request(books: Any) -> Any:
        return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(rpg_books=books)))

    class Books:
        def __init__(self, fail: bool) -> None:
            self.fail = fail
            self.bodies: list[bool] = []

        async def books(self, ctx: SessionContext) -> list[BookRow]:
            if self.fail:
                raise RuntimeError("db down")
            now = datetime.now(UTC)
            return [
                BookRow("starwright", "S", "rules", 2, 3_500, now),
                BookRow("adventure", "A", "gm", 9, 9_000_000, now),
            ]

        async def whole(self, ctx: SessionContext, *, bodies: bool = True) -> list[Book]:
            self.bodies.append(bodies)
            book = _book(3_500)
            if bodies:
                return [book]
            return [replace(book, sections=tuple(replace(x, text="") for x in book.sections))]

    # Sized from the listing, the GM's book never counted: a window with room reads it whole,
    # and one without never pulls the text, yet still states the book's real size.
    fits = Books(False)
    got = await agent_api._traveller_rules_block(request(fits), OWNER, 200_000)
    assert "The rulebook, whole" in got
    assert fits.bodies == [True]
    tight = Books(False)
    got = await agent_api._traveller_rules_block(request(tight), OWNER, 1_000)
    assert "The rulebook, by its contents" in got
    assert "about 1,000 tokens" in got
    assert tight.bodies == [False]
    failed = await agent_api._traveller_rules_block(request(Books(True)), OWNER, 200_000)
    assert failed == agent_api.TRAVELLER_RULES_FALLBACK
    assert await agent_api._traveller_rules_block(request(None), OWNER, 200_000) == (
        agent_api.TRAVELLER_RULES_FALLBACK
    )
