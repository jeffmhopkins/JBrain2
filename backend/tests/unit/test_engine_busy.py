"""A request the engine has no memory for (Gufo's in-stream `memory_pressure` frame).

A jerv turn died on 2026-12-23 when Gufo refused its next step for a full pool: the adapter read
the refusal as a cut stream, asked again four times inside 300ms, and failed the turn. These
pin what it does now: wait between asks, then leave the tools' pictures out, never the owner's.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from jbrain.llm import (
    AssistantMessage,
    LlmImage,
    ToolCall,
    ToolResult,
    ToolResultMessage,
    UserMessage,
    openai_compat,
)
from jbrain.llm.errors import LlmEngineBusyError, LlmStreamTruncatedError, busy_engine
from tests.unit.streamed import whole_answer

_PNG = LlmImage(media_type="image/png", data="aGk=")


def _busy(code: str = "memory_pressure") -> httpx.Response:
    frame = {"error": {"message": "no room", "type": "server_error", "code": code}}
    return httpx.Response(
        200,
        text=f"data: {json.dumps(frame)}\n\ndata: [DONE]\n\n",
        headers={"content-type": "text/event-stream"},
    )


def _ok() -> httpx.Response:
    return whole_answer(
        {
            "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
    )


def _client(
    busy_for: int, sent: list[dict[str, Any]], waits: list[float], code: str = "memory_pressure"
) -> openai_compat.OpenAiCompatClient:
    def handle(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return _busy(code) if len(sent) <= busy_for else _ok()

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    return openai_compat.OpenAiCompatClient(
        "http://local-llm:8080/v1",
        "",
        provider="local",
        transport=httpx.MockTransport(handle),
        sleep=sleep,
    )


def _with_tool_picture() -> list[Any]:
    return [
        UserMessage(text="draw it", images=(_PNG,)),
        AssistantMessage(text="", tool_calls=(ToolCall("c1", "canvas", {}),)),
        ToolResultMessage(results=(ToolResult("c1", "rendered", images=(_PNG,)),)),
    ]


def _pictures(body: dict[str, Any]) -> int:
    return sum(
        1
        for m in body["messages"]
        if isinstance(m.get("content"), list)
        for p in m["content"]
        if p.get("type") == "image_url"
    )


async def test_a_busy_engine_is_asked_again_after_a_wait() -> None:
    sent: list[dict[str, Any]] = []
    waits: list[float] = []
    turn = await _client(1, sent, waits).converse(
        model="m", system="s", messages=_with_tool_picture()
    )
    assert turn.text == "done"
    assert waits == [openai_compat._BUSY_WAITS[0]]
    assert len(sent) == 2 and _pictures(sent[1]) == 2


async def test_a_request_that_never_fits_goes_once_more_without_the_tools_pictures() -> None:
    sent: list[dict[str, Any]] = []
    waits: list[float] = []
    asks = len(openai_compat._BUSY_WAITS) + 1
    turn = await _client(asks, sent, waits).converse(
        model="m", system="s", messages=_with_tool_picture()
    )
    assert turn.text == "done"
    assert waits == list(openai_compat._BUSY_WAITS)
    last = sent[-1]
    # The owner's own picture stays; only the one the tool returned is left out, with a note.
    assert len(sent) == asks + 1 and _pictures(last) == 1
    assert {"role": "user", "content": openai_compat._PICTURES_LEFT_OUT} in last["messages"]


async def test_a_busy_engine_with_no_tool_pictures_to_leave_out_ends_the_call() -> None:
    sent: list[dict[str, Any]] = []
    waits: list[float] = []
    with pytest.raises(LlmEngineBusyError) as raised:
        await _client(99, sent, waits).converse(
            model="m", system="s", messages=[UserMessage(text="hi", images=(_PNG,))]
        )
    assert raised.value.code == "memory_pressure"
    assert len(sent) == len(openai_compat._BUSY_WAITS) + 1


async def test_pictures_left_out_and_still_no_room_ends_the_call() -> None:
    sent: list[dict[str, Any]] = []
    with pytest.raises(LlmEngineBusyError):
        await _client(99, sent, []).converse(model="m", system="s", messages=_with_tool_picture())
    assert len(sent) == len(openai_compat._BUSY_WAITS) + 2


async def test_any_other_error_frame_keeps_the_cut_stream_handling() -> None:
    sent: list[dict[str, Any]] = []
    waits: list[float] = []
    with pytest.raises(LlmStreamTruncatedError):
        await _client(99, sent, waits, code="deadline_exceeded").converse(
            model="m", system="s", messages=[UserMessage(text="hi")]
        )
    assert waits == []


async def test_a_refusal_after_the_model_began_reads_as_a_cut_stream() -> None:
    # The router re-asks a cut stream whole when no answer text has shown, which a busy error
    # would skip; after the first token the adapter may not re-ask it itself.
    def handle(req: httpx.Request) -> httpx.Response:
        frames = [
            {"choices": [{"delta": {"reasoning_content": "thinking"}}]},
            {"error": {"message": "no room", "type": "server_error", "code": "memory_pressure"}},
        ]
        body = "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    client = openai_compat.OpenAiCompatClient(
        "http://local-llm:8080/v1", "", provider="local", transport=httpx.MockTransport(handle)
    )
    with pytest.raises(LlmStreamTruncatedError):
        async for _ in client.converse_stream(model="m", system="s", messages=[UserMessage("hi")]):
            pass


def test_a_busy_engine_is_told_apart_however_it_was_raised() -> None:
    busy = LlmEngineBusyError("local", "memory_pressure")
    try:
        raise LlmStreamTruncatedError("local stream refused partway") from busy
    except LlmStreamTruncatedError as cut:
        assert busy_engine(cut)
    assert busy_engine(busy)
    assert not busy_engine(LlmStreamTruncatedError("cut"))
