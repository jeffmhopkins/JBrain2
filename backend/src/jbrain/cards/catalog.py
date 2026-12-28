"""Matching a read card to the public card catalog, and its market price (TCGdex).

TCGdex (api.tcgdex.net) is free, needs no key, and carries TCGplayer and Cardmarket prices
refreshed daily. What it is sent is the card's printed name and nothing else: the query is
`name=eq:<name>`, and the number, illustrator and HP that settle which printing it is are
compared here, on the box. No frame, crop or anything about the owner leaves.

A card the catalog cannot place, or can place more than one way, comes back with its
candidates so the owner can be asked, never with a silent best guess.
"""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass, replace
from typing import Any

import httpx
import structlog

from jbrain.cards.graded import Graded, graded_from_json, graded_json
from jbrain.cards.read import CardRead

log = structlog.get_logger()

DEFAULT_BASE_URL = "https://api.tcgdex.net/v2/en"
_TIMEOUT_S = 15.0
# The candidates fetched in full to compare; a name with more printings than this whose
# number did not narrow it is asked about rather than fetched exhaustively.
_MAX_DETAILS = 8
# Rough share of near-mint market price a played copy sells for. The catalog prices near mint
# only; these turn that into a figure for the copy in the photo, labeled an estimate.
CONDITION_FACTOR = {"NM": 1.0, "LP": 0.8, "MP": 0.6, "HP": 0.4, "unknown": 1.0}
# What a printed card name can look like. Anything else the model "read" (a sentence on a
# letter behind the cards, words printed to steer it) is not sent to the catalog at all.
_CARD_NAME = re.compile(r"^[^\W\d_][\w .'’:&!?♀♂δé-]{0,39}$")
_MAX_NAME_WORDS = 5
# Suffixes the printed name may carry that the catalog spells differently or not at all.
_SUFFIX = re.compile(r"\s+(ex|EX|V|VMAX|VSTAR|GX|LV\.X|BREAK|δ)$")


@dataclass(frozen=True)
class Price:
    source: str
    variant: str
    currency: str
    market: float
    low: float | None
    updated: str | None
    # TCGplayer's product id for the printing: the one identity a graded price is asked by.
    product_id: str | None = None
    # Every TCGplayer finish's market price, so the owner can say which copy this is (a
    # reverse holo, a plain one) and the card is priced again without asking the catalog.
    options: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class Match:
    catalog_id: str
    name: str
    number: str
    set_name: str
    set_total: int | None
    rarity: str | None
    illustrator: str | None
    types: tuple[str, ...]
    price: Price | None
    # What graded copies of this printing sell for (cards/graded.py), once asked.
    graded: Graded | None = None


@dataclass(frozen=True)
class Lookup:
    """`match` when one printing is clearly it; otherwise `candidates` to ask about."""

    match: Match | None
    candidates: tuple[Match, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class _Number:
    local: str
    digits: int | None
    total: int | None


def parse_number(raw: str | None) -> _Number | None:
    """'064/128' → local 064 of 128; 'SWSH223' → local SWSH223, no total."""
    if not raw:
        return None
    text = raw.strip().replace(" ", "")
    local, _, total = text.partition("/")
    if not local:
        return None
    digits = re.sub(r"\D", "", local)
    total_digits = re.sub(r"\D", "", total)
    return _Number(
        local=local.upper(),
        digits=int(digits) if digits and local.isdigit() else None,
        total=int(total_digits) if total_digits else None,
    )


def _same_local(number: _Number, local_id: str) -> bool:
    if number.digits is not None and local_id.isdigit():
        return int(local_id) == number.digits
    return local_id.upper() == number.local


FINISHES = ("holo", "reverse_holo", "non_holo", "unknown")


def finish_of(variant: str) -> str:
    """Which finish a TCGplayer variant name is."""
    low = variant.lower()
    if low.startswith("reverse"):
        return "reverse_holo"
    if "holo" in low:
        return "holo"
    return "non_holo"


def pick_price(pricing: Any, *, first_edition: bool, finish: str = "unknown") -> Price | None:
    """The TCGplayer market price of the variant this copy is, else Cardmarket's trend. A
    finish that was seen (holo, reverse holo, plain) picks its own variant when the catalog
    prices it; unseen, the holofoil leads, as the face of a printing usually is."""
    if not isinstance(pricing, dict):
        return None
    tcg = pricing.get("tcgplayer")
    if isinstance(tcg, dict):
        variants = {
            k: v
            for k, v in tcg.items()
            if isinstance(v, dict) and isinstance(v.get("marketPrice"), int | float)
        }
        first = [k for k in variants if k.lower().startswith("1stedition")]
        rest = [k for k in variants if k not in first and not k.lower().startswith("reverse")]
        reverse = [k for k in variants if k not in first and k not in rest]
        order = (first if first_edition else []) + [
            k for k in ("holofoil", "normal", "unlimitedHolofoil", "unlimited") if k in rest
        ]
        # A copy without the stamp is never priced as a 1st Edition: that is many times over.
        order += [k for k in rest if k not in order] + reverse
        if not first_edition:
            order = [k for k in order if k not in first] or order
        if finish in ("holo", "reverse_holo", "non_holo"):
            seen = [k for k in order if finish_of(k) == finish]
            order = seen + [k for k in order if k not in seen]
        if order:
            key = order[0]
            chosen = variants[key]
            low = chosen.get("lowPrice")
            product = chosen.get("productId")
            return Price(
                source="tcgplayer",
                variant=key,
                currency=str(tcg.get("unit") or "USD"),
                market=float(chosen["marketPrice"]),
                low=float(low) if isinstance(low, int | float) else None,
                updated=tcg.get("updated") if isinstance(tcg.get("updated"), str) else None,
                product_id=(
                    str(product)
                    if isinstance(product, int) and not isinstance(product, bool)
                    else None
                ),
                options=tuple(
                    (k, float(variants[k]["marketPrice"]))
                    for k in order
                    if first_edition or k not in first
                ),
            )
    market = pricing.get("cardmarket")
    if isinstance(market, dict) and isinstance(market.get("trend"), int | float):
        low = market.get("low")
        return Price(
            source="cardmarket",
            variant="trend",
            currency=str(market.get("unit") or "EUR"),
            market=float(market["trend"]),
            low=float(low) if isinstance(low, int | float) else None,
            updated=market.get("updated") if isinstance(market.get("updated"), str) else None,
        )
    return None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _set_total(detail: dict[str, Any]) -> int | None:
    official = _dict(_dict(detail.get("set")).get("cardCount")).get("official")
    return official if isinstance(official, int) else None


def _match(detail: dict[str, Any], *, first_edition: bool, finish: str = "unknown") -> Match:
    card_set = _dict(detail.get("set"))
    raw_types = detail.get("types")
    types: list[Any] = raw_types if isinstance(raw_types, list) else []
    return Match(
        catalog_id=str(detail.get("id", "")),
        name=str(detail.get("name", "")),
        number=str(detail.get("localId", "")),
        set_name=str(card_set.get("name", "")),
        set_total=_set_total(detail),
        rarity=_str(detail.get("rarity")),
        illustrator=_str(detail.get("illustrator")),
        types=tuple(str(t) for t in types),
        price=pick_price(detail.get("pricing"), first_edition=first_edition, finish=finish),
    )


def _fold(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower() if isinstance(text, str) else "")


def score(read: CardRead, number: _Number | None, detail: dict[str, Any]) -> int:
    """How well a printing fits what was read. The set size printed after the slash is the
    strongest tell between reprints of one name and number; illustrator and HP break the
    rest of the ties."""
    points = 0
    if number is not None and number.total is not None and _set_total(detail) == number.total:
        points += 3
    if read.illustrator and _fold(read.illustrator) == _fold(detail.get("illustrator")):
        points += 2
    if read.hp is not None and detail.get("hp") == read.hp:
        points += 1
    if _fold(read.name) == _fold(detail.get("name")):
        points += 1
    return points


def _agrees(read: CardRead, number: _Number | None, detail: dict[str, Any]) -> bool:
    if _fold(read.name) != _fold(detail.get("name")):
        return False
    total = _set_total(detail)
    return number is None or number.total is None or not total or total == number.total


class CardCatalog:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._transport = transport
        # One scan asks about the same name and printing many times (a card shown twice,
        # several commons of one Pokémon); the catalog answers once per run.
        self._cache: dict[str, Any] = {}

    async def _get(self, client: httpx.AsyncClient, path: str, params: dict[str, str]) -> Any:
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        if key not in self._cache:
            resp = await client.get(f"{self._base}{path}", params=params)
            if resp.status_code == 404:
                self._cache[key] = None
            else:
                resp.raise_for_status()
                self._cache[key] = resp.json()
        return self._cache[key]

    async def _briefs(self, client: httpx.AsyncClient, name: str) -> list[dict[str, Any]]:
        names = [name]
        bare = _SUFFIX.sub("", name)
        if bare != name:
            names.append(bare)
        for query in names:
            found = await self._get(client, "/cards", {"name": f"eq:{query}"})
            if isinstance(found, list) and found:
                return [b for b in found if isinstance(b, dict)]
        found = await self._get(client, "/cards", {"name": name})
        return [b for b in found if isinstance(b, dict)] if isinstance(found, list) else []

    async def lookup(self, read: CardRead) -> Lookup:
        """The printing `read` is, priced. Network or catalog failures come back as a reason,
        never raised: one card the catalog cannot answer must not sink the scan."""
        if read.kind == "other_game":
            return Lookup(None, reason="not a Pokémon card: the catalog has no price for it")
        if not _CARD_NAME.match(read.name) or len(read.name.split()) > _MAX_NAME_WORDS:
            return Lookup(None, reason="what was read does not look like a card name")
        number = parse_number(read.number)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_S, transport=self._transport) as client:
                briefs = await self._briefs(client, read.name)
                numbered: list[dict[str, Any]] = []
                if number is not None:
                    numbered = [b for b in briefs if _same_local(number, str(b.get("localId", "")))]
                    briefs = numbered or briefs
                if not briefs:
                    return Lookup(None, reason="no card by that name in the catalog")
                details = await asyncio.gather(
                    *(self._get(client, f"/cards/{b['id']}", {}) for b in briefs[:_MAX_DETAILS])
                )
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("cards.catalog_failed", error=type(exc).__name__)
            return Lookup(None, reason="the card catalog did not answer")
        found = [d for d in details if isinstance(d, dict) and d.get("id")]
        if not found:
            return Lookup(None, reason="the card catalog did not answer")
        ranked = sorted(found, key=lambda d: score(read, number, d), reverse=True)
        matches = tuple(
            _match(d, first_edition=read.first_edition, finish=read.finish) for d in ranked
        )
        top = score(read, number, ranked[0])
        runner = score(read, number, ranked[1]) if len(ranked) > 1 else -1
        # Taken without asking only when it carries the number that was read, its name is the
        # printed name (not "Charizard" for "Charizard ex"), and its set size does not
        # contradict the one printed after the slash.
        if numbered and top > runner and _agrees(read, number, ranked[0]):
            return Lookup(matches[0], matches[1:4])
        if number is None:
            reason = "the number could not be read"
        elif not numbered:
            reason = "no printing of that name has the number that was read"
        elif top > runner:
            reason = "the closest printing's name or set size differs from what was read"
        else:
            reason = "more than one printing fits what was read"
        return Lookup(None, matches[:4], reason=reason)


def match_json(match: Match) -> dict[str, Any]:
    """A match as stored on a card row (`card_stack_cards.match` and `.candidates`)."""
    price = match.price
    if price is not None and not math.isfinite(price.market):
        # jsonb refuses NaN, which Python's json reads from a catalog answer and writes back.
        price = None
    return {
        "catalog_id": match.catalog_id,
        "name": match.name,
        "number": match.number,
        "set_name": match.set_name,
        "set_total": match.set_total,
        "rarity": match.rarity,
        "illustrator": match.illustrator,
        "types": list(match.types),
        "price": (
            {
                "source": price.source,
                "variant": price.variant,
                "currency": price.currency,
                "market": price.market,
                "low": price.low if price.low is None or math.isfinite(price.low) else None,
                "updated": price.updated,
                "product_id": price.product_id,
                "options": [[k, v] for k, v in price.options if math.isfinite(v)],
            }
            if price is not None
            else None
        ),
        "graded": graded_json(match.graded) if match.graded is not None else None,
    }


def match_from_json(raw: Any) -> Match | None:
    """The stored form back; None for anything that is not one (a row from before a change)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("catalog_id"), str):
        return None
    price_raw = _dict(raw.get("price"))
    market = price_raw.get("market")
    low = price_raw.get("low")
    price = (
        Price(
            source=str(price_raw.get("source", "")),
            variant=str(price_raw.get("variant", "")),
            currency=str(price_raw.get("currency", "USD")),
            market=float(market),
            low=float(low) if isinstance(low, int | float) else None,
            updated=_str(price_raw.get("updated")),
            product_id=_str(price_raw.get("product_id")),
            options=_options(price_raw.get("options")),
        )
        if isinstance(market, int | float)
        else None
    )
    total = raw.get("set_total")
    types = raw.get("types")
    return Match(
        catalog_id=raw["catalog_id"],
        name=str(raw.get("name", "")),
        number=str(raw.get("number", "")),
        set_name=str(raw.get("set_name", "")),
        set_total=total if isinstance(total, int) else None,
        rarity=_str(raw.get("rarity")),
        illustrator=_str(raw.get("illustrator")),
        types=tuple(str(t) for t in types) if isinstance(types, list) else (),
        price=price,
        graded=graded_from_json(raw.get("graded")),
    )


def _options(raw: Any) -> tuple[tuple[str, float], ...]:
    out: list[tuple[str, float]] = []
    for item in raw if isinstance(raw, list) else ():
        if (
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], int | float)
            and not isinstance(item[1], bool)
        ):
            out.append((item[0], float(item[1])))
    return tuple(out)


def with_finish(match: Match, finish: str) -> Match:
    """The match priced as the finish the owner says the copy is: that variant's market, or
    as it was when the catalog has no price for that finish."""
    price = match.price
    if price is None or price.source != "tcgplayer":
        return match
    # The product id stays: TCGplayer lists a printing's finishes under one product, as
    # TCGdex's variants of it share one id.
    for variant, market in price.options:
        if finish_of(variant) == finish:
            return replace(match, price=replace(price, variant=variant, market=market, low=None))
    return match


def card_value(
    match: Match | None, condition: str, grade: tuple[str, str] | None = None
) -> float | None:
    """A raw copy: the near-mint market price scaled to its condition, in the price's own
    currency. A graded copy (company, grade): what that grade sells for, in dollars, or None
    when no sales of it are on record, never the raw price standing in."""
    if match is None:
        return None
    if grade is not None:
        found = match.graded.price(*grade) if match.graded is not None else None
        return found.price if found is not None else None
    if match.price is None:
        return None
    return round(match.price.market * CONDITION_FACTOR.get(condition, 1.0), 2)


def card_currency(match: Match | None, grade: tuple[str, str] | None = None) -> str | None:
    if match is None:
        return None
    if grade is not None:
        return "USD" if card_value(match, "NM", grade) is not None else None
    return match.price.currency if match.price is not None else None
