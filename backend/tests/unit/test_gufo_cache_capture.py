"""One-off calls on Gufo keep only their prefix in its cache (`llm/cache_capture.py`).

Owner, 2026-12-20: a title or an inbox triage label pushed a chat's warm state out of Gufo's
pool and RAM cache. Gufo's `cache_capture: false` keeps such a call out of both, and the
first call of each prefix per window still captures, so the prefix itself stays cached.
Every server is faked; each request body that reaches one is recorded.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from jbrain.llm import LlmRouter, UserMessage, cache_capture, local_catalog, openai_compat
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTool
from tests.unit.streamed import whole_answer

GUFO = local_catalog.GUFO_QWEN4_ID
Q8E = "qwen4-35b-a3b-q8e"


def _served(model_id: str) -> str:
    model = local_catalog.get(model_id)
    assert model is not None
    return model.served_model


def _adapter(
    sent: list[dict[str, Any]], provider: str = "local"
) -> openai_compat.OpenAiCompatClient:
    def handle(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return whole_answer(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    return openai_compat.OpenAiCompatClient(
        "http://local-llm:8080/v1", "", provider=provider, transport=httpx.MockTransport(handle)
    )


def _router(sent: list[dict[str, Any]], model_id: str) -> LlmRouter:
    served = _served(model_id)
    return LlmRouter(
        {"local": _adapter(sent)},
        {
            "triage.classify": ("local", served),
            "session.title": ("local", served),
            "agent.turn": ("local", served),
        },
    )


def _captures(sent: list[dict[str, Any]]) -> list[bool]:
    return [body.get("cache_capture", True) for body in sent]


# --- the gate ------------------------------------------------------------------------------


def test_a_prefix_captures_once_per_window() -> None:
    now = [1000.0]
    gate = cache_capture.CaptureGate(clock=lambda: now[0])
    assert gate.capture("a")
    assert not gate.capture("a")
    assert gate.capture("b")
    now[0] += cache_capture.RECAPTURE_S - 1
    assert not gate.capture("a")
    now[0] += 1
    assert gate.capture("a")
    assert not gate.capture("a")


def test_the_gate_forgets_its_oldest_prefix_when_full() -> None:
    now = [0.0]
    gate = cache_capture.CaptureGate(clock=lambda: now[0])
    for i in range(300):
        now[0] += 0.001
        assert gate.capture(str(i))
    assert gate.capture("0")  # forgotten, so it captures again
    assert not gate.capture("299")


def test_the_prefix_key_covers_what_breaks_reuse() -> None:
    base = cache_capture.prefix_key("m", "sys")
    tool = LlmTool(name="t", description="d", input_schema={"type": "object"})
    assert base == cache_capture.prefix_key("m", "sys")
    assert base != cache_capture.prefix_key("m2", "sys")
    assert base != cache_capture.prefix_key("m", "sys2")
    assert base != cache_capture.prefix_key("m", "sys", tools=[tool])
    assert base != cache_capture.prefix_key("m", "sys", json_schema={"type": "object"})
    assert base != cache_capture.prefix_key("m", "sys", reasoning_effort="low")


def _sent_under(gate: cache_capture.CaptureGate, role: SlotRole, provider: str, model: str):
    with gate.scoped(role, provider, model, system="s"):
        payload: dict[str, Any] = {}
        cache_capture.apply(payload)
    return payload.get("cache_capture", True)


def test_only_a_one_off_on_gufo_is_scoped() -> None:
    gate = cache_capture.CaptureGate()
    gufo, q8e = _served(GUFO), _served(Q8E)
    assert _sent_under(gate, SlotRole.SMALL, "local", gufo) is True  # the first captures
    assert _sent_under(gate, SlotRole.SMALL, "local", gufo) is False
    for role in set(SlotRole) - cache_capture.THROWAWAY_ROLES:
        assert _sent_under(gate, role, "local", gufo) is True
    # llama-server pins its own slots and would refuse the field; a cloud API never sees it.
    for provider, model in (("local", q8e), ("anthropic", gufo)):
        assert _sent_under(gate, SlotRole.SMALL, provider, model) is True
        assert _sent_under(gate, SlotRole.SMALL, provider, model) is True


def test_a_failed_capture_gives_its_window_back() -> None:
    """Review of #2469: a capturing send that never landed left the prefix uncached for ten
    minutes, every later one-off going out without capture."""
    gate = cache_capture.CaptureGate()
    gufo = _served(GUFO)
    with pytest.raises(RuntimeError), gate.scoped(SlotRole.SMALL, "local", gufo, system="s"):
        raise RuntimeError("connection refused")
    assert _sent_under(gate, SlotRole.SMALL, "local", gufo) is True
    # A failed send that was already uncaptured takes nothing from the one that captured.
    with pytest.raises(RuntimeError), gate.scoped(SlotRole.SMALL, "local", gufo, system="s"):
        raise RuntimeError("boom")
    assert _sent_under(gate, SlotRole.SMALL, "local", gufo) is False


# --- the wire ------------------------------------------------------------------------------


async def test_a_gufo_one_off_keeps_only_its_prefix() -> None:
    sent: list[dict[str, Any]] = []
    router = _router(sent, GUFO)
    for text in ("first email", "second email", "third email"):
        await router.complete("triage.classify", system="triage rules", user_text=text)
    await router.complete("triage.classify", system="other rules", user_text="x")
    assert _captures(sent) == [True, False, False, True]
    # True is Gufo's default, so it is never written.
    assert "cache_capture" not in sent[0]


async def test_a_gufo_one_off_converse_is_scoped_too() -> None:
    sent: list[dict[str, Any]] = []
    router = _router(sent, GUFO)
    for _ in range(2):
        await router.converse("session.title", system="name it", messages=[UserMessage("chat")])
    assert _captures(sent) == [True, False]


async def test_a_gufo_chat_turn_always_captures() -> None:
    sent: list[dict[str, Any]] = []
    router = _router(sent, GUFO)
    for _ in range(3):
        await router.converse(
            "agent.turn",
            system="jerv",
            messages=[UserMessage("hi")],
            slot_role=SlotRole.INTERACTIVE,
        )
    # A background caller naming a non-one-off role keeps capturing on a one-off task too.
    for _ in range(2):
        await router.complete(
            "triage.classify", system="jerv", user_text="u", slot_role=SlotRole.SCHEDULED
        )
    assert _captures(sent) == [True] * 5
    assert all("cache_capture" not in body for body in sent)


async def test_llama_server_never_sees_the_field() -> None:
    sent: list[dict[str, Any]] = []
    router = _router(sent, Q8E)
    for _ in range(3):
        await router.complete("triage.classify", system="triage rules", user_text="u")
    assert all("cache_capture" not in body for body in sent)


async def test_a_cloud_adapter_never_writes_it() -> None:
    sent: list[dict[str, Any]] = []
    client = _adapter(sent, provider="openai")
    gate = cache_capture.CaptureGate()
    gufo = _served(GUFO)
    with gate.scoped(SlotRole.SMALL, "local", gufo, system="s"):
        pass
    # The gate would send it here, yet the adapter is not the local one.
    with gate.scoped(SlotRole.SMALL, "local", gufo, system="s"):
        await client.complete(model=gufo, system="s", user_text="u")
    assert "cache_capture" not in sent[0]


async def test_the_scope_ends_with_its_call() -> None:
    sent: list[dict[str, Any]] = []
    client = _adapter(sent)
    gate = cache_capture.CaptureGate()
    gufo = _served(GUFO)
    with gate.scoped(SlotRole.SMALL, "local", gufo, system="s"):
        pass
    with gate.scoped(SlotRole.SMALL, "local", gufo, system="s"):
        await client.complete(model=gufo, system="s", user_text="u")
    await client.complete(model=gufo, system="s", user_text="u")
    assert _captures(sent) == [False, True]


async def test_a_router_call_that_fails_captures_on_the_next() -> None:
    attempts: list[dict[str, Any]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        attempts.append(json.loads(req.content))
        if len(attempts) == 1:
            return httpx.Response(400, json={"error": {"message": "bad"}})
        return whole_answer(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    adapter = openai_compat.OpenAiCompatClient(
        "http://local-llm:8080/v1", "", provider="local", transport=httpx.MockTransport(handle)
    )
    router = LlmRouter({"local": adapter}, {"triage.classify": ("local", _served(GUFO))})
    with pytest.raises(Exception):  # noqa: B017 - whichever error the adapter maps a 400 to
        await router.complete("triage.classify", system="rules", user_text="a")
    await router.complete("triage.classify", system="rules", user_text="b")
    await router.complete("triage.classify", system="rules", user_text="c")
    assert _captures(attempts) == [True, True, False]
