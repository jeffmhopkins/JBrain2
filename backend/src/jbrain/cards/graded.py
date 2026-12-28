"""What a graded copy of a card sells for, by grading company and grade (PokemonPriceTracker).

The catalog (TCGdex) prices raw cards only. Graded sales come from PokemonPriceTracker's API,
which tracks sold slabs on eBay and Fanatics Collect. It is asked with the card's TCGplayer
product id and nothing else, the identity the catalog already settled; no picture, name or
anything about the owner is sent. The key is the owner's own, pasted in Settings (the free plan
is 100 credits a day, and one card costs two).

A grade with no tracked sales has no price. It is left out rather than worked out from a
neighboring grade or the raw price: a guessed PSA 10 is worse than none.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

log = structlog.get_logger()

DEFAULT_BASE_URL = "https://www.pokemonpricetracker.com/api/v2"
_TIMEOUT_S = 15.0
COMPANIES = ("PSA", "CGC", "BGS", "SGC")
GRADES = ("10", "9.5", "9", "8.5", "8", "7", "6", "5", "4", "3", "2", "1")
# A scan of a big stack must not spend a whole free day of credits on its own commons.
MAX_PER_SCAN = 40
# Graded prices move slowly; a card priced within this is not asked about again.
FRESH_DAYS = 7


def grade_key(company: str, grade: str) -> str:
    """The API's spelling of a grade: PSA 10 → psa10, CGC 9.5 → cgc9_5."""
    return f"{company.lower()}{grade.replace('.', '_')}"


@dataclass(frozen=True)
class GradePrice:
    company: str
    grade: str
    price: float
    sales: int
    confidence: str | None = None


@dataclass(frozen=True)
class Graded:
    """Graded prices for one printing, in dollars, when they were asked for, and from where."""

    product_id: str
    fetched: str
    prices: tuple[GradePrice, ...] = field(default=())
    source: str = "pokemonpricetracker"

    def price(self, company: str, grade: str) -> GradePrice | None:
        return next((p for p in self.prices if p.company == company and p.grade == grade), None)

    @property
    def stale(self) -> bool:
        try:
            when = datetime.fromisoformat(self.fetched)
        except ValueError:
            return True
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return (datetime.now(UTC) - when).days >= FRESH_DAYS


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def _key_grade(key: str) -> tuple[str, str] | None:
    for company in COMPANIES:
        low = company.lower()
        if key.startswith(low):
            grade = key[len(low) :].replace("_", ".")
            return (company, grade) if grade in GRADES else None
    return None


def parse_graded(card: Any, product_id: str, fetched: str) -> Graded:
    """The card object's `ebay.salesByGrade` as prices. A grade with no sales, or no usable
    figure, is dropped. The tracker's own current estimate leads; its median stands in where
    it flags that estimate as an outlier."""
    ebay = card.get("ebay") if isinstance(card, dict) else None
    by_grade = ebay.get("salesByGrade") if isinstance(ebay, dict) else None
    outliers = ebay.get("smartPriceOutlierByGrade") if isinstance(ebay, dict) else None
    outliers = outliers if isinstance(outliers, dict) else {}
    prices: list[GradePrice] = []
    for key, raw in (by_grade or {}).items() if isinstance(by_grade, dict) else ():
        which = _key_grade(str(key))
        if which is None or not isinstance(raw, dict):
            continue
        count = raw.get("count")
        sales = count if isinstance(count, int) and not isinstance(count, bool) else 0
        if sales <= 0:
            continue
        smart = raw.get("smartMarketPrice")
        smart = smart if isinstance(smart, dict) else {}
        estimate = None if outliers.get(key) is True else _number(smart.get("price"))
        price = estimate or _number(raw.get("medianPrice")) or _number(raw.get("averagePrice"))
        if price is None:
            continue
        confidence = smart.get("confidence") if estimate is not None else None
        prices.append(
            GradePrice(
                company=which[0],
                grade=which[1],
                price=round(price, 2),
                sales=sales,
                confidence=str(confidence)[:20] if isinstance(confidence, str) else None,
            )
        )
    order = {g: i for i, g in enumerate(GRADES)}
    prices.sort(key=lambda p: (COMPANIES.index(p.company), order[p.grade]))
    return Graded(product_id=product_id, fetched=fetched, prices=tuple(prices))


def graded_json(graded: Graded) -> dict[str, Any]:
    return {
        "source": graded.source,
        "product_id": graded.product_id,
        "fetched": graded.fetched,
        "prices": [
            {
                "company": p.company,
                "grade": p.grade,
                "price": p.price,
                "sales": p.sales,
                "confidence": p.confidence,
            }
            for p in graded.prices
        ],
    }


def graded_from_json(raw: Any) -> Graded | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("product_id"), str):
        return None
    prices: list[GradePrice] = []
    for p in raw.get("prices") or ():
        if not isinstance(p, dict):
            continue
        company, grade, price = p.get("company"), p.get("grade"), _number(p.get("price"))
        if company not in COMPANIES or grade not in GRADES or price is None:
            continue
        sales = p.get("sales")
        confidence = p.get("confidence")
        prices.append(
            GradePrice(
                company=str(company),
                grade=str(grade),
                price=price,
                sales=sales if isinstance(sales, int) and not isinstance(sales, bool) else 0,
                confidence=confidence if isinstance(confidence, str) else None,
            )
        )
    return Graded(
        product_id=raw["product_id"],
        fetched=str(raw.get("fetched") or ""),
        prices=tuple(prices),
        source=str(raw.get("source") or "pokemonpricetracker"),
    )


class OutOfCredits(Exception):
    """The key's daily credits are spent, or it was refused: later cards are not asked."""


KeyProvider = Callable[[], Awaitable[str]]


class GradedPrices:
    def __init__(
        self,
        key: KeyProvider,
        base_url: str = DEFAULT_BASE_URL,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._key = key
        self._base = base_url.rstrip("/")
        self._transport = transport

    async def wired(self) -> bool:
        return bool(self._base and await self._key())

    async def fetch(self, product_id: str) -> Graded | None:
        """Graded prices for one TCGplayer product, or None when there is no key. A card the
        tracker does not know comes back with no prices, so it is not asked about again
        within the week. Raises `OutOfCredits` on a spent or refused key and
        `httpx.HTTPError` when the tracker could not be reached."""
        key = await self._key()
        if not key or not self._base or not (product_id.isascii() and product_id.isdigit()):
            return None
        async with httpx.AsyncClient(timeout=_TIMEOUT_S, transport=self._transport) as client:
            resp = await client.get(
                f"{self._base}/cards",
                params={"tcgPlayerId": product_id, "includeEbay": "true", "limit": "1"},
                headers={"Authorization": f"Bearer {key}"},
            )
        if resp.status_code in (401, 403):
            raise OutOfCredits("the graded price key was refused")
        if resp.status_code == 429:
            raise OutOfCredits("the graded price credits for today are used up")
        now = datetime.now(UTC).isoformat()
        if resp.status_code == 404:
            return Graded(product_id, now)
        resp.raise_for_status()
        body = resp.json()
        data = body.get("data") if isinstance(body, dict) and "data" in body else body
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict):
            return Graded(product_id, now)
        if str(data.get("tcgPlayerId", product_id)) != product_id:
            # An answer about some other card is no answer about this one.
            log.warning("cards.graded_mismatch", asked=product_id)
            return Graded(product_id, now)
        return parse_graded(data, product_id, now)
