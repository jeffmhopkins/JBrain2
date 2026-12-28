"""The router's role caps on a pooled model: each call is held to its role's cap, an output
past it is clamped, the owner's chat may fill its room, and no call carries a slot."""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest

from jbrain.llm import (
    FakeLlmClient,
    LlmRouter,
    LlmTurn,
    LlmUsage,
    ToolCall,
    local_catalog,
    prefill,
    repetition,
)
from jbrain.llm import engine as engines
from jbrain.llm.errors import LlmStreamTruncatedError
from jbrain.llm.router import context_window_for_spec
from jbrain.llm.slot_roles import KvPool, SlotCapError, SlotRole
from jbrain.llm.types import (
    LlmMessage,
    ReasoningChunk,
    StreamPart,
    ToolCallChunk,
    UserMessage,
)

FLASH = local_catalog.GUFO_FLASH_NEXT_ID
_POOL = local_catalog.pool_of(FLASH)
assert _POOL is not None
POOL: KvPool = _POOL
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


@pytest.fixture(autouse=True)
def _serve_flash_next() -> Iterator[None]:
    local_catalog.set_gufo_selection(FLASH)
    yield
    local_catalog.set_gufo_selection(None)


@pytest.fixture(autouse=True)
def _fresh_ratio(monkeypatch: pytest.MonkeyPatch) -> None:
    # The fakes report token counts unrelated to the characters sent; a ratio learned from
    # them in another test would move every estimate here.
    monkeypatch.setattr(prefill, "_ratio", {})


TASKS = {
    "agent.turn": ("local", FLASH),
    "vision.ocr": ("local", FLASH),
    "research.title": ("local", FLASH),
    "debug.whatever": ("local", FLASH),
    "wiki.rewrite": ("local", "test-model"),
    "fact.adjudicate": ("local", "gpt-oss-120b"),
}


def _fills_its_slot(sent: int, role: SlotRole = SlotRole.INTERACTIVE) -> bool:
    """Whether `sent` is the room the role's cap leaves past a tiny prompt: no ceiling below it."""
    return POOL.cap(role) - 2_000 < sent <= POOL.cap(role)


def _router(fake: Any, **kw: Any) -> LlmRouter:
    return LlmRouter({"local": fake}, TASKS, **kw)


async def test_a_prompt_over_its_slots_cap_is_refused_before_anything_is_sent() -> None:
    fake = FakeLlmClient()
    # ~162k tokens at the default 3.7 chars/token, against the ingest slot's 128k.
    with pytest.raises(SlotCapError) as caught:
        await _router(fake).complete("vision.ocr", system="x" * 600_000, user_text="u")
    assert fake.calls == []
    assert caught.value.role is SlotRole.INGEST and caught.value.cap == 131_072


async def test_output_overrunning_the_cap_is_clamped() -> None:
    fake = FakeLlmClient()
    chars = int(120_000 * 3.7)
    await _router(fake).complete("vision.ocr", system="x" * chars, user_text="", max_tokens=20_000)
    sent = fake.calls[0]["max_tokens"]
    assert 10_000 < sent < 20_000


async def test_images_count_against_the_cap() -> None:
    from jbrain.llm.types import LlmImage

    fake = FakeLlmClient()
    images = [LlmImage(media_type="image/png", data="x")] * 40  # 40 x 4096 > the 128k slot
    with pytest.raises(SlotCapError):
        await _router(fake).complete("vision.ocr", system="s", user_text="u", images=images)


class _TruncatingClient(FakeLlmClient):
    async def converse_stream(self, **kwargs: Any) -> AsyncIterator[StreamPart]:  # type: ignore[override]
        self.stream_calls.append(kwargs)
        raise LlmStreamTruncatedError("cut")
        yield  # pragma: no cover — makes this an async generator


async def test_a_truncated_stream_is_retried_unstreamed() -> None:
    fake = _TruncatingClient()
    parts = [
        p
        async for p in _router(fake).converse_stream(
            "agent.turn", system="s", messages=[UserMessage("hi")], slot_role=SlotRole.SCHEDULED
        )
    ]
    assert isinstance(parts[-1], LlmTurn)
    assert len(fake.stream_calls) == 1 and len(fake.converse_calls) == 1


class _StrictClient:
    """A client with no `id_slot` parameter at all: Gufo floats every session."""

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, **kwargs: Any) -> Any:
        assert "id_slot" not in kwargs
        self.calls += 1
        return await FakeLlmClient().complete(**kwargs)


async def test_no_call_carries_a_slot() -> None:
    strict = _StrictClient()
    router = _router(strict)
    await router.complete("vision.ocr", system="s", user_text="u")
    await router.complete("wiki.rewrite", system="s", user_text="u")
    await router.complete("fact.adjudicate", system="s", user_text="u")
    assert strict.calls == 3


async def test_the_window_of_a_pooled_model_is_its_slots_cap() -> None:
    async def stale_windows() -> dict[str, int]:
        return {FLASH: 524_288}  # an override saved before the pool existed

    router = _router(FakeLlmClient(), local_windows_loader=stale_windows)
    assert await router.context_window("vision.ocr") == 131_072
    assert await router.context_window("agent.turn") == 262_144
    assert await router.context_window("agent.turn", slot_role=SlotRole.SMALL) == 65_536
    assert context_window_for_spec(f"local:{FLASH}", engines.GUFO) == 262_144


async def test_only_long_text_prompts_calibrate_the_estimate() -> None:
    from jbrain.llm.types import LlmImage

    def turn(input_tokens: int) -> LlmTurn:
        return LlmTurn(
            text="ok", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(input_tokens, 1)
        )

    images = [UserMessage("u", images=[LlmImage("image/png", "x")])]
    text = [UserMessage("u" * 20_000)]
    # A short prompt is mostly template overhead; an image's tokens have no characters.
    fake = FakeLlmClient(turns=[turn(100), turn(5_000), turn(5_000)])
    router = _router(fake)
    await router.converse("vision.ocr", system="s", messages=text)
    await router.converse("vision.ocr", system="s", messages=images)
    assert FLASH not in prefill._ratio
    await router.converse("vision.ocr", system="s", messages=text)
    assert FLASH in prefill._ratio


async def test_complete_passes_videos_through_and_charges_them_against_the_cap() -> None:
    from jbrain.llm.types import LlmVideo

    fake = FakeLlmClient()
    clip = LlmVideo(media_type="video/x-matroska", data="x", seconds=60.0)
    await _router(fake).complete("debug.whatever", system="s", user_text="u", videos=[clip])
    assert fake.calls[0]["videos"] == [clip]
    # 60 s at 1 fps is up to 61 frames, 31 pairs x 4096 = 126,976 tokens: fits the workshop
    # slot's 128k (output clamped), but not the 64k small one a short title would have taken.
    with pytest.raises(SlotCapError) as caught:
        await _router(fake).complete("research.title", system="s", user_text="u", videos=[clip])
    assert caught.value.role is SlotRole.SMALL and caught.value.prompt_tokens > 120_000


async def test_a_call_without_video_keeps_the_old_client_call_shape() -> None:
    seen: list[dict[str, Any]] = []

    class _NoVideoKw(FakeLlmClient):
        async def complete(self, **kwargs: Any) -> Any:  # type: ignore[override]
            seen.append(kwargs)
            return await super().complete(**kwargs)

    await _router(_NoVideoKw()).complete("debug.whatever", system="s", user_text="u")
    assert "videos" not in seen[0]


async def test_a_video_call_does_not_calibrate_the_estimate() -> None:
    from jbrain.llm.types import LlmResult, LlmVideo

    class _BigUsage(FakeLlmClient):
        async def complete(self, **kwargs: Any) -> Any:  # type: ignore[override]
            await super().complete(**kwargs)
            return LlmResult(text="ok", parsed=None, usage=LlmUsage(60_000, 1))

    router = _router(_BigUsage())
    clip = LlmVideo(media_type="video/x-matroska", data="x", seconds=20.0)
    await router.complete("debug.whatever", system="s", user_text="u" * 20_000, videos=[clip])
    assert FLASH not in prefill._ratio


def _thinking_turn(*, in_flight: bool, chars: int = 600_000) -> list[LlmMessage]:
    """A tool loop whose one step thought `chars` of reasoning — by default ~162k tokens'
    worth, past the ingest slot's 128k cap only if that thinking is replayed, i.e. only when
    it sits in the turn in flight."""
    from jbrain.llm.types import AssistantMessage

    step = AssistantMessage(text="", reasoning="x" * chars, reasoning_model=FLASH)
    if in_flight:
        return [UserMessage("q"), step]
    return [step, UserMessage("q")]


async def test_a_turn_that_overflows_only_because_of_replay_runs_without_it() -> None:
    fake = FakeLlmClient()
    turn = await _router(fake).converse(
        "agent.turn", system="s", messages=_thinking_turn(in_flight=True), slot_role=SlotRole.INGEST
    )
    assert fake.converse_calls[0]["replay_reasoning"] is False
    assert turn.replayed_tokens == 0


async def test_the_stream_degrades_the_same_way() -> None:
    fake = FakeLlmClient()
    parts = [
        part
        async for part in _router(fake).converse_stream(
            "agent.turn",
            system="s",
            messages=_thinking_turn(in_flight=True),
            slot_role=SlotRole.INGEST,
        )
    ]
    assert fake.stream_calls[0]["replay_reasoning"] is False
    final = parts[-1]
    assert isinstance(final, LlmTurn) and final.model == FLASH and final.replayed_tokens == 0


async def test_replay_that_fits_is_sent_and_its_tokens_reported() -> None:
    fake = FakeLlmClient()
    turn = await _router(fake).converse(
        "agent.turn", system="s", messages=_thinking_turn(in_flight=True, chars=3_700)
    )
    assert fake.converse_calls[0]["replay_reasoning"] is True
    assert turn.model == FLASH and turn.replayed_tokens == 1_000  # 3,700 chars at 3.7/token


async def test_a_streamed_replay_stamps_its_closing_turn() -> None:
    fake = FakeLlmClient()
    parts = [
        part
        async for part in _router(fake).converse_stream(
            "agent.turn", system="s", messages=_thinking_turn(in_flight=True, chars=3_700)
        )
    ]
    assert fake.stream_calls[0]["replay_reasoning"] is True
    final = parts[-1]
    assert isinstance(final, LlmTurn) and final.replayed_tokens == 1_000


async def test_a_prompt_too_big_even_without_replay_is_still_refused() -> None:
    fake = FakeLlmClient()
    with pytest.raises(SlotCapError):
        await _router(fake).converse(
            "agent.turn",
            system="x" * 600_000,
            messages=_thinking_turn(in_flight=True, chars=10),
            slot_role=SlotRole.INGEST,
        )
    assert fake.converse_calls == []


async def test_reasoning_that_is_not_replayed_is_not_counted() -> None:
    fake = FakeLlmClient()
    turn = await _router(fake).converse(
        "agent.turn",
        system="s",
        messages=_thinking_turn(in_flight=False),
        slot_role=SlotRole.INGEST,
    )
    assert fake.converse_calls[0]["replay_reasoning"] is False
    assert turn.replayed_tokens == 0


async def test_a_chat_turn_that_fills_its_slot_runs_past_the_base_to_the_ceiling() -> None:
    fake = FakeLlmClient()
    await _router(fake).converse(
        "agent.turn", system="s", messages=[UserMessage("hi")], max_tokens=16_384, fill_slot=True
    )
    # To the slot's room, not a fixed ceiling: the loop watch and Stop end a runaway (2026-12-19).
    assert _fills_its_slot(fake.converse_calls[0]["max_tokens"])


async def test_a_slot_too_full_for_the_base_budget_clamps_as_before() -> None:
    chars = int(250_000 * 3.7)
    sent = []
    for fill in (False, True):
        fake = FakeLlmClient()
        await _router(fake).converse(
            "agent.turn",
            system="x" * chars,
            messages=[UserMessage("hi")],
            max_tokens=16_384,
            fill_slot=fill,
        )
        sent.append(fake.converse_calls[0]["max_tokens"])
    assert sent[0] == sent[1] < 16_384


async def test_only_the_owners_chat_fills_its_slot() -> None:
    fake = FakeLlmClient()
    async for _ in _router(fake).converse_stream(
        "agent.turn",
        system="s",
        messages=[UserMessage("hi")],
        max_tokens=16_384,
        fill_slot=True,
        slot_role=SlotRole.RESEARCH,
    ):
        pass
    assert fake.stream_calls[0]["max_tokens"] == 16_384


async def test_a_background_step_the_owner_watches_fills_its_slot_too() -> None:
    # A plan step runs in the scheduled slot; with the owner watching it gets the chat's room
    # (2026-12-17: the base cap cut one off inside a 16k-token tool call).
    fake = FakeLlmClient()
    async for _ in _router(fake).converse_stream(
        "agent.turn",
        system="s",
        messages=[UserMessage("hi")],
        max_tokens=16_384,
        fill_slot=True,
        owner_watching=True,
        slot_role=SlotRole.SCHEDULED,
    ):
        pass
    assert _fills_its_slot(fake.stream_calls[0]["max_tokens"], SlotRole.SCHEDULED)


async def test_a_route_without_a_pool_keeps_the_base_budget() -> None:
    fake = FakeLlmClient()
    router = _router(fake)
    for task in ("wiki.rewrite", "fact.adjudicate"):
        await router.converse(
            task, system="s", messages=[UserMessage("hi")], max_tokens=16_384, fill_slot=True
        )
    assert [c["max_tokens"] for c in fake.converse_calls] == [16_384, 16_384]


async def test_the_unstreamed_retry_of_a_cut_stream_keeps_the_base_budget() -> None:
    fake = _TruncatingClient()
    async for _ in _router(fake).converse_stream(
        "agent.turn", system="s", messages=[UserMessage("hi")], max_tokens=16_384, fill_slot=True
    ):
        pass
    assert fake.stream_calls[0]["max_tokens"] > 16_384
    assert fake.converse_calls[0]["max_tokens"] == 16_384


def _adapter_watched(parts: AsyncIterator[StreamPart]) -> AsyncIterator[StreamPart]:
    """A fake's stream behind the watch every real adapter puts on its one reader."""
    return repetition.watched(parts, prompt_chars=40, provider="local", model=FLASH)


class _LoopingClient(FakeLlmClient):
    """Thinks a little, then repeats one sentence until it is stopped."""

    def __init__(self) -> None:
        super().__init__()
        self.closed = False
        self.sent = 0

    def converse_stream(self, **kwargs: Any) -> AsyncIterator[StreamPart]:  # type: ignore[override]
        self.stream_calls.append(kwargs)
        return _adapter_watched(self._raw())

    async def _raw(self) -> AsyncIterator[StreamPart]:
        try:
            yield ReasoningChunk(text="Plan the four pages first. ")
            while self.sent < 100_000:
                self.sent += 1
                yield ReasoningChunk(text="Let me move caption 2 top-right. Wait, the star. ")
            yield LlmTurn("", (), "max_tokens", LlmUsage(10, 10))
        finally:
            self.closed = True


async def test_a_slot_filling_stream_caught_in_a_loop_is_stopped() -> None:
    fake = _LoopingClient()
    parts = [
        p
        async for p in _router(fake).converse_stream(
            "agent.turn",
            system="x" * 4_000,
            messages=[UserMessage("hi")],
            max_tokens=16_384,
            fill_slot=True,
        )
    ]
    final = parts[-1]
    assert isinstance(final, LlmTurn) and final.stop_reason == "repetition"
    assert final.reasoning.startswith("Plan the four pages first.")
    assert fake.closed and fake.sent < 500


async def test_a_stream_within_the_base_budget_is_watched_too() -> None:
    # Owner, 2026-12-19: every call is watched for a loop, not only one past the base budget.
    fake = _LoopingClient()
    parts = [
        p
        async for p in _router(fake).converse_stream(
            "agent.turn", system="s", messages=[UserMessage("hi")], max_tokens=16_384
        )
    ]
    assert isinstance(parts[-1], LlmTurn) and parts[-1].stop_reason == "repetition"
    assert fake.closed and fake.sent < 500


class _LoopingArgsClient(FakeLlmClient):
    """Opens a tool call, then writes the same markup into its arguments until stopped."""

    def __init__(self) -> None:
        super().__init__()
        self.closed = False
        self.sent = 0

    def converse_stream(self, **kwargs: Any) -> AsyncIterator[StreamPart]:  # type: ignore[override]
        self.stream_calls.append(kwargs)
        return _adapter_watched(self._raw())

    async def _raw(self) -> AsyncIterator[StreamPart]:
        try:
            yield ToolCallChunk(index=0, name="canvas", text='{"html": "')
            while self.sent < 100_000:
                self.sent += 1
                yield ToolCallChunk(index=0, name="canvas", text='<div class=\\"wave\\"></div>')
            yield LlmTurn("", (), "max_tokens", LlmUsage(10, 10))
        finally:
            self.closed = True


async def test_a_tool_argument_caught_in_a_loop_is_stopped() -> None:
    fake = _LoopingArgsClient()
    parts = [
        p
        async for p in _router(fake).converse_stream(
            "agent.turn",
            system="s",
            messages=[UserMessage("hi")],
            max_tokens=16_384,
            fill_slot=True,
        )
    ]
    final = parts[-1]
    assert isinstance(final, LlmTurn) and final.stop_reason == "repetition"
    # The partial call is never run, but the tokens it took are billed.
    assert final.tool_calls == () and final.usage.output_tokens > 1_000
    assert fake.closed and fake.sent < 500


async def test_tool_arguments_mark_writing_without_a_character_estimate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tool argument is writing like any other channel, but the row's count is the engine's
    (owner, 2026-12-28): the router never turns characters into tokens for it."""
    seen: list[str] = []

    class _Call:
        def first_token(self) -> None:
            seen.append("first")

        def wrote(self, text: str) -> None:
            seen.append(text)

        def progress(self, tokens: int) -> None:
            raise AssertionError(f"estimated {tokens} tokens from characters")

        def __getattr__(self, name: str) -> Any:
            return lambda *a, **k: None

    @contextlib.asynccontextmanager
    async def tracked(*_: Any) -> AsyncIterator[_Call]:
        yield _Call()

    monkeypatch.setattr(LlmRouter, "_tracked", staticmethod(tracked))
    call = ToolCall(id="c1", name="canvas", arguments={"html": "x" * 4_000})
    fake = FakeLlmClient(turns=[LlmTurn("", (call,), "tool_use", LlmUsage(10, 1_010))])
    async for _ in _router(fake).converse_stream(
        "agent.turn", system="s", messages=[UserMessage("hi")], max_tokens=16_384
    ):
        pass
    assert "first" in seen
    assert sum(len(t) for t in seen if t != "first") >= 4_000


async def test_a_templated_tool_argument_is_not_taken_for_a_loop() -> None:
    """Escaped JSON is one long line, so the near-loop check's skip of list items never
    applies; a tool argument gets the exact check only, and a real templated body runs."""
    body = "".join(
        f"- Task {i}: open. This task is not started yet. Nobody owns it right now.\n"
        for i in range(300)
    )
    args = json.dumps({"content": body})
    call = ToolCall(id="c1", name="note_write", arguments={"content": body})

    class _Templated(FakeLlmClient):
        def converse_stream(self, **kwargs: Any) -> AsyncIterator[StreamPart]:  # type: ignore[override]
            self.stream_calls.append(kwargs)
            return _adapter_watched(self._raw())

        async def _raw(self) -> AsyncIterator[StreamPart]:
            for at in range(0, len(args), 40):
                yield ToolCallChunk(index=0, name="note_write", text=args[at : at + 40])
            yield LlmTurn("", (call,), "tool_use", LlmUsage(10, 10))

    parts = [
        p
        async for p in _router(_Templated()).converse_stream(
            "agent.turn",
            system="s",
            messages=[UserMessage("hi")],
            max_tokens=16_384,
            fill_slot=True,
        )
    ]
    final = parts[-1]
    assert isinstance(final, LlmTurn) and final.stop_reason == "tool_use"
    assert final.tool_calls == (call,)


async def test_a_turn_cut_on_a_loop_does_not_calibrate_the_estimate() -> None:
    """Its usage is the adapter's guess; learning from it would feed the estimate back into
    itself (review of #2433)."""
    looped = LlmTurn(text="x", tool_calls=(), stop_reason="repetition", usage=LlmUsage(5_000, 9))
    router = _router(FakeLlmClient(turns=[looped]))
    await router.converse("vision.ocr", system="s", messages=[UserMessage("u" * 20_000)])
    assert FLASH not in prefill._ratio
    parts = [
        p
        async for p in _router(_LoopingClient()).converse_stream(
            "agent.turn", system="x" * 20_000, messages=[UserMessage("hi")]
        )
    ]
    assert isinstance(parts[-1], LlmTurn) and parts[-1].stop_reason == "repetition"
    assert FLASH not in prefill._ratio


async def test_a_one_shot_cut_on_a_loop_is_asked_again_then_refused() -> None:
    from jbrain.llm.errors import LlmBadResponseError
    from jbrain.llm.types import LlmResult

    class _Looping(FakeLlmClient):
        def __init__(self, loops: int) -> None:
            super().__init__()
            self.loops = loops
            self.asked: list[str] = []

        async def complete(self, **kwargs: Any) -> Any:  # type: ignore[override]
            self.asked.append(kwargs["user_text"])
            if len(self.asked) <= self.loops:
                return LlmResult("ok ok ok", None, LlmUsage(10, 10), stop_reason="repetition")
            return LlmResult("the page", None, LlmUsage(10, 10))

    once = _Looping(loops=1)
    result = await _router(once).complete("vision.ocr", system="s", user_text="read it")
    assert result.text == "the page"
    # No JSON was asked for, so the re-ask is the same question, not the JSON nudge.
    assert once.asked == ["read it", "read it"]
    with pytest.raises(LlmBadResponseError, match="looped again"):
        await _router(_Looping(loops=2)).complete("vision.ocr", system="s", user_text="read it")


# ---- jerv light's voice turn (WATCH_APP_PLAN.md W1) ------------------------------------------


async def test_the_voice_turn_runs_in_its_own_role_at_its_own_level() -> None:
    from jbrain.llm.router import VOICE_TURN_EFFORT, VOICE_TURN_TASK

    fake = FakeLlmClient()
    router = LlmRouter({"local": fake}, {**TASKS, VOICE_TURN_TASK: ("local", FLASH)})
    assert await router.context_window(VOICE_TURN_TASK) == POOL.cap(SlotRole.VOICE) == 32_768
    await router.converse(
        VOICE_TURN_TASK,
        system="s",
        messages=[UserMessage("what time does the hardware store close")],
        max_tokens=1_024,
        effort_override=VOICE_TURN_EFFORT,
        fill_slot=True,
    )
    sent = fake.converse_calls[0]
    # Not the chat's fill-the-slot budget: a spoken answer is short.
    assert sent["max_tokens"] == 1_024
    assert sent["reasoning_effort"] == "low"


async def test_on_a_model_with_no_role_pool_the_voice_turn_shares_jervs_window() -> None:
    """An off-catalog or unpooled model has no voice role to cap against: the turn runs on the
    model's own window, as jerv's does, rather than refusing."""
    from jbrain.llm.router import VOICE_TURN_TASK

    fake = FakeLlmClient()
    tasks = {"agent.turn": ("local", "off-catalog"), VOICE_TURN_TASK: ("local", "off-catalog")}
    router = LlmRouter({"local": fake}, tasks)
    window = await router.context_window("agent.turn")
    assert await router.context_window(VOICE_TURN_TASK, slot_role=SlotRole.VOICE) == window
    await router.converse(
        VOICE_TURN_TASK, system="s", messages=[UserMessage("hi")], slot_role=SlotRole.VOICE
    )
    assert len(fake.converse_calls) == 1


async def test_the_voice_turn_follows_agent_turn_until_it_has_a_pick_of_its_own() -> None:
    from jbrain.llm.router import TASK_DEFAULTS, VOICE_TURN_TASK

    assert TASK_DEFAULTS[VOICE_TURN_TASK] == TASK_DEFAULTS["agent.turn"]
    overrides: dict[str, dict[str, str]] = {"agent.turn": {"spec": f"local:{FLASH}"}}

    async def load() -> dict[str, dict[str, str]]:
        return overrides

    router = LlmRouter(
        {"local": FakeLlmClient()},
        {"agent.turn": ("local", "local"), VOICE_TURN_TASK: ("local", "local")},
        overrides_loader=load,
        local_enabled=True,
    )
    assert await router.effective_spec(VOICE_TURN_TASK) == ("local", FLASH)
    qwen4 = local_catalog.GUFO_QWEN4_ID
    overrides[VOICE_TURN_TASK] = {"spec": f"local:{qwen4}"}
    assert await router.effective_spec(VOICE_TURN_TASK) == ("local", qwen4)
