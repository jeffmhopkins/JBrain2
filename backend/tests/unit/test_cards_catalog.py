"""Matching a read card to TCGdex with the catalog faked: which printing is taken, when the
owner is asked instead, what price is picked, and that only the name is ever sent."""

import json
from dataclasses import replace
from typing import Any

import httpx

from jbrain.cards.catalog import (
    CardCatalog,
    Match,
    Price,
    match_from_json,
    match_json,
    parse_number,
    pick_price,
)
from jbrain.cards.read import CardRead

READ = CardRead(
    corners=(),
    kind="pokemon",
    name="Mewtwo ex",
    number="064/128",
    set_name=None,
    illustrator="5ban Graphics",
    hp=230,
    attacks=(),
    rarity=None,
    first_edition=False,
    condition="NM",
    condition_notes="",
    confidence=0.9,
    number_confidence=0.9,
)


def _detail(card_id: str, local: str, total: int, **over: Any) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "id": card_id,
        "localId": local,
        "name": "Mewtwo ex",
        "hp": 230,
        "illustrator": "5ban Graphics",
        "rarity": "Double rare",
        "types": ["Psychic"],
        "set": {"name": "30th Celebration", "cardCount": {"official": total, "total": 161}},
        "pricing": {
            "tcgplayer": {
                "unit": "USD",
                "updated": "2026-12-27T14:34:09Z",
                "holofoil": {"marketPrice": 0.64, "lowPrice": 0.15},
            }
        },
    }
    detail.update(over)
    return detail


CATALOG: dict[str, Any] = {
    "30th-064": _detail("30th-064", "064", 128),
    "30th-151": _detail("30th-151", "151", 128, illustrator="Yano Keiji"),
    "old-64": _detail("old-64", "64", 99, illustrator="Someone", hp=180),
}


class _Tcgdex:
    def __init__(self, catalog: dict[str, Any], *, fail: bool = False) -> None:
        self.catalog = catalog
        self.fail = fail
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            return httpx.Response(503)
        path = request.url.path.removeprefix("/v2/en")
        if path == "/cards":
            name = request.url.params["name"].removeprefix("eq:").lower()
            briefs = [
                {"id": d["id"], "localId": d["localId"], "name": d["name"]}
                for d in self.catalog.values()
                if d["name"].lower() == name
            ]
            return httpx.Response(200, json=briefs)
        card = self.catalog.get(path.removeprefix("/cards/"))
        return httpx.Response(200, json=card) if card else httpx.Response(404)


def _catalog(fake: _Tcgdex) -> CardCatalog:
    return CardCatalog(transport=httpx.MockTransport(fake))


def test_numbers_parse_with_and_without_a_set_size() -> None:
    n = parse_number("064 / 128")
    assert n is not None and (n.local, n.digits, n.total) == ("064", 64, 128)
    promo = parse_number("swsh223")
    assert promo is not None and (promo.local, promo.digits, promo.total) == ("SWSH223", None, None)
    assert parse_number(None) is None and parse_number("/128") is None


async def test_the_printing_with_the_number_and_set_size_is_taken_and_priced() -> None:
    fake = _Tcgdex(CATALOG)
    lookup = await _catalog(fake).lookup(READ)
    assert lookup.match is not None and lookup.match.catalog_id == "30th-064"
    assert lookup.match.set_total == 128 and lookup.match.types == ("Psychic",)
    price = lookup.match.price
    assert price is not None and (price.variant, price.market) == ("holofoil", 0.64)


async def test_only_the_cards_name_reaches_the_catalog() -> None:
    fake = _Tcgdex(CATALOG)
    await _catalog(fake).lookup(READ)
    sent = {str(r.url) for r in fake.requests}
    assert all("5ban" not in u and "230" not in u for u in sent)
    queries = [dict(r.url.params) for r in fake.requests if r.url.path.endswith("/cards")]
    assert queries == [{"name": "eq:Mewtwo ex"}]


async def test_a_misread_number_is_asked_about_with_candidates() -> None:
    lookup = await _catalog(_Tcgdex(CATALOG)).lookup(replace(READ, number="054/128"))
    assert lookup.match is None
    assert lookup.reason == "no printing of that name has the number that was read"
    assert lookup.candidates[0].catalog_id == "30th-064"


async def test_an_unread_number_is_asked_about() -> None:
    lookup = await _catalog(_Tcgdex(CATALOG)).lookup(replace(READ, number=None))
    assert lookup.match is None and lookup.reason == "the number could not be read"
    assert {c.catalog_id for c in lookup.candidates} == set(CATALOG)


async def test_two_printings_that_fit_equally_are_asked_about() -> None:
    twins = {
        "a-64": _detail("a-64", "64", 128),
        "b-64": _detail("b-64", "064", 128),
    }
    lookup = await _catalog(_Tcgdex(twins)).lookup(READ)
    assert lookup.match is None and lookup.reason == "more than one printing fits what was read"
    assert len(lookup.candidates) == 2


async def test_the_bare_name_is_offered_but_never_taken_for_a_suffixed_card() -> None:
    # "Gyarados V" is not "Gyarados": the plain card is a candidate to ask about.
    bare = {"x-6": _detail("x-6", "6", 102, name="Gyarados", hp=100, illustrator=None)}
    read = replace(READ, name="Gyarados V", number="6/102", illustrator=None, hp=100)
    lookup = await _catalog(_Tcgdex(bare)).lookup(read)
    assert lookup.match is None and lookup.candidates[0].catalog_id == "x-6"
    assert lookup.reason == "the closest printing's name or set size differs from what was read"


async def test_a_lone_printing_whose_set_size_contradicts_the_read_is_asked_about() -> None:
    lone = {"y-64": _detail("y-64", "64", 102)}
    lookup = await _catalog(_Tcgdex(lone)).lookup(READ)
    assert lookup.match is None and lookup.candidates[0].catalog_id == "y-64"


async def test_text_that_is_not_a_card_name_never_leaves_the_box() -> None:
    fake = _Tcgdex(CATALOG)
    for name in ("Dear Jeff, your appointment is at 3pm on Tuesday", "123 Main St", "a" * 50):
        lookup = await _catalog(fake).lookup(replace(READ, name=name))
        assert (
            lookup.match is None and lookup.reason == "what was read does not look like a card name"
        )
    assert fake.requests == []


async def test_an_unknown_card_and_a_non_pokemon_card_get_reasons() -> None:
    fake = _Tcgdex(CATALOG)
    unknown = await _catalog(fake).lookup(replace(READ, name="Nonesuch"))
    assert unknown.match is None and unknown.reason == "no card by that name in the catalog"
    before = len(fake.requests)
    uno = await _catalog(fake).lookup(replace(READ, kind="other_game", name="Sakura"))
    assert uno.match is None and "not a Pokémon card" in uno.reason
    assert len(fake.requests) == before


async def test_a_catalog_outage_is_a_reason_not_an_error() -> None:
    lookup = await _catalog(_Tcgdex(CATALOG, fail=True)).lookup(READ)
    assert lookup.match is None and lookup.reason == "the card catalog did not answer"


async def test_the_same_name_is_asked_once_per_scan() -> None:
    fake = _Tcgdex(CATALOG)
    catalog = _catalog(fake)
    await catalog.lookup(READ)
    count = len(fake.requests)
    await catalog.lookup(READ)
    assert len(fake.requests) == count


def test_price_prefers_this_copys_variant() -> None:
    pricing = {
        "tcgplayer": {
            "unit": "USD",
            "1stEditionHolofoil": {"marketPrice": 300.0},
            "unlimitedHolofoil": {"marketPrice": 50.0},
            "reverseHolofoil": {"marketPrice": 9.0},
        }
    }
    first = pick_price(pricing, first_edition=True)
    unlimited = pick_price(pricing, first_edition=False)
    assert first is not None and first.variant == "1stEditionHolofoil"
    assert unlimited is not None and unlimited.variant == "unlimitedHolofoil"
    only_first = {"tcgplayer": {"1stEditionHolofoil": {"marketPrice": 300.0}}}
    assert pick_price(only_first, first_edition=False) is None
    reverse_only = pick_price(
        {"tcgplayer": {"reverseHolofoil": {"marketPrice": 2}}}, first_edition=False
    )
    assert reverse_only is not None and reverse_only.market == 2.0


def test_price_falls_back_to_cardmarket_and_then_to_nothing() -> None:
    market = pick_price(
        {"cardmarket": {"unit": "EUR", "trend": 0.69, "low": 0.02}}, first_edition=False
    )
    assert market is not None and (market.source, market.currency, market.market) == (
        "cardmarket",
        "EUR",
        0.69,
    )
    assert (
        pick_price({"tcgplayer": {"holofoil": {"marketPrice": None}}}, first_edition=False) is None
    )
    assert pick_price(None, first_edition=False) is None


def test_a_stored_match_round_trips_and_drops_a_price_jsonb_would_refuse() -> None:
    price = Price("tcgplayer", "holofoil", "USD", 12.5, 3.0, "2026-12-27")
    match = Match(
        "base1-6", "Gyarados", "6", "Base Set", 102, "Rare Holo", "Arita", ("Water",), price
    )
    assert match_from_json(json.loads(json.dumps(match_json(match)))) == match
    nan = replace(match, price=replace(price, market=float("nan")))
    assert match_json(nan)["price"] is None
    low_nan = match_json(replace(match, price=replace(price, low=float("inf"))))
    assert low_nan["price"]["low"] is None
    json.dumps(match_json(nan), allow_nan=False)
