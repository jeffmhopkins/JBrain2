"""A card scan's thinking streamed live (REAL_STREAMING_PLAN.md S4): one hub key per step, a
subscription under the stack that hears every step and no other stack, and a trace that
publishes exactly the thinking it keeps."""

import asyncio
from typing import Any

from jbrain.cards import live as cards_live
from jbrain.cards.trace import ScanTrace
from jbrain.food import live
from jbrain.llm import live as live_parts
from jbrain.llm.types import ReasoningChunk, TextChunk
from tests.unit.test_food_estimate import CTX
from tests.unit.test_food_live import _Notified


def test_a_scan_s_subscription_hears_its_steps_and_no_other_scan_or_stack() -> None:
    hub = live.LiveHub(engine=None)  # type: ignore[arg-type]
    mine: asyncio.Queue[live.Slice] = asyncio.Queue()
    hub._subscribers[mine] = cards_live.prefix("s1", "scan-b")
    # The last scan of this stack, another stack, and a meal: none of them is this scan's.
    for key in (
        cards_live.step_key("s1", "scan-a", 0),
        cards_live.step_key("s1", "scan-b", 0),
        cards_live.step_key("s10", "scan-b", 0),
        "s1",
    ):
        hub.deliver(live.Slice(key, 1, 0, key).payload())
    hub.deliver(live.Slice(cards_live.step_key("s1", "scan-b", 2), 1, 0, "later").payload())
    heard = [mine.get_nowait().meal_id for _ in range(mine.qsize())]
    assert heard == [cards_live.step_key("s1", "scan-b", 0), cards_live.step_key("s1", "scan-b", 2)]
    replay = hub.recent_under(cards_live.prefix("s1", "scan-b"))
    assert [p.text for p in replay] == ["cards:s1:scan-b:0", "later"]


def test_a_key_that_names_no_step_is_skipped_not_raised_on() -> None:
    from jbrain.api.cards import _live_frame

    assert cards_live.step_of("cards:s1:scan:12") == 12
    assert cards_live.step_of("cards:s1:scan:x") is None
    assert cards_live.step_of("cards:s1:scan:" + "9" * 5000) is None
    assert _live_frame(live.Slice("cards:s1:scan:x", 1, 0, "t")) == b""
    # A lone surrogate NOTIFY can carry is replaced, never raised on.
    assert _live_frame(live.Slice("cards:s1:scan:0", 1, 0, "\ud800")).startswith(b"data: ")


async def test_the_trace_publishes_each_step_s_thinking_under_its_own_key(
    monkeypatch: Any,
) -> None:
    notified = _Notified()
    monkeypatch.setattr(live, "scoped_session", notified)
    feed = cards_live.StepFeed(object(), CTX, "s1", "scan", 7)  # type: ignore[arg-type]
    trace = ScanTrace(feed=feed)
    for step in range(2):
        async with trace.step("read", f"Reading frame {step}"):
            await live_parts.heard(ReasoningChunk("Holo "))
            await live_parts.heard(TextChunk("{not thinking}"))
            await live_parts.heard(ReasoningChunk("🔥\x00 card"))
    got = [live.parse(p) for p in notified.payloads]
    by_step: dict[str, str] = {}
    for piece in got:
        assert piece is not None and piece.run == 7
        assert piece.offset == live.units(by_step.get(piece.meal_id, ""))
        by_step[piece.meal_id] = by_step.get(piece.meal_id, "") + piece.text
    # The live view carries exactly what the stored step keeps, control characters dropped.
    assert by_step == {
        cards_live.step_key("s1", "scan", 0): trace.steps[0].reasoning,
        cards_live.step_key("s1", "scan", 1): trace.steps[1].reasoning,
    }
    assert trace.steps[0].reasoning == "Holo 🔥 card"
