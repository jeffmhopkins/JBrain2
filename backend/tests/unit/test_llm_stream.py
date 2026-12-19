"""Token streaming (converse_stream): SSE wire parsing per provider via
MockTransport byte streams, the fake's scripted chunks, router usage recording,
retry-before-first-byte, and the mid-stream hard-fail (no replay)."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest

from jbrain.llm import (
    AnthropicClient,
    FakeLlmClient,
    LlmRouter,
    LlmTool,
    LlmTurn,
    LlmUsage,
    OpenAiCompatClient,
    ReasoningChunk,
    TextChunk,
    ToolCall,
    ToolCallChunk,
    UserMessage,
    live,
)
from jbrain.llm.errors import LlmStreamInterruptedError, LlmStreamTruncatedError
from jbrain.llm.retry import BASE_DELAY_SECONDS
from jbrain.llm.types import LlmResult, StreamPart

TOOL = LlmTool(name="search", description="find", input_schema={"type": "object"})


def sse(*events: str) -> bytes:
    """Join raw SSE event blocks into a single response body."""
    return ("\n\n".join(events) + "\n\n").encode()


def stream_transport(body: bytes, seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    return httpx.MockTransport(handle)


async def collect(client: object, **kw: object) -> list[StreamPart]:
    return [part async for part in client.converse_stream(**kw)]  # type: ignore[attr-defined]


# --- Anthropic ---------------------------------------------------------------

ANTHROPIC_TOOL_STREAM = sse(
    'data: {"type":"message_start","message":{"usage":{"input_tokens":12,"output_tokens":1}}}',
    'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}',
    'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"let me "}}',
    'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"check"}}',
    'data: {"type":"content_block_stop","index":0}',
    'data: {"type":"content_block_start","index":1,"content_block":'
    '{"type":"tool_use","id":"tu_1","name":"search","input":{}}}',
    'data: {"type":"content_block_delta","index":1,"delta":'
    '{"type":"input_json_delta","partial_json":"{\\"q\\":"}}',
    'data: {"type":"content_block_delta","index":1,"delta":'
    '{"type":"input_json_delta","partial_json":" \\"x\\"}"}}',
    'data: {"type":"content_block_stop","index":1}',
    'data: {"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":7}}',
    'data: {"type":"message_stop"}',
)


async def test_anthropic_stream_text_chunks_then_assembled_tool_turn() -> None:
    seen: list[httpx.Request] = []
    client = AnthropicClient("k", transport=stream_transport(ANTHROPIC_TOOL_STREAM, seen))
    parts = await collect(
        client, model="m", system="s", messages=[UserMessage(text="hi")], tools=[TOOL]
    )

    # The request asked to stream and carried the tool.
    import json

    body = json.loads(seen[0].content)
    assert body["stream"] is True
    assert body["tools"][0]["name"] == "search"

    chunks = [p for p in parts if isinstance(p, TextChunk)]
    assert [c.text for c in chunks] == ["let me ", "check"]
    # The arguments stream as they are written, named and indexed, before the parsed call.
    assert [p for p in parts if isinstance(p, ToolCallChunk)] == [
        ToolCallChunk(index=1, name="search", text='{"q":'),
        ToolCallChunk(index=1, name="search", text=' "x"}'),
    ]

    *_, final = parts
    assert isinstance(final, LlmTurn)
    assert final.text == "let me check"
    assert final.stop_reason == "tool_use"
    assert final.tool_calls == (ToolCall(id="tu_1", name="search", arguments={"q": "x"}),)
    assert (final.usage.input_tokens, final.usage.output_tokens) == (12, 7)


async def test_anthropic_stream_plain_text_end_turn() -> None:
    body = sse(
        'data: {"type":"message_start","message":{"usage":{"input_tokens":3,"output_tokens":0}}}',
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}',
        'data: {"type":"content_block_delta","index":0,"delta":'
        '{"type":"text_delta","text":"done"}}',
        'data: {"type":"content_block_stop","index":0}',
        'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
        '"usage":{"output_tokens":1}}',
        'data: {"type":"message_stop"}',
    )
    client = AnthropicClient("k", transport=stream_transport(body))
    parts = await collect(client, model="m", system="s", messages=[UserMessage(text="hi")])
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["done"]
    final = parts[-1]
    assert isinstance(final, LlmTurn)
    assert final.text == "done" and final.stop_reason == "end_turn" and not final.tool_calls


# --- OpenAI-compatible -------------------------------------------------------

OPENAI_TOOL_STREAM = sse(
    'data: {"choices":[{"delta":{"role":"assistant","content":"let me "},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{"content":"check"},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function",'
    '"function":{"name":"search","arguments":""}}]},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
    '"function":{"arguments":"{\\"q\\": "}}]},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
    '"function":{"arguments":"\\"x\\"}"}}]},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}',
    'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":7}}',
    "data: [DONE]",
)


async def test_openai_stream_text_chunks_then_assembled_tool_turn() -> None:
    seen: list[httpx.Request] = []
    client = OpenAiCompatClient(
        "https://api.x.ai/v1",
        "k",
        provider="xai",
        transport=stream_transport(OPENAI_TOOL_STREAM, seen),
    )
    parts = await collect(
        client, model="m", system="s", messages=[UserMessage(text="hi")], tools=[TOOL]
    )

    import json

    body = json.loads(seen[0].content)
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}

    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["let me ", "check"]
    # The empty opening fragment carries nothing to show; the two real ones stream.
    assert [p for p in parts if isinstance(p, ToolCallChunk)] == [
        ToolCallChunk(index=0, name="search", text='{"q": '),
        ToolCallChunk(index=0, name="search", text='"x"}'),
    ]
    final = parts[-1]
    assert isinstance(final, LlmTurn)
    assert final.text == "let me check"
    assert final.stop_reason == "tool_use"
    assert final.tool_calls == (ToolCall(id="call_1", name="search", arguments={"q": "x"}),)
    assert (final.usage.input_tokens, final.usage.output_tokens) == (12, 7)


async def test_openai_stream_plain_text_handles_missing_usage_chunk() -> None:
    # A local server may omit the trailing usage chunk entirely; usage stays zero.
    body = sse(
        'data: {"choices":[{"delta":{"content":"hi there"},"finish_reason":null}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
        "data: [DONE]",
    )
    client = OpenAiCompatClient(
        "http://localhost:11434/v1", "", provider="local", transport=stream_transport(body)
    )
    parts = await collect(client, model="m", system="s", messages=[UserMessage(text="hi")])
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["hi there"]
    final = parts[-1]
    assert isinstance(final, LlmTurn)
    assert final.text == "hi there" and final.stop_reason == "end_turn"
    assert (final.usage.input_tokens, final.usage.output_tokens) == (0, 0)


# A local gpt-oss/GLM stream interleaves harmony reasoning on `reasoning_content`
# before the answer arrives on `content`.
OPENAI_REASONING_STREAM = sse(
    'data: {"choices":[{"delta":{"reasoning_content":"let me "},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{"reasoning_content":"think"},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{"content":"the answer"},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
    "data: [DONE]",
)


async def test_openai_stream_surfaces_reasoning_then_text() -> None:
    client = OpenAiCompatClient(
        "http://localhost:11434/v1",
        "",
        provider="local",
        transport=stream_transport(OPENAI_REASONING_STREAM),
    )
    parts = await collect(client, model="m", system="s", messages=[UserMessage(text="hi")])

    # Reasoning slices arrive as their own chunks, ahead of the answer text.
    assert [p.text for p in parts if isinstance(p, ReasoningChunk)] == ["let me ", "think"]
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["the answer"]
    final = parts[-1]
    assert isinstance(final, LlmTurn)
    # The final turn carries the answer and the joined reasoning trace.
    assert final.text == "the answer"
    assert final.reasoning == "let me think"


# --- Retry / failure semantics ----------------------------------------------


class SleepRecorder:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


async def test_stream_retries_before_first_byte_then_succeeds() -> None:
    body = sse(
        'data: {"type":"message_start","message":{"usage":{"input_tokens":1,"output_tokens":0}}}',
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}',
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"ok"}}',
        'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
        '"usage":{"output_tokens":1}}',
    )
    calls = {"n": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "x"})
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    sleep = SleepRecorder()
    client = AnthropicClient("k", transport=httpx.MockTransport(handle), sleep=sleep)
    parts = await collect(client, model="m", system="s", messages=[UserMessage(text="hi")])
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["ok"]
    assert calls["n"] == 2
    assert sleep.delays == [BASE_DELAY_SECONDS]


class _RaisingStream(httpx.AsyncByteStream):
    """Yields some bytes then raises — a connection drop mid-stream."""

    def __init__(self, chunks: list[bytes], exc: Exception) -> None:
        self._chunks = chunks
        self._exc = exc

    async def __aiter__(self):  # type: ignore[override]
        for chunk in self._chunks:
            yield chunk
        raise self._exc

    async def aclose(self) -> None:
        pass


async def test_stream_failure_after_first_byte_does_not_replay() -> None:
    first = (
        b'data: {"type":"content_block_start","index":0,'
        b'"content_block":{"type":"text","text":""}}\n\n'
        b'data: {"type":"content_block_delta","index":0,'
        b'"delta":{"type":"text_delta","text":"partial"}}\n\n'
    )
    calls = {"n": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200,
            stream=_RaisingStream([first], httpx.ReadError("dropped")),
            headers={"content-type": "text/event-stream"},
        )

    sleep = SleepRecorder()
    client = AnthropicClient("k", transport=httpx.MockTransport(handle), sleep=sleep)
    seen: list[StreamPart] = []
    with pytest.raises(LlmStreamInterruptedError, match="stream interrupted"):
        async for part in client.converse_stream(
            model="m", system="s", messages=[UserMessage(text="hi")]
        ):
            seen.append(part)

    # The partial chunk reached the caller; the drop did not trigger a retry.
    assert [p.text for p in seen if isinstance(p, TextChunk)] == ["partial"]
    assert calls["n"] == 1
    assert sleep.delays == []


# --- Fake + router -----------------------------------------------------------


async def test_fake_streams_scripted_chunks_then_turn() -> None:
    turn = LlmTurn(text="hello world", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(2, 3))
    fake = FakeLlmClient(turns=[turn], stream_chunks=[["hello ", "world"]])
    parts = [
        p async for p in fake.converse_stream(model="m", system="s", messages=[UserMessage("u")])
    ]
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["hello ", "world"]
    assert parts[-1] is turn
    assert fake.stream_calls[0]["model"] == "m"


async def test_fake_default_chunks_to_whole_turn_text() -> None:
    turn = LlmTurn(text="answer", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(1, 1))
    fake = FakeLlmClient(turns=[turn])
    parts = [
        p async for p in fake.converse_stream(model="m", system="s", messages=[UserMessage("u")])
    ]
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["answer"]
    assert isinstance(parts[-1], LlmTurn)


async def test_router_converse_stream_records_usage_from_final_turn() -> None:
    records: list[tuple[str, int, int]] = []

    class Recorder:
        async def record(self, *, task: str, provider: str, model: str, usage: LlmUsage) -> None:
            records.append((task, usage.input_tokens, usage.output_tokens))

    turn = LlmTurn(text="hi", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(5, 9))
    fake = FakeLlmClient(turns=[turn], stream_chunks=[["h", "i"]])
    router = LlmRouter({"xai": fake}, {"agent.turn": ("xai", "grok-4.3")}, recorder=Recorder())

    parts = [
        p
        async for p in router.converse_stream("agent.turn", system="s", messages=[UserMessage("u")])
    ]
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["h", "i"]
    # Usage recorded exactly once, from the closing turn — chunks carry none.
    assert records == [("agent.turn", 5, 9)]
    assert fake.stream_calls[0]["model"] == "grok-4.3"


# --- Truncated streams -------------------------------------------------------
# The failure this guards against was invisible in production for two nights: llama.cpp
# cut the SSE body after the reasoning deltas and before the tool_calls/finish/usage
# chunks, and the adapter turned that into a well-formed, successful, empty `end_turn`.
# Nine of one agent's sixteen turns were recorded as "the model chose to say nothing"
# when it had in fact produced a tool call. The wire shapes below are the real ones —
# ~2.3KB of reasoning, then nothing.


TRUNCATED_AFTER_REASONING = sse(
    'data: {"choices":[{"delta":{"reasoning_content":"We need to "},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{"reasoning_content":"list files."},"finish_reason":null}]}',
)


async def test_openai_stream_truncated_before_finish_reason_raises() -> None:
    client = OpenAiCompatClient(
        "http://localhost:11434/v1",
        "",
        provider="local",
        transport=stream_transport(TRUNCATED_AFTER_REASONING),
    )
    parts: list[StreamPart] = []
    with pytest.raises(LlmStreamTruncatedError):
        async for part in client.converse_stream(
            model="m", system="s", messages=[UserMessage(text="hi")], tools=[TOOL]
        ):
            parts.append(part)
    # The reasoning that DID arrive still streamed — but no LlmTurn was ever yielded, so
    # no caller can mistake the fragment for a completed turn. This is the whole point.
    assert [p.text for p in parts if isinstance(p, ReasoningChunk)] == [
        "We need to ",
        "list files.",
    ]
    assert not any(isinstance(p, LlmTurn) for p in parts)


async def test_openai_stream_truncated_mid_tool_call_raises() -> None:
    # The id/name delta arrived and the arguments never did — a half-built tool call is
    # exactly the fragment that must not be handed back as if it were complete.
    body = sse(
        'data: {"choices":[{"delta":{"reasoning_content":"listing"},"finish_reason":null}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1",'
        '"function":{"name":"search","arguments":""}}]},"finish_reason":null}]}',
    )
    client = OpenAiCompatClient(
        "http://localhost:11434/v1", "", provider="local", transport=stream_transport(body)
    )
    with pytest.raises(LlmStreamTruncatedError):
        async for _ in client.converse_stream(
            model="m", system="s", messages=[UserMessage(text="hi")], tools=[TOOL]
        ):
            pass


async def test_anthropic_stream_truncated_before_stop_reason_raises() -> None:
    # The SAME failure, on the route that had no guard. `stop` is initialized to
    # `"end_turn"` and was yielded unconditionally, so a body that ended at a clean event
    # boundary before `message_delta` handed back a well-formed turn carrying a fragment,
    # `stop_reason="end_turn"` and zero output tokens. Every caller reads that as "the
    # model chose to stop" — and for a note conversation that is `settled`, the one state
    # its whole-note sweep fires on (docs/plans/SETTLE_OWNERSHIP.md). A config toggle away
    # from live on a box that runs local-only today, which is not the same as safe.
    body = sse(
        'data: {"type":"message_start","message":{"usage":{"input_tokens":3,"output_tokens":0}}}',
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}',
        'data: {"type":"content_block_delta","index":0,"delta":'
        '{"type":"text_delta","text":"half a sen"}}',
    )
    client = AnthropicClient("k", transport=stream_transport(body))
    parts: list[StreamPart] = []
    with pytest.raises(LlmStreamTruncatedError):
        async for part in client.converse_stream(
            model="m", system="s", messages=[UserMessage(text="hi")]
        ):
            parts.append(part)
    # What arrived still streamed; what never arrived is not invented. No LlmTurn, so no
    # caller can mistake the fragment for a completed turn.
    assert [p.text for p in parts if isinstance(p, TextChunk)] == ["half a sen"]
    assert not any(isinstance(p, LlmTurn) for p in parts)


async def test_anthropic_stream_truncated_mid_tool_call_raises() -> None:
    # The block start arrived and the argument deltas did not — the same half-built call
    # the openai-compatible route already refuses.
    body = sse(
        'data: {"type":"message_start","message":{"usage":{"input_tokens":3,"output_tokens":0}}}',
        'data: {"type":"content_block_start","index":0,"content_block":'
        '{"type":"tool_use","id":"tu_1","name":"search"}}',
    )
    client = AnthropicClient("k", transport=stream_transport(body))
    with pytest.raises(LlmStreamTruncatedError):
        async for _ in client.converse_stream(
            model="m", system="s", messages=[UserMessage(text="hi")], tools=[TOOL]
        ):
            pass


async def test_openai_stream_without_done_sentinel_still_succeeds_when_finished() -> None:
    # `finish_reason` is the invariant, NOT `[DONE]`: a server that closes the body right
    # after the finish chunk has told us the turn is over, and must not be treated as cut.
    body = sse(
        'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":null}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
    )
    client = OpenAiCompatClient(
        "http://localhost:11434/v1", "", provider="local", transport=stream_transport(body)
    )
    parts = await collect(client, model="m", system="s", messages=[UserMessage(text="hi")])
    final = parts[-1]
    assert isinstance(final, LlmTurn)
    assert final.text == "hi" and final.stop_reason == "end_turn"


async def test_openai_stream_empty_body_raises_rather_than_yielding_an_empty_turn() -> None:
    # The degenerate case: nothing at all on the wire. Before the fix this yielded a
    # perfectly valid-looking empty turn.
    client = OpenAiCompatClient(
        "http://localhost:11434/v1", "", provider="local", transport=stream_transport(b"")
    )
    with pytest.raises(LlmStreamTruncatedError):
        async for _ in client.converse_stream(
            model="m", system="s", messages=[UserMessage(text="hi")]
        ):
            pass


class _TruncatingClient:
    """A client whose stream dies mid-turn but whose non-streaming call works — the exact
    live asymmetry this recovery exists for (measured on the box: streaming ~44%,
    non-streaming 12/12 on the same model, tools and prompt)."""

    def __init__(self, turn: LlmTurn, *, stream_text: str = "") -> None:
        self._turn = turn
        self._stream_text = stream_text
        self.converse_calls = 0

    async def converse_stream(self, **_kw: object):
        yield ReasoningChunk(text="We need to list files.")
        if self._stream_text:
            yield TextChunk(text=self._stream_text)
        raise LlmStreamTruncatedError("local stream ended without a finish_reason")

    async def converse(self, **_kw: object) -> LlmTurn:
        self.converse_calls += 1
        return self._turn

    async def complete(self, **_kw: object) -> LlmResult:
        # Unused here — present so this satisfies the LlmClient protocol the router types
        # its `clients` mapping as. The recovery under test is a converse-path one.
        raise AssertionError("the truncation recovery never falls back to complete()")


async def test_router_recovers_a_truncated_stream_non_streaming() -> None:
    recovered = LlmTurn(
        text="",
        tool_calls=(ToolCall(id="c1", name="search", arguments={"q": "x"}),),
        stop_reason="tool_use",
        usage=LlmUsage(4204, 27),
        reasoning="We need to list files.",
    )
    client = _TruncatingClient(recovered)
    router = LlmRouter({"xai": client}, {"agent.turn": ("xai", "grok-4.3")})

    parts = [
        p
        async for p in router.converse_stream("agent.turn", system="s", messages=[UserMessage("u")])
    ]

    assert client.converse_calls == 1  # retried exactly once, not a loop
    final = parts[-1]
    assert isinstance(final, LlmTurn)
    # The consumer gets the tool call that was dropped on the wire — the whole point.
    assert [c.name for c in final.tool_calls] == ["search"]
    assert final.stop_reason == "tool_use"
    assert final.usage.output_tokens == 27


async def test_router_does_not_retry_once_answer_text_has_streamed() -> None:
    # A retry after visible text would replay it to the reader. Fail loudly instead.
    client = _TruncatingClient(
        LlmTurn(text="whole answer", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(1, 1)),
        stream_text="partial ans",
    )
    router = LlmRouter({"xai": client}, {"agent.turn": ("xai", "grok-4.3")})

    with pytest.raises(LlmStreamTruncatedError):
        async for _ in router.converse_stream(
            "agent.turn", system="s", messages=[UserMessage("u")]
        ):
            pass
    assert client.converse_calls == 0


async def test_router_records_usage_from_a_recovered_turn() -> None:
    # A recovered round must still bill: otherwise the truncation quietly under-reports
    # cost, which is how the zero-token runs looked plausible in the first place.
    records: list[tuple[str, int, int]] = []

    class Recorder:
        async def record(self, *, task: str, provider: str, model: str, usage: LlmUsage) -> None:
            records.append((task, usage.input_tokens, usage.output_tokens))

    client = _TruncatingClient(
        LlmTurn(text="done", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(11, 22))
    )
    router = LlmRouter({"xai": client}, {"agent.turn": ("xai", "grok-4.3")}, recorder=Recorder())
    async for _ in router.converse_stream("agent.turn", system="s", messages=[UserMessage("u")]):
        pass

    assert records == [("agent.turn", 11, 22)]


async def test_a_recovered_turn_does_not_replay_reasoning_already_streamed() -> None:
    # The truncated attempt emitted its reasoning prefix before dying. Replaying the full
    # reasoning would show the reader — and the stored transcript — the same thinking twice.
    recovered = LlmTurn(
        text="",
        tool_calls=(ToolCall(id="c1", name="search", arguments={}),),
        stop_reason="tool_use",
        usage=LlmUsage(10, 5),
        reasoning="We need to list files.",  # the stream already sent this exact prefix
    )
    client = _TruncatingClient(recovered)
    router = LlmRouter({"xai": client}, {"agent.turn": ("xai", "grok-4.3")})

    parts = [
        p
        async for p in router.converse_stream("agent.turn", system="s", messages=[UserMessage("u")])
    ]
    reasoning = "".join(p.text for p in parts if isinstance(p, ReasoningChunk))
    assert reasoning == "We need to list files."  # once, not twice


# --- every call streams: `complete` and `converse` ride the same SSE path --------------------

_ANSWER = sse(
    'data: {"choices":[{"delta":{"reasoning_content":"think "}}]}',
    'data: {"choices":[{"delta":{"content":"{\\"a\\": 1}"},"finish_reason":"stop"}]}',
    'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":4},'
    '"timings":{"prompt_ms":30.0,"predicted_ms":70.0}}',
)


async def _heard_by(call: object) -> tuple[object, list[StreamPart]]:
    heard: list[StreamPart] = []

    async def sink(part: StreamPart) -> None:
        heard.append(part)

    with live.listening(sink):
        result = await call  # type: ignore[misc]
    return result, heard


async def test_complete_streams_and_hands_its_parts_to_the_narrator() -> None:
    seen: list[httpx.Request] = []
    client = OpenAiCompatClient(
        "http://gw/v1", "", provider="local", transport=stream_transport(_ANSWER, seen)
    )
    result, heard = await _heard_by(
        client.complete(model="m", system="s", user_text="u", json_schema={"type": "object"})
    )
    assert isinstance(result, LlmResult)
    assert (result.text, result.parsed, result.reasoning) == ('{"a": 1}', {"a": 1}, "think ")
    assert (result.usage.input_tokens, result.usage.decode_ms) == (9, 70.0)
    assert [type(p) for p in heard] == [ReasoningChunk, TextChunk]
    (request,) = seen
    body = json.loads(request.content)
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert body["response_format"]["type"] == "json_schema"


async def test_converse_streams_and_hands_its_parts_to_the_narrator() -> None:
    seen: list[httpx.Request] = []
    client = OpenAiCompatClient(
        "http://gw/v1", "", provider="local", transport=stream_transport(_ANSWER, seen)
    )
    turn, heard = await _heard_by(
        client.converse(model="m", system="s", messages=[UserMessage(text="u")])
    )
    assert isinstance(turn, LlmTurn) and turn.text == '{"a": 1}'
    assert len(heard) == 2
    assert json.loads(seen[0].content)["stream"] is True


async def test_a_cut_whole_answer_is_asked_again_streamed_then_raised() -> None:
    """There is no unstreamed path to fall back on (owner, 2026-12-16): a stream cut short is
    asked again over the same stream, and the third cut is the caller's to handle."""
    cut = sse('data: {"choices":[{"delta":{"content":"par"}}]}')
    seen: list[httpx.Request] = []
    client = OpenAiCompatClient(
        "http://gw/v1", "", provider="local", transport=stream_transport(cut, seen)
    )
    with pytest.raises(LlmStreamTruncatedError):
        await client.complete(model="m", system="s", user_text="u")
    assert len(seen) == 3
    assert all(json.loads(r.content)["stream"] is True for r in seen)


async def test_a_cut_whole_answer_recovers_on_the_second_ask() -> None:
    bodies = [sse('data: {"choices":[{"delta":{"content":"par"}}]}'), _ANSWER]

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=bodies.pop(0), headers={"content-type": "text/event-stream"}
        )

    client = OpenAiCompatClient(
        "http://gw/v1", "", provider="local", transport=httpx.MockTransport(handle)
    )
    turn = await client.converse(model="m", system="s", messages=[UserMessage(text="u")])
    assert turn.text == '{"a": 1}' and not bodies


async def test_anthropic_complete_streams_too() -> None:
    body = sse(
        'data: {"type":"message_start","message":{"usage":{"input_tokens":5}}}',
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"text"}}',
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"hi"}}',
        'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
        '"usage":{"output_tokens":1}}',
    )
    seen: list[httpx.Request] = []
    client = AnthropicClient("k", transport=stream_transport(body, seen))
    result, heard = await _heard_by(client.complete(model="m", system="s", user_text="u"))
    assert isinstance(result, LlmResult) and result.text == "hi"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (5, 1)
    assert heard == [TextChunk(text="hi")]
    assert json.loads(seen[0].content)["stream"] is True


async def test_a_dropped_whole_answer_is_asked_again() -> None:
    """A connection lost after the server accepted the request is the stream's own error, and
    a whole-answer call, which showed nobody anything, asks again rather than failing."""
    asks = {"n": 0}

    class _Drops(httpx.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[override]
            yield b'data: {"choices":[{"delta":{"content":"par"}}]}\n\n'
            raise httpx.ReadError("gone")

    def handle(_request: httpx.Request) -> httpx.Response:
        asks["n"] += 1
        if asks["n"] == 1:
            return httpx.Response(200, stream=_Drops())
        return httpx.Response(200, content=_ANSWER, headers={"content-type": "text/event-stream"})

    client = OpenAiCompatClient(
        "http://gw/v1", "", provider="local", transport=httpx.MockTransport(handle)
    )
    turn = await client.converse(model="m", system="s", messages=[UserMessage(text="u")])
    assert turn.text == '{"a": 1}' and asks["n"] == 2


# --- the loop watch, on every call -------------------------------------------

_LOOP = "Let me move caption 2 top-right. Wait, the star is there. "


def _openai_loop() -> bytes:
    delta = json.dumps({"choices": [{"delta": {"content": _LOOP}, "finish_reason": None}]})
    return sse(*[f"data: {delta}"] * 400, 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}')


def _anthropic_loop() -> bytes:
    delta = json.dumps(
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": _LOOP},
        }
    )
    return sse(
        'data: {"type":"message_start","message":{"usage":{"input_tokens":12}}}',
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"text"}}',
        *[f"data: {delta}"] * 400,
        'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{}}',
        'data: {"type":"message_stop"}',
    )


def _loop_clients() -> list[OpenAiCompatClient | AnthropicClient]:
    return [
        OpenAiCompatClient(
            "https://api.x.ai/v1", "k", provider="xai", transport=stream_transport(_openai_loop())
        ),
        AnthropicClient("k", transport=stream_transport(_anthropic_loop())),
    ]


async def test_a_whole_answer_call_caught_in_a_loop_is_stopped_on_both_adapters() -> None:
    """Owner, 2026-12-19: every call is watched, not only a streamed chat step. A whole-answer
    `converse` (RPG, music, one-shots) reads the same stream, so it is cut on a loop too."""
    for client in _loop_clients():
        turn = await client.converse(model="m", system="s" * 400, messages=[UserMessage("hi")])
        assert turn.stop_reason == "repetition", client.provider
        assert turn.text.startswith(_LOOP) and len(turn.text) < 200 * len(_LOOP)
        # No usage arrives on a dropped stream: ~4 characters a token, prompt included.
        assert turn.usage.input_tokens >= 100 and turn.usage.output_tokens > 1_000


async def test_a_streamed_call_caught_in_a_loop_ends_on_a_repetition_turn() -> None:
    for client in _loop_clients():
        parts = await collect(client, model="m", system="s", messages=[UserMessage("hi")])
        assert isinstance(parts[-1], LlmTurn) and parts[-1].stop_reason == "repetition"
        assert sum(isinstance(p, TextChunk) for p in parts) < 200


async def test_a_one_shot_caught_in_a_loop_is_stopped_too() -> None:
    for client in _loop_clients():
        result = await client.complete(model="m", system="s", user_text="hi")
        assert result.text.startswith(_LOOP) and len(result.text) < 200 * len(_LOOP)


async def test_a_loop_closes_the_request_before_its_turn_is_handed_over() -> None:
    from jbrain.llm import repetition

    closed: list[bool] = []

    async def looping() -> AsyncIterator[StreamPart]:
        try:
            while True:
                yield TextChunk(text=_LOOP)
        finally:
            closed.append(True)

    parts = repetition.watched(looping(), prompt_chars=0, provider="local", model="m")
    async for part in parts:
        if isinstance(part, LlmTurn):
            # A consumer that stops here, never pulling again, must not leave it generating.
            assert closed == [True] and part.stop_reason == "repetition"
            break
    else:
        raise AssertionError("no turn")
