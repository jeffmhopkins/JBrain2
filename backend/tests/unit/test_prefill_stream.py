"""A Gufo call reads its own prefill off its own stream (`prompt_progress`), so a chat's bar
never shows a helper's: which session the engine gave a call is not the box's to know."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

import httpx
import pytest

from jbrain import box_events, model_calls
from jbrain.llm import local_catalog, openai_slot_fit, prefill
from jbrain.llm.openai_compat import OpenAiCompatClient
from jbrain.llm.router import LlmRouter
from jbrain.llm.types import LlmClient, LlmTurn, PromptProgress, TextChunk, UserMessage

GUFO = local_catalog.GUFO_QWEN4_ID


def _progress(total: Any, cache: Any, processed: Any) -> dict[str, Any]:
    return {
        "choices": [{"index": 0, "delta": {}}],
        "prompt_progress": {"total": total, "cache": cache, "processed": processed, "time_ms": 9},
    }


_ANSWER = [
    {"choices": [{"index": 0, "delta": {"content": "hi"}}]},
    {
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 1},
    },
]


def _client(events: list[dict[str, Any]], sent: list[dict[str, Any]]) -> OpenAiCompatClient:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    return OpenAiCompatClient(
        "http://local-llm:8080/v1", "", provider="local", transport=httpx.MockTransport(handle)
    )


async def _parts(client: OpenAiCompatClient, model: str) -> list[Any]:
    return [
        p
        async for p in client.converse_stream(
            model=model, system="s", messages=[UserMessage(text="q")], tools=[], max_tokens=16
        )
    ]


async def test_gufo_is_asked_for_progress_and_its_reading_comes_first() -> None:
    sent: list[dict[str, Any]] = []
    parts = await _parts(_client([_progress(100, 60, 80), *_ANSWER], sent), GUFO)
    assert sent[0]["return_progress"] is True
    assert parts[0] == PromptProgress(total=100, cached=60, processed=80)
    assert isinstance(parts[1], TextChunk) and isinstance(parts[-1], LlmTurn)


async def test_a_pinned_engine_is_not_asked() -> None:
    sent: list[dict[str, Any]] = []
    await _parts(_client(_ANSWER, sent), "gpt-oss-120b")
    assert "return_progress" not in sent[0]


@pytest.mark.parametrize(
    "reading",
    [
        _progress(0, 0, 0),
        _progress(100, 60, 40),
        _progress(100, 0, 101),
        _progress("100", 0, 1),
        _progress(True, 0, 0),
        _progress(10**400, 0, 10**399),
        _progress(2**31, 0, 1),
        {"prompt_progress": None, "choices": []},
    ],
)
async def test_a_malformed_reading_is_dropped_not_fatal(reading: dict[str, Any]) -> None:
    parts = await _parts(_client([reading, *_ANSWER], []), GUFO)
    assert not any(isinstance(p, PromptProgress) for p in parts)
    assert isinstance(parts[-1], LlmTurn)


def test_a_relayed_client_cannot_ask_for_progress() -> None:
    payload = {"model": GUFO, "return_progress": True, "messages": []}
    openai_slot_fit.strip_client_overrides(payload)
    assert "return_progress" not in payload


class _Clock:
    def __init__(self) -> None:
        self.at = 100.0

    def __call__(self) -> float:
        return self.at


async def test_the_bar_measures_the_fresh_tokens_and_skips_a_short_wait() -> None:
    clock = _Clock()
    seen: list[tuple[float, float | None]] = []
    counts: list[Any] = []

    async def publish(fraction: float, rate: float | None = None, prompt: Any = None) -> None:
        seen.append((fraction, rate))
        counts.append(prompt)

    watch = prefill.StreamedPrefill(publish, clock)
    for at, processed in ((100.5, 181_000), (102.0, 184_000), (102.2, 184_500), (104.0, 192_000)):
        clock.at = at
        watch.observe(PromptProgress(total=192_000, cached=180_000, processed=processed))
        await asyncio.sleep(0)
    # Nothing in the first second, nothing closer than half a second to the last, and the
    # 180k already in the cache never counted as work.
    assert [round(f, 3) for f, _ in seen] == [0.333, 1.0]
    assert seen[-1][1] == pytest.approx(12_000 / 4.0)
    assert counts[0] == box_events.PromptTokens(total=192_000, cached=180_000, read=184_000)


async def test_a_full_cache_hit_publishes_nothing() -> None:
    clock = _Clock()

    async def publish(fraction: float, rate: float | None = None, prompt: Any = None) -> None:
        raise AssertionError("no wait to show")

    watch = prefill.StreamedPrefill(publish, clock)
    clock.at += 5
    watch.observe(PromptProgress(total=10, cached=10, processed=10))
    await asyncio.sleep(0)


async def test_a_failed_publish_does_not_fail_the_call() -> None:
    clock = _Clock()

    async def publish(fraction: float, rate: float | None = None, prompt: Any = None) -> None:
        raise RuntimeError("database away")

    watch = prefill.StreamedPrefill(publish, clock)
    clock.at += 5
    watch.observe(PromptProgress(total=10, cached=0, processed=5))
    await asyncio.sleep(0)
    await watch.stop()


async def test_a_hung_database_costs_the_line_not_the_first_word() -> None:
    clock = _Clock()
    begun: list[float] = []

    async def publish(fraction: float, rate: float | None = None, prompt: Any = None) -> None:
        begun.append(fraction)
        await asyncio.Event().wait()

    watch = prefill.StreamedPrefill(publish, clock)
    async with asyncio.timeout(1):
        for processed in range(1, 9):
            clock.at += 5
            watch.observe(PromptProgress(total=10, cached=0, processed=processed))
            await asyncio.sleep(0)
        await watch.stop()
    # One write in flight at a time, and none left to reopen the row once it is settled.
    assert begun == [0.1]


async def test_a_cancel_that_lands_while_a_write_unwinds_still_cancels() -> None:
    clock = _Clock()
    unwinding = asyncio.Event()
    release = asyncio.Event()

    async def publish(fraction: float, rate: float | None = None, prompt: Any = None) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            unwinding.set()
            await release.wait()

    watch = prefill.StreamedPrefill(publish, clock)
    clock.at += 5
    watch.observe(PromptProgress(total=10, cached=0, processed=5))
    await asyncio.sleep(0)
    stopping = asyncio.create_task(watch.stop())
    await unwinding.wait()
    stopping.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopping
    release.set()


class _Engine:
    """Reads one progress frame, then answers when told to."""

    def __init__(self, answer: asyncio.Event) -> None:
        self.answer = answer

    async def converse_stream(self, **kw: Any) -> AsyncIterator[Any]:
        yield PromptProgress(total=100, cached=0, processed=50)
        await self.answer.wait()
        yield TextChunk(text="hi")


def _stream(engine: _Engine) -> AsyncIterator[Any]:
    async def slots(served: str) -> list[dict[str, object]]:
        return []

    router = LlmRouter(
        {"local": cast(LlmClient, engine)}, {"agent.turn": ("local", GUFO)}, slots_probe=slots
    )
    return router.converse_stream(
        "agent.turn", system="s", messages=[UserMessage(text="q")], max_tokens=16
    )


async def test_a_hung_settle_does_not_hold_the_first_word(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through the real span: its settling write hangs, and the answer comes out regardless."""
    opened, hung, answer = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def write(sql: str, params: dict[str, Any]) -> None:
        if sql == box_events._SETTLE:
            await hung.wait()
        opened.set()

    monkeypatch.setattr(box_events, "_write", write)
    monkeypatch.setattr(prefill.StreamedPrefill, "_AFTER_S", 0.0)
    parts = _stream(_Engine(answer))
    first = asyncio.ensure_future(anext(parts))
    await asyncio.wait_for(opened.wait(), 1)
    answer.set()
    try:
        assert await asyncio.wait_for(first, 1) == TextChunk(text="hi")
    finally:
        hung.set()
        await parts.aclose()  # type: ignore[attr-defined]


@pytest.mark.parametrize("ending", ["answered", "cancelled"])
async def test_a_write_in_flight_is_dropped_before_the_row_settles(
    monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    """A late write would reopen the row for a wait that is over, however the wait ended."""
    events: list[str] = []
    writing, answer = asyncio.Event(), asyncio.Event()

    async def write(sql: str, params: dict[str, Any]) -> None:
        if sql == box_events._PROGRESS:
            writing.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0)  # a rollback takes a round trip too
                events.append("dropped")
        elif sql == box_events._SETTLE:
            events.append("settled")

    monkeypatch.setattr(box_events, "_write", write)
    monkeypatch.setattr(prefill.StreamedPrefill, "_AFTER_S", 0.0)
    parts = _stream(_Engine(answer))
    first = asyncio.ensure_future(anext(parts))
    await asyncio.wait_for(writing.wait(), 1)
    if ending == "answered":
        answer.set()
        assert await asyncio.wait_for(first, 1) == TextChunk(text="hi")
        await parts.aclose()  # type: ignore[attr-defined]
    else:
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
    assert events == ["dropped", "settled"]


async def test_the_router_narrates_progress_and_hands_none_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    published: list[float] = []
    sizes: list[tuple[int, int]] = []
    probed: list[str] = []

    @asynccontextmanager
    async def lazy_span(
        kind: str, subject: str, *, detail: str | None = None, ref: str = ""
    ) -> AsyncIterator[Any]:
        async def publish(fraction: float, rate: float | None = None, prompt: Any = None) -> None:
            published.append(fraction)

        async def finish() -> None:
            published.append(-1.0)

        yield publish, finish

    async def slots(served: str) -> list[dict[str, object]]:
        probed.append(served)
        return []

    monkeypatch.setattr(box_events, "lazy_span", lazy_span)
    monkeypatch.setattr(prefill, "_FIRST_DELAY_S", 0.0)
    monkeypatch.setattr(prefill.StreamedPrefill, "_AFTER_S", 0.0)
    monkeypatch.setattr(
        model_calls.Call,
        "prompt_seen",
        lambda self, *, input_tokens, cached_tokens: sizes.append((input_tokens, cached_tokens)),
    )
    adapter = _client([_progress(100, 60, 80), *_ANSWER], [])

    class _Reading:
        async def converse_stream(self, **kw: Any) -> AsyncIterator[Any]:
            async for part in adapter.converse_stream(**kw):
                yield part
                await asyncio.sleep(0)  # the engine reads on; the row is written meanwhile

    client = _Reading()
    router = LlmRouter(
        {"local": cast(LlmClient, client)}, {"agent.turn": ("local", GUFO)}, slots_probe=slots
    )
    parts = [
        p
        async for p in router.converse_stream(
            "agent.turn", system="s", messages=[UserMessage(text="q")], max_tokens=16
        )
    ]
    assert not any(isinstance(p, PromptProgress) for p in parts)
    # Published while reading, settled at the first word, and never read off another's slot.
    assert published[:2] == [0.5, -1.0]
    assert sizes == [(100, 60)]
    assert probed == []
