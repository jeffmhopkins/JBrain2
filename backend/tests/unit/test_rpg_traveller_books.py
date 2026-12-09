"""The book corpus's upload checks, before any row is written (invented text only)."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.traveller import books as bk
from tests.unit.test_rpg_traveller_api import book


def test_a_book_is_made_clean() -> None:
    raw = book(title="  The  Starwright\x00 Book ")
    raw["sections"][0] = {
        "section": " Fold\x00ing  rules ",
        "pages": 12,
        "text": " A \ud800 fold. ",
    }
    got = bk.make_book(raw)
    assert got.title == "The Starwright Book" and got.visibility == "rules"
    assert got.sections[0] == bk.Section("Folding rules", "12", "A ? fold.")
    assert got.sections[1].pages == "40-41"


def _section(**changes: Any) -> dict[str, Any]:
    return {"section": "A", "pages": "1", "text": "x", **changes}


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"book": "x"}, "2 to 40"),
        ({"title": " "}, "title"),
        ({"visibility": "table"}, "visibility"),
        ({"sections": "all"}, "needs its sections"),
        ({"sections": ["a"]}, "not a mapping"),
        ({"sections": [_section(section="")]}, "needs a name"),
        ({"sections": [_section(pages=None)]}, "`pages`"),
        ({"sections": [_section(pages=True)]}, "`pages`"),
        ({"sections": [_section(text=" ")]}, "needs text"),
        ({"sections": [_section(text="x" * (bk.SECTION_TEXT_MAX + 1))]}, "needs text"),
        ({"sections": [_section(section=str(i)) for i in range(bk.SECTIONS_MAX + 1)]}, "at most"),
    ],
)
def test_a_bad_book_is_refused_with_a_reason(changes: dict[str, Any], match: str) -> None:
    with pytest.raises(bk.BookError, match=match):
        bk.make_book({**book(), **changes})


def test_a_book_past_its_size_is_refused_whole() -> None:
    each = bk.SECTION_TEXT_MAX
    many = [_section(section=str(i), text="x" * each) for i in range(bk.BOOK_TEXT_MAX // each + 1)]
    with pytest.raises(bk.BookError, match="split it in two"):
        bk.make_book({**book(), "sections": many})


def test_a_visibility_must_be_named() -> None:
    with pytest.raises(bk.BookError):
        bk._visible(())  # noqa: SLF001
    with pytest.raises(bk.BookError):
        bk._visible(("rules", "public"))  # noqa: SLF001
    assert bk._visible(("rules", "gm")) == ["rules", "gm"]  # noqa: SLF001
