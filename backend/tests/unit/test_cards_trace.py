"""The scan's working as the owner sees it: a step per thing the box did, the model's thinking
streamed into the step it belongs to, each card named as it is found, and a failed step
marked without stopping the rest."""

import asyncio
import json
from typing import Any

import httpx
import pytest

from jbrain import media
from jbrain.cards import trace as trace_mod
from jbrain.cards.catalog import CardCatalog
from jbrain.cards.pipeline import CardScanner
from jbrain.cards.read import CARDS_TASK
from jbrain.cards.trace import MAX_REASONING_CHARS, ScanTrace, card_label
from jbrain.llm import FakeLlmClient, LlmError, LlmRouter, live
from jbrain.llm.types import ReasoningChunk, TextChunk
from jbrain.media import SampledFrame
from tests.unit.test_cards_pipeline import _answer, _card, _jpeg, _tcgdex


class _Thinking(FakeLlmClient):
    """Streams a line of thinking (and a slice of answer, which the trace leaves out) before
    each answer, as the real adapter does through `llm.live`."""

    async def complete(self, **kw: Any) -> Any:
        await live.heard(ReasoningChunk(f"thinking {len(self.calls) + 1}. "))
        await live.heard(TextChunk('{"cards"'))
        return await super().complete(**kw)


def _scanner(fake: FakeLlmClient) -> CardScanner:
    router = LlmRouter({"local": fake}, {CARDS_TASK: ("local", "test-vision")})
    return CardScanner(router, CardCatalog(transport=httpx.MockTransport(_tcgdex)))


async def test_each_step_carries_its_cards_its_words_and_its_own_thinking() -> None:
    stored: list[list[dict[str, Any]]] = []

    async def flush(steps: list[dict[str, Any]]) -> None:
        stored.append(steps)

    trace = ScanTrace(flush)
    fake = _Thinking(
        [
            _answer(_card("Gyarados", "8/102", number_confidence=0.4, condition="HP")),
            json.dumps({"number": "6/102", "confidence": 0.9}),
            _answer(_card("Pikachu", "999/1")),
        ]
    )
    await _scanner(fake).scan_photos([_jpeg(), _jpeg("blue")], trace)
    steps = trace.as_json()
    assert [(s["kind"], s["title"]) for s in steps] == [
        ("read", "Reading photo 1 of 2"),
        ("zoom", "Zooming in on Gyarados's number"),
        ("match", "Looking up Gyarados 6/102"),
        ("read", "Reading photo 2 of 2"),
        ("match", "Looking up Pikachu 999/1"),
    ]
    read, zoom, match, _, miss = steps
    # The read and the zoom knew it as 8/102; once the strip said 6/102 they name that card.
    assert read["cards"] == zoom["cards"] == match["cards"] == ["Gyarados 6/102"]
    assert read["detail"] == "Found 1 card: Gyarados 8/102."
    assert zoom["detail"] == "Read it as 6/102, was 8/102."
    assert match["detail"] == (
        "It's Gyarados, Set 6. Worth $20.00 in HP (tcgplayer holofoil market $50.00)."
    )
    assert miss["detail"].startswith("No match: ")
    # Each call's thinking lands in its own step, and the answer's text in none.
    assert (read["reasoning"], zoom["reasoning"]) == ("thinking 1. ", "thinking 2. ")
    assert match["reasoning"] == ""
    assert all(s["state"] == "done" and s["ms"] is not None for s in steps)
    # Stored as it went: the first write is the first step, open.
    assert stored[0][0]["state"] == "active" and stored[-1] == steps


async def test_a_read_the_model_did_not_answer_is_marked_and_the_rest_carry_on() -> None:
    class _Flaky(FakeLlmClient):
        async def complete(self, **kw: Any) -> Any:
            if not self.calls:
                self.calls.append(kw)
                raise LlmError("boom")
            return await super().complete(**kw)

    trace = ScanTrace()
    await _scanner(_Flaky([_answer()])).scan_photos([_jpeg(), _jpeg()], trace)
    first, second = trace.steps
    assert first.state == "failed" and first.detail == "The model didn't answer: boom"
    assert second.state == "done" and second.detail == "No card in this one."


async def test_a_zoom_that_is_no_surer_keeps_the_number_and_one_that_fails_says_so() -> None:
    class _ZoomFails(FakeLlmClient):
        async def complete(self, **kw: Any) -> Any:
            if "strip" in kw["user_text"] and len(self.calls) > 1:
                self.calls.append(kw)
                raise LlmError("gone")
            return await super().complete(**kw)

    trace = ScanTrace()
    fake = _ZoomFails(
        [
            _answer(
                _card("Gyarados", "6/102", number_confidence=0.5),
                _card("Mewtwo V", "SWSH223", number_confidence=0.5),
            ),
            json.dumps({"number": "9/102", "confidence": 0.2}),
        ]
    )
    await _scanner(fake).scan_photos([_jpeg()], trace)
    zooms = [s for s in trace.steps if s.kind == "zoom"]
    assert zooms[0].detail == "Kept 6/102: the closer look was no surer."
    assert zooms[1].state == "failed" and zooms[1].detail == "The model didn't answer: gone"


async def test_a_video_opens_with_the_stills_it_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    async def sample(video: bytes, **kw: Any) -> list[SampledFrame]:
        return [SampledFrame(i * 166, _jpeg()) for i in range(12)]

    monkeypatch.setattr(media, "sample_frames_at", sample)
    trace = ScanTrace()
    await _scanner(FakeLlmClient([_answer(_card("Mewtwo V", "SWSH223"))])).scan_video(
        b"clip", trace
    )
    frames, read, _ = trace.steps
    assert frames.kind == "frames" and frames.detail is not None
    assert frames.detail.startswith("Kept 1 still of 12 frames")
    assert read.title == "Reading still 1 of 1"


async def test_writes_are_spaced_out_but_a_step_boundary_always_writes() -> None:
    writes: list[int] = []

    async def flush(steps: list[dict[str, Any]]) -> None:
        writes.append(len(steps))

    trace = ScanTrace(flush, every_s=3600)
    async with trace.step("read", "Reading photo 1 of 1") as step:
        for _ in range(5):
            await live.heard(ReasoningChunk("hmm "))
    # Opened and closed, each written once; the thinking in between waited for the close.
    assert writes == [1, 1] and step.reasoning == "hmm " * 5


async def test_thinking_keeps_its_end_and_a_step_raised_out_of_reads_failed() -> None:
    trace = ScanTrace()
    with pytest.raises(RuntimeError, match="catalog down"):
        async with trace.step("match", "Looking up Eevee") as opened:
            opened.think("x" * MAX_REASONING_CHARS)
            opened.think("the end")
            raise RuntimeError("catalog down")
    (step,) = trace.steps
    assert len(step.reasoning) == MAX_REASONING_CHARS
    assert step.reasoning.startswith("…") and step.reasoning.endswith("the end")
    assert step.state == "failed" and step.detail == "catalog down"
    await trace.note("stopped", "The scan stopped", "no model")
    assert trace.steps[-1].state == "failed" and trace.steps[-1].ms == 0


def test_a_card_with_no_name_or_number_still_has_a_label() -> None:
    assert card_label("Eevee", None) == "Eevee"
    assert card_label("", "1/10") == "Unnamed card 1/10"


async def test_a_stray_control_character_is_dropped_and_a_failed_write_costs_nothing() -> None:
    async def refuse(steps: list[dict[str, Any]]) -> None:
        raise RuntimeError("jsonb said no")

    trace = ScanTrace(refuse)
    async with trace.step("read", "Reading\x00 photo 1 of 1") as step:
        step.think("a\x00b\nc\x07")
        step.end("Found\x00 1 card")
    (stored,) = trace.as_json()
    assert stored["reasoning"] == "ab\nc" and stored["detail"] == "Found 1 card"
    assert stored["title"] == "Reading photo 1 of 1" and stored["state"] == "done"


async def test_a_canceled_step_reads_canceled() -> None:
    trace = ScanTrace()

    async def run() -> None:
        async with trace.step("read", "Reading photo 1 of 1"):
            await asyncio.sleep(10)

    task = asyncio.create_task(run())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert trace.steps[0].state == "failed" and trace.steps[0].detail == "canceled"


async def test_a_long_trace_keeps_only_the_end_of_finished_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(trace_mod, "MAX_TOTAL_REASONING_CHARS", 100)
    monkeypatch.setattr(trace_mod, "KEPT_DONE_CHARS", 10)
    stored: list[list[dict[str, Any]]] = []

    async def flush(steps: list[dict[str, Any]]) -> None:
        stored.append(steps)

    trace = ScanTrace(flush)
    for i in range(3):
        async with trace.step("read", f"Reading photo {i + 1} of 3") as step:
            step.think("x" * 60 + str(i))
    lengths = [len(s["reasoning"]) for s in stored[-1]]
    # The oldest finished steps are trimmed until the whole fits; the newest keeps its all.
    assert lengths == [10, 10, 61] and stored[-1][0]["reasoning"].endswith("0")


async def test_a_watch_runs_beside_the_routers_own_sink_and_a_failing_one_is_ignored() -> None:
    seen: list[str] = []

    async def router_sink(part: Any) -> None:
        seen.append("router")

    async def broken(part: Any) -> None:
        raise RuntimeError("no")

    with live.watching(broken), live.listening(router_sink):
        await live.heard(ReasoningChunk("x"))
    assert seen == ["router"]
    await live.heard(ReasoningChunk("outside"))
    assert seen == ["router"]
