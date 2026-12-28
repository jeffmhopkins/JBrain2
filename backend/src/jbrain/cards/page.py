"""The page a card stack's share link opens: mock 3, the showcase scroll
(`docs/mocks/card-values/`, picked by the owner 2026-12-28).

A static site, zipped for JShare: `index.html` and each card's crop under `img/`. Built from
data with one fixed template, so every card gets the same showcase treatment in one pass
instead of a model drawing each render. Everything a stranger sees is here and nothing else:
the card crops (the card alone, never the room), names, sets, prices and the date. No owner
name, no chat, no location. Every string from a read or the catalog is escaped, and the page
loads nothing from the internet.
"""

from __future__ import annotations

import html
import io
import zipfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from jbrain.cards.repo import Stack, StoredCard

# The top of the stack gets the full showcase; the rest fold into compact rows.
SHOWCASE_COUNT = 6

# A Pokémon type's colors for its showcase: (backdrop, accent). Trainer, Energy and other games
# take the neutral pair.
_TYPE_COLORS: dict[str, tuple[str, str]] = {
    "Psychic": ("#3b1d63", "#d78bf0"),
    "Fire": ("#5a1e10", "#f5a15a"),
    "Water": ("#102e55", "#7cc4f2"),
    "Grass": ("#16401e", "#9ed67a"),
    "Lightning": ("#4f4210", "#f6dc5a"),
    "Fighting": ("#4a2612", "#e0a070"),
    "Darkness": ("#1b1a26", "#9c94c4"),
    "Metal": ("#2a3036", "#c4ccd4"),
    "Dragon": ("#3a3a10", "#d4c46a"),
    "Fairy": ("#55203f", "#f29ccc"),
    "Colorless": ("#33302a", "#e6dcc8"),
}
_NEUTRAL = ("#2b2433", "#e8c56a")
_CONDITION_WORDS = {
    "NM": "Near mint",
    "LP": "Lightly played",
    "MP": "Moderately played",
    "HP": "Heavily played",
}


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _money(value: float | None, currency: str | None) -> str:
    if value is None:
        return "Not priced"
    symbol = {"USD": "$", "EUR": "€"}.get(currency or "", "")
    return f"{symbol}{value:,.2f}" if symbol else f"{value:,.2f} {currency}"


def _colors(card: StoredCard) -> tuple[str, str]:
    types = card.match.types if card.match else ()
    return _TYPE_COLORS.get(types[0], _NEUTRAL) if types else _NEUTRAL


def _set_line(card: StoredCard) -> str:
    match = card.match
    parts: list[str] = []
    set_name = match.set_name if match else card.set_name
    if set_name:
        parts.append(set_name)
    number = card.number or (match.number if match else None)
    if number:
        parts.append(number)
    illustrator = card.illustrator or (match.illustrator if match else None)
    if illustrator:
        parts.append(f"Illus. {illustrator}")
    return " · ".join(parts)


def _chips(card: StoredCard) -> list[str]:
    chips: list[str] = []
    grade = card.grade
    if grade is not None:
        chips.append(f"{grade[0]} {grade[1]}")
    elif card.condition in _CONDITION_WORDS:
        chips.append(_CONDITION_WORDS[card.condition])
    if card.first_edition:
        chips.append("1st Edition")
    if card.finish == "reverse_holo":
        chips.append("Reverse holo")
    rarity = card.match.rarity if card.match and card.match.rarity else card.rarity
    if rarity:
        chips.append(rarity)
    price = card.match.price if card.match else None
    if price is not None and (grade is not None or card.condition not in ("NM", "unknown")):
        chips.append(f"Near mint {_money(price.market, price.currency)}")
    graded = card.match.graded if card.match else None
    if grade is None and graded is not None:
        # What it would sell for slabbed: the grades a raw card is sent in hoping for.
        for top in ("9", "10"):
            found = graded.price("PSA", top)
            if found is not None:
                chips.append(f"PSA {top} {_money(found.price, 'USD')}")
    return chips


def _img(card: StoredCard, index: int, crops: Mapping[str, bytes]) -> str:
    if card.crop_sha256 and card.crop_sha256 in crops:
        return f'<img src="img/card-{index:02d}.jpg" alt="{_e(card.name)}" loading="lazy">'
    return f'<div class="noimg">{_e(card.name)}</div>'


def _showcase(card: StoredCard, rank: int, index: int, crops: Mapping[str, bytes]) -> str:
    back, accent = _colors(card)
    chips = "".join(f"<span>{_e(c)}</span>" for c in _chips(card))
    attacks = " · ".join(card.attacks)
    hp = f"HP {card.hp}" if card.hp else ""
    detail = " · ".join(p for p in (hp, attacks) if p)
    return f"""
<article class="show" style="--back:{back};--accent:{accent}">
  <span class="rank">#{rank}</span>
  <div class="frame">{_img(card, index, crops)}</div>
  <div class="info">
    <h2>{_e(card.match.name if card.match else card.name)}</h2>
    <p class="set">{_e(_set_line(card))}</p>
    <p class="price">{_e(_money(card.value, card.currency))}</p>
    <div class="chips">{chips}</div>
    {f'<p class="detail">{_e(detail)}</p>' if detail else ""}
  </div>
</article>"""


def _row(card: StoredCard, index: int, crops: Mapping[str, bytes]) -> str:
    name = _e(card.match.name if card.match else card.name)
    return f"""
<div class="row">
  <div class="thumb">{_img(card, index, crops)}</div>
  <div class="name">{name}<span>{_e(_set_line(card))}</span></div>
  <div class="p">{_e(_money(card.value, card.currency))}</div>
</div>"""


# The page's whole stylesheet, inlined into it: the page loads nothing from anywhere.
_CSS = (Path(__file__).parent / "showcase.css").read_text()


# Tapped to play with sound: a page that autoplays narration at someone is rude.
_REEL = (
    '<video class="reel" src="reel.mp4" controls playsinline preload="metadata"'
    ' aria-label="A narrated reel of the top cards"></video>'
)


def _date(at: datetime | None) -> str:
    return f"{at:%b} {at.day}, {at:%Y}" if at is not None else ""


def render_html(stack: Stack, crops: Mapping[str, bytes], *, reel: bool = False) -> str:
    """The page itself. `crops` maps a crop's digest to its bytes; a card whose crop is
    missing shows its name in the frame instead. `reel` puts the stack's reel, `reel.mp4`
    beside the page, under the total."""
    cards = stack.kept
    total = stack.total_value
    euro_only = sum(1 for c in cards if c.currency == "EUR")
    sub = f"{len(cards)} card{'s' if len(cards) != 1 else ''}"
    if stack.scanned_at is not None:
        sub += f" · prices from {_date(stack.scanned_at)}"
    showcase = "".join(
        _showcase(card, rank, rank, crops) for rank, card in enumerate(cards[:SHOWCASE_COUNT], 1)
    )
    rest = "".join(
        _row(card, index, crops)
        for index, card in enumerate(cards[SHOWCASE_COUNT:], SHOWCASE_COUNT + 1)
    )
    euro_note = ""
    if euro_only == 1:
        euro_note = " One card priced only in euros (Cardmarket) is listed but not in the total."
    elif euro_only:
        euro_note = (
            f" {euro_only} cards priced only in euros (Cardmarket) are listed but not in the total."
        )
    graded_note = (
        " A graded card is valued at what its grade has sold for, from eBay and Fanatics"
        " Collect sales tracked by PokemonPriceTracker."
        if any(c.grade is not None for c in cards)
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{_e(stack.title)}</title>
<style>{_CSS}</style>
</head>
<body>
<main>
  <div class="k">The collection · {_e(_date(stack.scanned_at or stack.created_at))}</div>
  <h1>{_e(stack.title)}</h1>
  <div class="tot">{_e(_money(total, "USD"))}</div>
  <p class="sub">{_e(sub)}</p>
  {_REEL if reel else ""}
  {showcase}
  {"<h3>The rest of the stack</h3>" + rest if rest else ""}
  <footer>Market prices from TCGplayer and Cardmarket through TCGdex. Each value is the
  near-mint price scaled for the condition shown, an estimate rather than an
  appraisal.{_e(euro_note)}{_e(graded_note)}</footer>
</main>
</body>
</html>
"""


def build_site(stack: Stack, crops: Mapping[str, bytes], reel: bytes | None = None) -> bytes:
    """The zipped site for JShare: `index.html` at the root, each shown card's crop under
    `img/`, named by its place on the page so no digest is published, and the stack's
    finished reel as `reel.mp4` when it has one."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.html", render_html(stack, crops, reel=reel is not None))
        if reel is not None:
            zf.writestr(zipfile.ZipInfo("reel.mp4"), reel, compress_type=zipfile.ZIP_STORED)
        for index, card in enumerate(stack.kept, 1):
            if card.crop_sha256 and card.crop_sha256 in crops:
                # JPEGs are already compressed: stored, not deflated again.
                zf.writestr(
                    zipfile.ZipInfo(f"img/card-{index:02d}.jpg"),
                    crops[card.crop_sha256],
                    compress_type=zipfile.ZIP_STORED,
                )
    return buf.getvalue()
