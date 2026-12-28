"""The whole scan with the vision model, ffmpeg and the catalog faked: photos and a video in,
cards out, the same card kept once, the unsure number re-read, and the value scaled to the
copy's condition."""

import io
import json
from typing import Any

import httpx
import pytest
from PIL import Image

from jbrain import media
from jbrain.api.debug_cards import run_scan
from jbrain.cards.catalog import CardCatalog
from jbrain.cards.pipeline import CardScanner
from jbrain.cards.read import CARDS_TASK
from jbrain.llm import FakeLlmClient, LlmError, LlmRouter
from jbrain.media import SampledFrame


def _jpeg(color: str = "purple") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), color).save(buf, "JPEG")
    return buf.getvalue()


def _card(name: str, number: str | None, **over: Any) -> dict[str, Any]:
    card: dict[str, Any] = {
        "corners": [[300, 100], [700, 100], [700, 900], [300, 900]],
        "kind": "pokemon",
        "name": name,
        "number": number,
        "set_name": None,
        "illustrator": None,
        "hp": None,
        "attacks": [],
        "rarity": None,
        "first_edition": False,
        "condition": "NM",
        "condition_notes": "",
        "confidence": 0.9,
        "number_confidence": 0.95,
    }
    card.update(over)
    return card


def _answer(*cards: dict[str, Any]) -> str:
    return json.dumps({"cards": list(cards)})


def _detail(card_id: str, name: str, local: str, total: int, market: float) -> dict[str, Any]:
    return {
        "id": card_id,
        "localId": local,
        "name": name,
        "set": {"name": "Set", "cardCount": {"official": total}},
        "pricing": {"tcgplayer": {"unit": "USD", "holofoil": {"marketPrice": market}}},
    }


CATALOG = {
    "base1-6": _detail("base1-6", "Gyarados", "6", 102, 50.0),
    "swshp-SWSH223": _detail("swshp-SWSH223", "Mewtwo V", "SWSH223", 0, 10.0),
}


def _tcgdex(request: httpx.Request) -> httpx.Response:
    path = request.url.path.removeprefix("/v2/en")
    if path == "/cards":
        name = request.url.params["name"].removeprefix("eq:")
        return httpx.Response(
            200,
            json=[
                {"id": d["id"], "localId": d["localId"]}
                for d in CATALOG.values()
                if d["name"] == name
            ],
        )
    card = CATALOG.get(path.removeprefix("/cards/"))
    return httpx.Response(200, json=card) if card else httpx.Response(404)


def _scanner(responses: list[str]) -> tuple[CardScanner, FakeLlmClient]:
    fake = FakeLlmClient(responses)
    router = LlmRouter({"local": fake}, {CARDS_TASK: ("local", "test-vision")})
    return CardScanner(router, CardCatalog(transport=httpx.MockTransport(_tcgdex))), fake


async def test_photos_become_priced_cards_most_valuable_first() -> None:
    scanner, fake = _scanner(
        [
            _answer(_card("Mewtwo V", "SWSH223")),
            _answer(
                _card("Gyarados", "6/102", condition="HP"), _card("Sakura", "1", kind="other_game")
            ),
        ]
    )
    result = await scanner.scan_photos([_jpeg(), _jpeg("blue")])
    assert [c.read.name for c in result.cards] == ["Gyarados", "Mewtwo V", "Sakura"]
    gyarados, mewtwo, sakura = result.cards
    # Heavily played: 40% of the near-mint market price.
    assert gyarados.value == 20.0 and mewtwo.value == 10.0 and sakura.value is None
    assert result.total_value == 30.0
    assert gyarados.crop_jpeg is not None and gyarados.timestamp_ms is None
    assert (result.frames, result.stills, result.reads) == (2, 2, 3)
    assert len(fake.calls) == 2


async def test_a_euro_priced_card_is_listed_but_not_added_to_the_dollar_total() -> None:
    CATALOG["eu-1"] = {
        "id": "eu-1",
        "localId": "1",
        "name": "Eevee",
        "set": {"name": "Set", "cardCount": {"official": 10}},
        "pricing": {"cardmarket": {"unit": "EUR", "trend": 4.0}},
    }
    try:
        scanner, _ = _scanner([_answer(_card("Eevee", "1/10"), _card("Mewtwo V", "SWSH223"))])
        result = await scanner.scan_photos([_jpeg()])
    finally:
        del CATALOG["eu-1"]
    eevee = next(c for c in result.cards if c.read.name == "Eevee")
    assert eevee.currency == "EUR" and eevee.value == 4.0
    assert result.total_value == 10.0


async def test_the_same_card_seen_twice_is_kept_once_from_its_surest_read() -> None:
    scanner, _ = _scanner(
        [
            _answer(_card("Mewtwo V", "SWSH223", confidence=0.6)),
            _answer(_card("Mewtwo V", "SWSH223", confidence=0.95, condition="LP")),
        ]
    )
    result = await scanner.scan_photos([_jpeg(), _jpeg()])
    (card,) = result.cards
    assert card.seen == 2 and card.read.confidence == 0.95 and card.value == 8.0


async def test_an_unsure_number_is_re_read_from_the_strip_before_the_catalog() -> None:
    scanner, fake = _scanner(
        [
            _answer(_card("Gyarados", "8/102", number_confidence=0.4)),
            json.dumps({"number": "6/102", "illustrator": "Mitsuhiro Arita", "confidence": 0.9}),
        ]
    )
    result = await scanner.scan_photos([_jpeg()])
    (card,) = result.cards
    assert card.read.number == "6/102" and card.lookup.match is not None
    assert card.read.illustrator == "Mitsuhiro Arita"
    assert len(fake.calls) == 2 and "strip" in fake.calls[1]["user_text"]


async def test_a_card_with_no_outline_is_still_read_and_priced_without_a_crop() -> None:
    scanner, fake = _scanner(
        [_answer(_card("Gyarados", "6/102", corners=[], number_confidence=0.1))]
    )
    result = await scanner.scan_photos([_jpeg()])
    (card,) = result.cards
    assert card.crop_jpeg is None and card.lookup.match is not None
    assert len(fake.calls) == 1


async def test_a_failed_read_is_counted_and_the_rest_carry_on() -> None:
    class _Flaky(FakeLlmClient):
        async def complete(self, **kw: Any) -> Any:
            if not self.calls:
                self.calls.append(kw)
                raise LlmError("boom")
            return await super().complete(**kw)

    fake = _Flaky([_answer(_card("Mewtwo V", "SWSH223"))])
    router = LlmRouter({"local": fake}, {CARDS_TASK: ("local", "test-vision")})
    scanner = CardScanner(router, CardCatalog(transport=httpx.MockTransport(_tcgdex)))
    result = await scanner.scan_photos([_jpeg(), _jpeg()])
    assert result.failed_reads == 1 and [c.read.name for c in result.cards] == ["Mewtwo V"]


async def test_a_video_is_sampled_densely_and_only_its_stills_are_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: dict[str, Any] = {}

    async def sample(video: bytes, **kw: Any) -> list[SampledFrame]:
        asked.update(kw)
        return [SampledFrame(i * 166, _jpeg()) for i in range(12)]

    monkeypatch.setattr(media, "sample_frames_at", sample)
    scanner, fake = _scanner([_answer(_card("Mewtwo V", "SWSH223"))])
    result = await scanner.scan_video(b"clip")
    assert asked["fps"] == 6.0 and asked["longest_edge"] == 1280
    # Twelve identical frames are one held moment: one still, one read.
    assert (result.frames, result.stills) == (12, 1) and len(fake.calls) == 1
    assert result.cards[0].timestamp_ms is not None
    assert set(result.stage_ms) == {"frames", "read"}


async def test_the_probe_scans_one_video_or_only_photos(monkeypatch: pytest.MonkeyPatch) -> None:
    async def sample(video: bytes, **kw: Any) -> list[SampledFrame]:
        return [SampledFrame(0, _jpeg())]

    monkeypatch.setattr(media, "sample_frames_at", sample)
    scanner, _ = _scanner([_answer(_card("Mewtwo V", "SWSH223"))])
    out = await run_scan(scanner, [("video/mp4", b"v")], with_crops=True, started=0.0)
    assert out.kind == "video" and out.cards[0].crop_jpeg_b64
    assert out.cards[0].match is not None and out.cards[0].match.price is not None
    photos = await run_scan(scanner, [("image/jpeg", _jpeg())], with_crops=False, started=0.0)
    assert photos.kind == "photos" and photos.cards[0].crop_jpeg_b64 is None
    with pytest.raises(ValueError, match="one video"):
        await run_scan(
            scanner, [("video/mp4", b"v"), ("image/jpeg", b"p")], with_crops=False, started=0.0
        )
    with pytest.raises(ValueError, match="only videos and photos"):
        await run_scan(scanner, [("application/pdf", b"p")], with_crops=False, started=0.0)
