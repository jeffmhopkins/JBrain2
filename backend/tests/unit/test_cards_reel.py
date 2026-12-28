"""The card reel (cards/reel.py): the countdown's order, captions and spoken lines, the
manifest it gathers, and that the slideshow page it builds times one line to each card."""

import io
import re
import zipfile
from dataclasses import replace
from typing import Any

import pytest
from PIL import Image

from jbrain.cards.graded import Graded, GradePrice
from jbrain.cards.page import build_site, render_html
from jbrain.cards.reel import (
    MAX_REEL_CARDS,
    ReelError,
    chat_note,
    gather,
    plan_reel,
    reel_page,
    shot_seconds,
    spoken_money,
)
from jbrain.video.narration import NarrationError
from tests.unit.test_cards_page import _card, _stack


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (63, 88), (200, 40, 40)).save(out, "JPEG")
    return out.getvalue()


class _Blobs:
    def __init__(self, data: bytes) -> None:
        self.data = data

    async def exists(self, sha256: str) -> bool:
        return True

    async def get(self, sha256: str) -> bytes:
        return self.data


def _all(_card_: object) -> bool:
    return True


def test_the_reel_counts_down_to_the_most_valuable_card() -> None:
    stack = _stack(*[_card(i, f"Card {i}", float(i * 10)) for i in range(1, 4)])
    plan = plan_reel(stack, _all)
    assert [c.name for c in plan.cards] == ["Card 1", "Card 2", "Card 3"]
    assert plan.captions[0] == "#3 · Card 1 · $10.00"
    assert plan.captions[-1] == "#1 · Card 3 · $30.00"
    assert plan.lines[0].startswith("3 cards, worth about 60 dollars in all.")
    assert plan.lines[0].endswith("Number 3: Card 1, about 10 dollars.")
    assert plan.lines[-1] == "And the top card: Card 3, about 30 dollars."


def test_the_reel_takes_the_top_priced_cards_with_a_picture() -> None:
    cards = [_card(i, f"Card {i}", float(i)) for i in range(1, MAX_REEL_CARDS + 4)]
    cards.append(_card(99, "Unpriced", None))
    plan = plan_reel(_stack(*cards), lambda c: c.name != f"Card {MAX_REEL_CARDS + 3}")
    names = [c.name for c in plan.cards]
    assert len(names) == MAX_REEL_CARDS
    assert "Unpriced" not in names and f"Card {MAX_REEL_CARDS + 3}" not in names
    assert plan.lines[0].startswith(f"The top {MAX_REEL_CARDS} of {len(cards)} cards, worth")


def test_a_stack_with_nothing_to_show_has_no_reel() -> None:
    with pytest.raises(ReelError):
        plan_reel(_stack(_card(1, "Unpriced", None)), _all)
    with pytest.raises(ReelError):
        plan_reel(_stack(_card(1, "No picture", 5.0)), lambda c: False)


def test_one_card_is_the_best_card_and_a_slab_shows_its_grade() -> None:
    raw = _card(1, "Umbreon ex", 90.0)
    assert raw.match is not None
    graded = Graded("1", "2026-12-28T00:00:00+00:00", (GradePrice("PSA", "10", 900.0, 4),))
    card = replace(
        raw, match=replace(raw.match, graded=graded), grade_company="PSA", grade_value="10"
    )
    plan = plan_reel(_stack(card), _all)
    assert plan.lines == ("Umbreon ex, about 900 dollars.",)
    assert plan.captions[0] == "#1 · Umbreon ex · PSA 10 · $900.00"


def test_prices_are_said_the_way_people_say_them() -> None:
    assert spoken_money(0.4, "USD") == "under a dollar"
    assert spoken_money(4.5, "USD") == "about 4.50 dollars"
    assert spoken_money(4.0, "USD") == "about 4 dollars"
    assert spoken_money(1.0, "USD") == "about 1 dollar"
    assert spoken_money(1240.6, "USD") == "about 1,241 dollars"
    assert spoken_money(1.2, "EUR") == "about 1.20 euros"


async def test_gather_puts_each_crop_and_line_in_the_manifest() -> None:
    plan = plan_reel(_stack(*[_card(i, f"Card {i}", float(i)) for i in range(1, 3)]), _all)
    said: list[list[str]] = []

    async def speak(lines: list[str]) -> list[dict[str, Any]]:
        said.append(lines)
        return [{"sha256": "f" * 64, "text": t, "duration_s": 2.0} for t in lines]

    manifest = await gather(plan, _Blobs(_jpeg()), speak)
    assert said == [list(plan.lines)]
    assert [p["name"] for p in manifest["pictures"]] == ["p1.jpg", "p2.jpg"]
    assert manifest["pictures"][0]["width"] == 63
    assert [n["name"] for n in manifest["narration"]] == ["n1.wav", "n2.wav"]
    assert shot_seconds(manifest) == pytest.approx(3.4)


async def test_a_voice_that_fails_makes_a_silent_reel() -> None:
    plan = plan_reel(_stack(_card(1, "Card 1", 5.0)), _all)

    async def broken(lines: list[str]) -> list[dict[str, Any]]:
        raise NarrationError("the voice is down")

    manifest = await gather(plan, _Blobs(_jpeg()), broken)
    assert manifest["narration"] == []
    silent = await gather(plan, _Blobs(_jpeg()), None)
    assert silent["narration"] == [] and shot_seconds(silent) == 3.5


async def test_a_crop_that_is_not_a_picture_is_refused() -> None:
    plan = plan_reel(_stack(_card(1, "Card 1", 5.0)), _all)
    with pytest.raises(ReelError, match="could not be read"):
        await gather(plan, _Blobs(b"not an image"), None)


async def test_the_page_gives_each_card_its_shot_and_line() -> None:
    plan = plan_reel(_stack(*[_card(i, f"Card {i}", float(i)) for i in range(1, 4)]), _all)

    async def speak(lines: list[str]) -> list[dict[str, Any]]:
        return [{"sha256": "f" * 64, "text": t, "duration_s": 2.0} for t in lines]

    manifest = await gather(plan, _Blobs(_jpeg()), speak)
    html, length = reel_page(plan, manifest)
    assert length == pytest.approx(3 * 3.4)
    assert "#1 · Card 3 · $3.00" in html
    assert html.count('data-scene="picture"') == 3
    starts = [
        float(s) for s in re.findall(r'data-scene="narration"[^>]*data-start="([^"]+)"', html)
    ]
    # Each line plays inside its own card's shot.
    assert [int(s // 3.4) for s in starts] == [0, 1, 2]
    note = chat_note(plan, length, narrated=True)
    assert "top 3 cards counting down" in note and "Holiday stack" not in note
    assert "silent" in chat_note(plan, length, narrated=False)
    assert "best card," in chat_note(plan_reel(_stack(_card(1, "A", 5.0)), _all), 5, narrated=True)


async def test_a_hostile_card_name_reaches_the_page_escaped() -> None:
    hostile = '<img src=x onerror=alert(1)>"'
    stack = _stack(_card(1, hostile, 5.0), title="</script><script>alert(2)</script>")
    plan = plan_reel(stack, _all)
    html, _ = reel_page(plan, await gather(plan, _Blobs(_jpeg()), None))
    assert hostile not in html and "<img src=x" not in html
    assert "&lt;img src=x onerror=alert(1)&gt;&quot;" in html
    assert "<script>alert(2)" not in html


def test_the_share_page_carries_the_reel_when_there_is_one() -> None:
    stack = _stack(_card(1, "Card 1", 5.0))
    assert "reel.mp4" not in render_html(stack, {})
    assert 'src="reel.mp4"' in render_html(stack, {}, reel=True)
    with zipfile.ZipFile(io.BytesIO(build_site(stack, {}, b"mp4 bytes"))) as zf:
        assert zf.read("reel.mp4") == b"mp4 bytes"
        assert b'src="reel.mp4"' in zf.read("index.html")
    with zipfile.ZipFile(io.BytesIO(build_site(replace(stack), {}))) as zf:
        assert "reel.mp4" not in zf.namelist()
