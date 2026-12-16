"""A provider's whole-answer body, served the way the adapters now ask for every answer: as a
stream. Every model call goes over SSE (`jbrain.llm.live`), so a test that scripts a finished
chat-completions or Messages body still writes it whole and gets it back as the events a
real server would send for it."""

from __future__ import annotations

import json
from typing import Any

import httpx


def whole_answer(body: Any, status: int = 200) -> httpx.Response:
    """`body` as SSE, in its own provider's dialect; anything neither dialect reads is sent
    as one raw event, so a malformed body still reaches the adapter malformed."""
    if isinstance(body, dict) and isinstance(body.get("choices"), list) and body["choices"]:
        events = _openai(body)
    elif isinstance(body, dict) and isinstance(body.get("content"), list):
        events = _anthropic(body)
    else:
        events = [body]
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(status, text=text, headers={"content-type": "text/event-stream"})


def _openai(body: dict[str, Any]) -> list[dict[str, Any]]:
    choice = body["choices"][0]
    message = choice.get("message") or {}
    delta: dict[str, Any] = {
        k: message[k] for k in ("content", "reasoning_content") if message.get(k) is not None
    }
    calls = message.get("tool_calls") or ()
    if calls:
        delta["tool_calls"] = [{**c, "index": i} for i, c in enumerate(calls)]
    events: list[dict[str, Any]] = [
        {"choices": [{"delta": delta, "finish_reason": choice.get("finish_reason", "stop")}]}
    ]
    tail = {k: body[k] for k in ("usage", "timings") if k in body}
    if tail:
        events.append({"choices": [], **tail})
    return events


def _anthropic(body: dict[str, Any]) -> list[dict[str, Any]]:
    usage = body.get("usage") or {}
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {"usage": {"input_tokens": usage.get("input_tokens", 0)}},
        }
    ]
    for i, block in enumerate(body["content"]):
        if block.get("type") == "text":
            events.append(
                {"type": "content_block_start", "index": i, "content_block": {"type": "text"}}
            )
            events.append(
                {
                    "type": "content_block_delta",
                    "index": i,
                    "delta": {"type": "text_delta", "text": block.get("text", "")},
                }
            )
        elif block.get("type") == "tool_use":
            events.append(
                {
                    "type": "content_block_start",
                    "index": i,
                    "content_block": {
                        "type": "tool_use",
                        "id": block.get("id", ""),
                        "name": block.get("name", ""),
                    },
                }
            )
            args = block.get("input")
            if args:
                events.append(
                    {
                        "type": "content_block_delta",
                        "index": i,
                        "delta": {"type": "input_json_delta", "partial_json": json.dumps(args)},
                    }
                )
    events.append(
        {
            "type": "message_delta",
            "delta": {"stop_reason": body.get("stop_reason") or "end_turn"},
            "usage": {"output_tokens": usage.get("output_tokens", 0)},
        }
    )
    return events
