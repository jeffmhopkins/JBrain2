"""Reading cards with the vision model faked: what is sent, how a sloppy answer is taken,
when the enlarged number strip wins, and that a frame never leaves the box."""

import io
import json
from typing import Any

import pytest
from PIL import Image

from jbrain.cards.read import CARDS_TASK, CardRead, parse_cards, read_frame, reread_number
from jbrain.llm import FakeLlmClient, LlmError, LlmRouter


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "purple").save(buf, "JPEG")
    return buf.getvalue()


def _router(fake: FakeLlmClient, provider: str = "local") -> LlmRouter:
    return LlmRouter({provider: fake}, {CARDS_TASK: (provider, "test-vision")})


def _card(**over: Any) -> dict[str, Any]:
    card: dict[str, Any] = {
        "corners": [[100, 50], [600, 50], [600, 950], [100, 950]],
        "kind": "pokemon",
        "name": "Mewtwo ex",
        "number": "054/128",
        "set_name": None,
        "illustrator": "5ban Graphics",
        "hp": 230,
        "attacks": ["Photon Bullets", "Psychic Powers"],
        "rarity": "double rare",
        "first_edition": False,
        "condition": "NM",
        "condition_notes": "sharp corners",
        "confidence": 0.9,
        "number_confidence": 0.5,
    }
    card.update(over)
    return card


def _read(**over: Any) -> CardRead:
    (read,) = parse_cards({"cards": [_card(**over)]})
    return read


def test_a_full_answer_becomes_a_read_with_corners_scaled_to_the_frame() -> None:
    read = _read()
    assert read.name == "Mewtwo ex" and read.number == "054/128"
    assert read.corners == ((0.1, 0.05), (0.6, 0.05), (0.6, 0.95), (0.1, 0.95))
    assert read.attacks == ("Photon Bullets", "Psychic Powers")
    assert read.hp == 230 and read.condition == "NM"


def test_a_sloppy_answer_is_cleaned_not_dropped() -> None:
    read = _read(
        corners=[[0, 0], [2000, -5], [1000, 1000]],
        kind="baseball",
        hp=True,
        attacks="Psychic",
        condition="mint",
        confidence=7,
        number_confidence="high",
        name="  Mewtwo   ex ",
    )
    assert read.corners == ()
    assert read.kind == "pokemon" and read.condition == "unknown"
    assert read.hp is None and read.attacks == ()
    assert read.confidence == 1.0 and read.number_confidence == 0.0
    assert read.name == "Mewtwo ex"


def test_corners_out_of_range_are_clamped_and_bad_points_mean_no_outline() -> None:
    assert _read(corners=[[-10, 0], [1200, 0], [1000, 1000], [0, 1000]]).corners[1] == (1.0, 0.0)
    assert _read(corners=[[0, 0], [1, "x"], [1, 1], [0, 1]]).corners == ()
    assert _read(corners=[[0, 0], [1], [1, 1], [0, 1]]).corners == ()


def test_entries_without_a_name_and_non_answers_give_nothing() -> None:
    assert parse_cards({"cards": [_card(name=""), "junk", _card(name=None)]}) == []
    assert parse_cards(None) == []
    assert parse_cards({"cards": "none"}) == []


async def test_read_frame_sends_the_frame_with_the_schema() -> None:
    fake = FakeLlmClient([json.dumps({"cards": [_card()]})])
    reads = await read_frame(_router(fake), _jpeg())
    assert [r.name for r in reads] == ["Mewtwo ex"]
    (call,) = fake.calls
    assert call["json_schema"]["required"] == ["cards"]
    assert len(call["images"]) == 1 and call["images"][0].media_type == "image/jpeg"


async def test_a_frame_is_never_sent_off_the_box() -> None:
    fake = FakeLlmClient([json.dumps({"cards": []})])
    with pytest.raises(LlmError, match="local-only"):
        await read_frame(_router(fake, provider="anthropic"), _jpeg())
    assert fake.calls == []


async def test_a_surer_strip_read_replaces_the_number() -> None:
    answer = {"number": "064/128", "illustrator": "5ban Graphics", "confidence": 0.95}
    fake = FakeLlmClient([json.dumps(answer)])
    read = await reread_number(_router(fake), _read(illustrator=None), _jpeg())
    assert read.number == "064/128" and read.number_confidence == 0.95
    assert read.illustrator == "5ban Graphics"
    assert fake.calls[0]["json_schema"]["required"] == ["number", "illustrator", "confidence"]


async def test_a_less_sure_or_empty_strip_read_keeps_the_first_number() -> None:
    for answer in (
        {"number": "064/128", "illustrator": None, "confidence": 0.3},
        {"number": None, "illustrator": None, "confidence": 0.99},
    ):
        fake = FakeLlmClient([json.dumps(answer)])
        read = await reread_number(_router(fake), _read(), _jpeg())
        assert read.number == "054/128"


def test_text_a_card_can_steer_never_carries_control_characters_or_a_huge_hp() -> None:
    # A NUL (refused by Postgres text) or an HP no int4 holds would wedge the stack's save.
    (read,) = parse_cards(
        {"cards": [_card(name="Pika\x00chu\x07", illustrator="A\x00B", hp=2**40)]}
    )
    assert read.name == "Pikachu" and read.illustrator == "AB" and read.hp is None
    (ok,) = parse_cards({"cards": [_card(hp=340)]})
    assert ok.hp == 340
