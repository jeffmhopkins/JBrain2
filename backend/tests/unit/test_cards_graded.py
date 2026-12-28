"""Graded card prices (cards/graded.py): asked by the card's TCGplayer product id alone, read
per company and grade, never guessed for a grade with no sales; a slab read off its label and
priced at its grade in a scan; and the Settings key, stored but never echoed back."""

import asyncio
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from jbrain.auth import service as auth_service
from jbrain.cards.catalog import CardCatalog, Match, Price, card_value, match_from_json, match_json
from jbrain.cards.graded import (
    Graded,
    GradedPrices,
    GradePrice,
    OutOfCredits,
    grade_key,
    graded_from_json,
    graded_json,
    parse_graded,
)
from jbrain.cards.pipeline import CardScanner
from jbrain.cards.read import CARDS_TASK, parse_cards
from jbrain.config import Settings
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

EBAY = {
    "salesByGrade": {
        "psa10": {
            "count": 12,
            "medianPrice": 300.0,
            "smartMarketPrice": {"price": 320.0, "confidence": "high"},
        },
        "psa9": {"count": 40, "medianPrice": 60.0, "smartMarketPrice": {"price": 55.5}},
        "cgc9_5": {"count": 3, "medianPrice": 90.0, "smartMarketPrice": {"price": 400.0}},
        "bgs10": {"count": 0, "medianPrice": 999.0},
        "tag10": {"count": 5, "medianPrice": 80.0},
        "psa11": {"count": 5, "medianPrice": 80.0},
    },
    "smartPriceOutlierByGrade": {"cgc9_5": True},
}


def test_grades_are_read_per_company_and_a_grade_without_sales_has_no_price() -> None:
    graded = parse_graded({"ebay": EBAY}, "610516", "2026-12-28T00:00:00+00:00")
    by = {(p.company, p.grade): p for p in graded.prices}
    # The tracker's estimate leads; its median stands in where it calls the estimate an outlier.
    assert by[("PSA", "10")].price == 320.0 and by[("PSA", "10")].confidence == "high"
    assert by[("PSA", "9")].price == 55.5 and by[("PSA", "9")].sales == 40
    assert by[("CGC", "9.5")].price == 90.0 and by[("CGC", "9.5")].confidence is None
    # No sales, an unknown grader or an impossible grade: nothing, not a guess.
    assert set(by) == {("PSA", "10"), ("PSA", "9"), ("CGC", "9.5")}
    assert [(p.company, p.grade) for p in graded.prices][:2] == [("PSA", "10"), ("PSA", "9")]
    assert grade_key("CGC", "9.5") == "cgc9_5"
    assert parse_graded({}, "1", "").prices == ()
    assert parse_graded({"ebay": {"salesByGrade": []}}, "1", "").prices == ()


def test_graded_prices_round_trip_inside_the_match() -> None:
    graded = Graded(
        "610516", "2026-12-28T00:00:00+00:00", (GradePrice("PSA", "10", 320.0, 12, "high"),)
    )
    match = Match(
        "sv08.5-161",
        "Umbreon ex",
        "161",
        "Prismatic Evolutions",
        131,
        None,
        None,
        (),
        Price("tcgplayer", "holofoil", "USD", 1000.0, None, None, product_id="610516"),
        graded,
    )
    back = match_from_json(json.loads(json.dumps(match_json(match))))
    assert back == match
    assert graded_from_json(graded_json(graded)) == graded
    assert graded_from_json(
        {"product_id": "1", "prices": [{"company": "XYZ", "grade": "10", "price": 1}]}
    ) == Graded("1", "")
    assert graded_from_json(None) is None
    # Raw: the market price scaled to condition. Graded: that grade's sales, never raw.
    assert card_value(back, "LP") == 800.0
    assert card_value(back, "LP", ("PSA", "10")) == 320.0
    assert card_value(back, "NM", ("PSA", "9")) is None
    assert (
        card_value(Match("x", "x", "1", "", None, None, None, (), None), "NM", ("PSA", "10"))
        is None
    )


def test_old_prices_are_stale() -> None:
    old = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    assert Graded("1", old).stale
    assert not Graded("1", datetime.now(UTC).isoformat()).stale
    assert Graded("1", "not a date").stale
    # A stored time with no zone is read as UTC, not a crash.
    assert not Graded("1", datetime.now(UTC).replace(tzinfo=None).isoformat()).stale


def _tracker(status: int = 200, body: Any = None, seen: list[httpx.Request] | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        payload = body if body is not None else {"data": {"tcgPlayerId": "610516", "ebay": EBAY}}
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handle)


async def _key() -> str:
    return "ppt-secret"


async def _no_key() -> str:
    return ""


async def test_only_the_product_id_is_sent_with_the_owners_key() -> None:
    seen: list[httpx.Request] = []
    graded = await GradedPrices(_key, transport=_tracker(seen=seen)).fetch("610516")
    assert graded is not None and graded.price("PSA", "10") is not None
    (request,) = seen
    assert request.url.path == "/api/v2/cards"
    assert dict(request.url.params) == {
        "tcgPlayerId": "610516",
        "includeEbay": "true",
        "limit": "1",
    }
    assert request.headers["authorization"] == "Bearer ppt-secret"


async def test_no_key_or_a_strange_id_asks_nothing() -> None:
    seen: list[httpx.Request] = []
    assert await GradedPrices(_no_key, transport=_tracker(seen=seen)).fetch("610516") is None
    assert await GradedPrices(_key, transport=_tracker(seen=seen)).fetch("6105&x=1") is None
    assert seen == []
    assert not await GradedPrices(_no_key).wired()


@pytest.mark.parametrize(
    ("status", "words"),
    [(401, "refused"), (403, "refused"), (429, "used up")],
)
async def test_a_spent_or_refused_key_stops_the_lookups(status: int, words: str) -> None:
    with pytest.raises(OutOfCredits, match=words):
        await GradedPrices(_key, transport=_tracker(status, {})).fetch("610516")


async def test_an_unknown_card_or_an_answer_about_another_is_no_price() -> None:
    # Kept as "asked, nothing sold", so the card is not asked about again this week.
    for transport in (
        _tracker(404, {}),
        _tracker(body={"data": [{"tcgPlayerId": "1", "ebay": EBAY}]}),
        _tracker(body={"data": []}),
    ):
        found = await GradedPrices(_key, transport=transport).fetch("610516")
        assert found is not None and found.prices == () and not found.stale
    assert await GradedPrices(_key).fetch("٦١٠٥١٦") is None
    with pytest.raises(httpx.HTTPStatusError):
        await GradedPrices(_key, transport=_tracker(500, {})).fetch("610516")


def _read(**over: Any) -> dict[str, Any]:
    card: dict[str, Any] = {
        "corners": [[300, 100], [700, 100], [700, 900], [300, 900]],
        "kind": "pokemon",
        "name": "Umbreon ex",
        "number": "161/131",
        "set_name": None,
        "illustrator": None,
        "hp": None,
        "attacks": [],
        "rarity": None,
        "first_edition": False,
        "condition": "unknown",
        "condition_notes": "",
        "confidence": 0.9,
        "number_confidence": 0.95,
    }
    card.update(over)
    return card


def test_a_slab_label_is_read_only_when_company_and_grade_both_make_sense() -> None:
    reads = parse_cards(
        {
            "cards": [
                _read(slab_company="PSA", slab_grade="10"),
                _read(slab_company="beckett", slab_grade="9.5"),
                _read(slab_company="PSA", slab_grade="10.0"),
                _read(slab_company="PSA", slab_grade=None),
                _read(slab_company="TAG", slab_grade="10"),
                _read(slab_company=None, slab_grade="11"),
                _read(),
            ]
        }
    )
    assert [(r.slab_company, r.slab_grade) for r in reads] == [
        ("PSA", "10"),
        ("BGS", "9.5"),
        ("PSA", "10"),
        (None, None),
        (None, None),
        (None, None),
        (None, None),
    ]


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), "purple").save(buf, "JPEG")
    return buf.getvalue()


UMBREON = {
    "id": "sv08.5-161",
    "localId": "161",
    "name": "Umbreon ex",
    "set": {"name": "Prismatic Evolutions", "cardCount": {"official": 131}},
    "pricing": {
        "tcgplayer": {"unit": "USD", "holofoil": {"marketPrice": 1000.0, "productId": 610516}}
    },
}


def _tcgdex(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/cards"):
        return httpx.Response(200, json=[{"id": UMBREON["id"], "localId": "161"}])
    return httpx.Response(200, json=UMBREON)


def _scanner(answer: dict[str, Any], tracker: httpx.MockTransport | None) -> CardScanner:
    fake = FakeLlmClient([json.dumps({"cards": [answer]})])
    router = LlmRouter({"local": fake}, {CARDS_TASK: ("local", "test-vision")})
    graded = GradedPrices(_key, transport=tracker) if tracker is not None else None
    return CardScanner(router, CardCatalog(transport=httpx.MockTransport(_tcgdex)), graded)


async def test_a_slab_in_a_scan_is_priced_at_its_grade() -> None:
    seen: list[httpx.Request] = []
    scanner = _scanner(_read(slab_company="PSA", slab_grade="9"), _tracker(seen=seen))
    result = await scanner.scan_photos([_jpeg()])
    (card,) = result.cards
    assert card.grade == ("PSA", "9") and card.value == 55.5 and card.currency == "USD"
    assert result.total_value == 55.5
    assert len(seen) == 1


async def test_a_raw_card_keeps_its_raw_price_and_gains_its_graded_ones() -> None:
    scanner = _scanner(_read(condition="NM"), _tracker())
    result = await scanner.scan_photos([_jpeg()])
    (card,) = result.cards
    assert card.value == 1000.0
    graded = card.lookup.match.graded if card.lookup.match else None
    assert graded is not None and graded.price("PSA", "10") is not None


async def test_prices_the_stack_already_has_are_reused_not_bought_again() -> None:
    seen: list[httpx.Request] = []
    known = {"610516": parse_graded({"ebay": EBAY}, "610516", datetime.now(UTC).isoformat())}
    fake = FakeLlmClient([json.dumps({"cards": [_read(slab_company="PSA", slab_grade="10")]})])
    router = LlmRouter({"local": fake}, {CARDS_TASK: ("local", "test-vision")})
    scanner = CardScanner(
        router,
        CardCatalog(transport=httpx.MockTransport(_tcgdex)),
        GradedPrices(_key, transport=_tracker(seen=seen)),
        known,
    )
    (card,) = (await scanner.scan_photos([_jpeg()])).cards
    assert card.value == 320.0 and seen == []


async def test_slabs_are_asked_about_before_raw_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []
    cheap = {**UMBREON, "id": "x-1", "localId": "1", "name": "Eevee"}
    cheap["pricing"] = {
        "tcgplayer": {"unit": "USD", "holofoil": {"marketPrice": 5000.0, "productId": 1}}
    }

    def tcgdex(request: httpx.Request) -> httpx.Response:
        eevee = "Eevee" in str(request.url)
        if request.url.path.endswith("/cards"):
            card = cheap if eevee else UMBREON
            return httpx.Response(200, json=[{"id": card["id"], "localId": card["localId"]}])
        return httpx.Response(200, json=cheap if request.url.path.endswith("x-1") else UMBREON)

    answer = {
        "cards": [
            _read(name="Eevee", number="1/131", condition="NM"),
            _read(slab_company="PSA", slab_grade="10"),
        ]
    }
    fake = FakeLlmClient([json.dumps(answer)])
    router = LlmRouter({"local": fake}, {CARDS_TASK: ("local", "test-vision")})
    scanner = CardScanner(
        router,
        CardCatalog(transport=httpx.MockTransport(tcgdex)),
        GradedPrices(_key, transport=_tracker(seen=seen)),
    )
    monkeypatch.setattr("jbrain.cards.pipeline.MAX_PER_SCAN", 1)
    result = await scanner.scan_photos([_jpeg()])
    # The raw card is worth more, but the slab's price depends on this lookup.
    assert [r.url.params["tcgPlayerId"] for r in seen] == ["610516"]
    slab = next(c for c in result.cards if c.grade is not None)
    assert slab.value == 320.0


async def test_a_spent_key_leaves_the_scan_whole_and_says_why() -> None:
    from jbrain.cards.trace import ScanTrace

    trace = ScanTrace()
    scanner = _scanner(_read(slab_company="PSA", slab_grade="10"), _tracker(429, {}))
    result = await scanner.scan_photos([_jpeg()], trace)
    (card,) = result.cards
    # A slab with no graded price is unpriced, not priced raw.
    assert card.value is None
    step = next(s for s in trace.steps if s.kind == "graded")
    assert step.state == "failed" and "used up" in (step.detail or "")


async def test_without_a_tracker_no_graded_step_runs() -> None:
    from jbrain.cards.trace import ScanTrace

    trace = ScanTrace()
    await _scanner(_read(), None).scan_photos([_jpeg()], trace)
    assert all(s.kind != "graded" for s in trace.steps)


def _settings(**kw: Any) -> Settings:
    kw.setdefault("secure_cookies", False)
    kw.setdefault("database_url", "postgresql+asyncpg://nobody@localhost:1/none")
    return Settings(**kw)


@pytest.fixture
def client() -> Iterator[tuple[TestClient, FastAPI, FakeSettingsStore]]:
    app = create_app(_settings())
    with TestClient(app) as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        assert (
            test_client.post(
                "/api/auth/session", json={"owner_key": key, "device_label": "t"}
            ).status_code
            == 204
        )
        store = FakeSettingsStore()
        app.state.settings_store = store
        yield test_client, app, store


def test_settings_need_the_owner() -> None:
    app = create_app(_settings())
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/settings/card-prices").status_code == 401
        assert anon.put("/api/settings/card-prices", json={"api_key": "x"}).status_code == 401
        assert anon.post("/api/settings/card-prices/test").status_code == 401


def test_the_key_is_stored_never_echoed_and_can_be_cleared(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
) -> None:
    test_client, _, store = client
    assert test_client.get("/api/settings/card-prices").json() == {"key_present": False}
    resp = test_client.put("/api/settings/card-prices", json={"api_key": "  ppt-secret "})
    assert resp.json() == {"key_present": True} and "ppt-secret" not in resp.text
    assert store.values["card_prices_api_key"] == "ppt-secret"
    assert test_client.put("/api/settings/card-prices", json={}).json() == {"key_present": True}
    assert test_client.put("/api/settings/card-prices", json={"api_key": ""}).json() == {
        "key_present": False
    }
    assert test_client.put("/api/settings/card-prices", json={"nope": 1}).status_code == 422


@pytest.mark.parametrize(
    ("key", "status", "body", "ok", "words"),
    [
        ("", 200, None, False, "No key"),
        ("k", 200, None, True, "3 grades"),
        ("k", 401, {}, False, "refused"),
        ("k", 500, {}, False, "did not answer"),
        ("k", 404, {}, False, "no graded prices"),
    ],
)
def test_the_test_button_says_what_happened(
    client: tuple[TestClient, FastAPI, FakeSettingsStore],
    key: str,
    status: int,
    body: Any,
    ok: bool,
    words: str,
) -> None:
    test_client, app, store = client
    store.values["card_prices_api_key"] = key
    app.state.graded_prices = GradedPrices(
        lambda: store.card_prices_api_key(None), transport=_tracker(status, body)
    )
    out = test_client.post("/api/settings/card-prices/test").json()
    assert out["ok"] is ok and words in out["detail"]


PRICING = {
    "tcgplayer": {
        "unit": "USD",
        "normal": {"marketPrice": 0.5, "productId": 7},
        "holofoil": {"marketPrice": 4.0, "productId": 7},
        "reverse-holofoil": {"marketPrice": 1.5, "productId": 7},
        "1stEditionHolofoil": {"marketPrice": 90.0, "productId": 7},
    }
}


def test_a_seen_finish_picks_its_own_price_and_the_rest_are_kept_to_choose_from() -> None:
    from jbrain.cards.catalog import pick_price, with_finish

    unseen = pick_price(PRICING, first_edition=False)
    assert unseen is not None and unseen.variant == "holofoil" and unseen.market == 4.0
    # A copy without the stamp is never offered the 1st Edition price.
    assert [k for k, _ in unseen.options] == ["holofoil", "normal", "reverse-holofoil"]
    plain = pick_price(PRICING, first_edition=False, finish="non_holo")
    assert plain is not None and (plain.variant, plain.market) == ("normal", 0.5)
    rev = pick_price(PRICING, first_edition=False, finish="reverse_holo")
    assert rev is not None and rev.market == 1.5
    first = pick_price(PRICING, first_edition=True, finish="holo")
    assert first is not None and first.market == 90.0
    match = Match("x-1", "Eevee", "1", "Set", 10, None, None, (), unseen)
    # The owner says which copy it is; it is priced again from the kept finishes, round trip.
    back = match_from_json(json.loads(json.dumps(match_json(with_finish(match, "reverse_holo")))))
    assert back is not None and back.price is not None and back.price.market == 1.5
    assert back.price.options == unseen.options
    # A finish the catalog doesn't price leaves the match as it was.
    only = Match(
        "x",
        "x",
        "1",
        "",
        None,
        None,
        None,
        (),
        pick_price({"tcgplayer": {"holofoil": {"marketPrice": 2.0}}}, first_edition=False),
    )
    assert with_finish(only, "non_holo") == only
    assert with_finish(Match("x", "x", "1", "", None, None, None, (), None), "holo").price is None


def test_the_finish_is_read_only_from_the_known_words() -> None:
    reads = parse_cards({"cards": [_read(finish="reverse_holo"), _read(finish="shiny"), _read()]})
    assert [r.finish for r in reads] == ["reverse_holo", "unknown", "unknown"]
