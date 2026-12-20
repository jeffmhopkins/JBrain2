"""A provider's whole-answer body, served the way the adapters now ask for every answer: as a
stream. Every model call goes over SSE (`jbrain.llm.live`), so a test that scripts a finished
chat-completions body still writes it whole and gets it back as the events a
real server would send for it."""

from __future__ import annotations

import json
from typing import Any

import httpx


def whole_answer(body: Any, status: int = 200) -> httpx.Response:
    """`body` as SSE in the chat-completions dialect; anything else is sent as one raw event,
    so a malformed body still reaches the adapter malformed."""
    if isinstance(body, dict) and isinstance(body.get("choices"), list) and body["choices"]:
        events = _openai(body)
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
