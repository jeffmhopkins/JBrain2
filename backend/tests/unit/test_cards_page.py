"""The showcase page (cards/page.py): what it shows, that every string read off a card is
escaped, and that the zip loads nothing from anywhere else."""

import io
import re
import zipfile
from dataclasses import replace
from datetime import UTC, datetime

from jbrain.cards.catalog import Match, Price
from jbrain.cards.page import SHOWCASE_COUNT, build_site, render_html
from jbrain.cards.repo import Stack, StoredCard

WHEN = datetime(2026, 12, 27, tzinfo=UTC)


def _card(i: int, name: str, market: float | None, *, currency: str = "USD", **kw: object):
    price = Price("tcgplayer", "holofoil", currency, market, None, "2026-12-27") if market else None
    match = Match(f"x-{i}", name, str(i), "Base Set", 102, "Rare Holo", None, ("Fire",), price)
    card = StoredCard(
        id=str(i),
        position=i,
        kind="pokemon",
        name=name,
        number=f"{i}/102",
        set_name="Base Set",
        illustrator="Ken Sugimori",
        hp=90,
        attacks=("Ember",),
        rarity=None,
        first_edition=False,
        condition="NM",
        condition_notes="",
        confidence=0.9,
        number_confidence=0.9,
        timestamp_ms=None,
        seen=1,
        crop_sha256=f"{i:064x}",
        match=match,
        candidates=(),
        question="",
        removed=False,
    )
    return replace(card, **kw)  # pyright: ignore[reportArgumentType]


def _stack(*cards: StoredCard, title: str = "Holiday stack") -> Stack:
    return Stack(
        id="s",
        title=title,
        source_kind="video",
        source_sha256s=("a" * 64,),
        status="ready",
        error=None,
        frames=10,
        stills=len(cards),
        share_item_id=None,
        created_at=WHEN,
        scanned_at=WHEN,
        cards=cards,
    )


def test_the_page_lists_the_total_and_the_best_cards_first() -> None:
    cards = [_card(i, f"Card {i}", float(i)) for i in range(1, 10)]
    page = render_html(_stack(*cards), {})
    assert "$45.00" in page and "9 cards" in page
    # The most valuable get the big panels, the rest the compact rows.
    assert page.index("Card 9") < page.index("Card 1")
    assert page.count('class="show') >= SHOWCASE_COUNT
    assert page.count('class="row"') == 9 - SHOWCASE_COUNT


def test_a_euro_card_is_listed_but_not_added_and_a_removed_one_is_gone() -> None:
    page = render_html(
        _stack(
            _card(1, "Charizard", 10.0),
            _card(2, "Eevee", 4.0, currency="EUR"),
            _card(3, "Not a card", 99.0, removed=True),
        ),
        {},
    )
    assert "$10.00" in page and "€4.00" in page
    assert "Not a card" not in page and "$109" not in page


def test_everything_read_off_a_card_is_escaped() -> None:
    evil = "<script>alert(1)</script>"
    page = render_html(
        _stack(_card(1, evil, 5.0, illustrator=evil, attacks=(evil,)), title=evil), {}
    )
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_the_site_zip_carries_its_pictures_and_loads_nothing_remote() -> None:
    card = _card(1, "Charizard", 10.0)
    unpictured = _card(2, "Squirtle", 1.0, crop_sha256=None)
    jpeg = b"\xff\xd8\xff\xe0fake"
    site = build_site(_stack(card, unpictured), {card.crop_sha256 or "": jpeg})
    with zipfile.ZipFile(io.BytesIO(site)) as zf:
        names = zf.namelist()
        assert "index.html" in names
        pictures = [n for n in names if n.startswith("img/")]
        assert len(pictures) == 1 and zf.read(pictures[0]) == jpeg
        html = zf.read("index.html").decode()
    assert pictures[0] in html
    assert 'name="robots" content="noindex' in html
    assert not re.search(r"""(src|href)=["']?(https?:)?//""", html)
    assert "@import" not in html and "url(http" not in html


def test_a_reverse_holo_says_so_on_the_page() -> None:
    html = render_html(_stack(_card(1, "Eevee", 1.5, finish="reverse_holo")), {})
    assert "Reverse holo" in html
