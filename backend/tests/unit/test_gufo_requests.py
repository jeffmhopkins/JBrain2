"""What a request to Gufo carries (docs/plans/GUFO_ENGINE_PLAN.md G2).

Gufo's sessions float and its own cache restores prefixes, so no call names a slot; a relayed
request loses the fields Gufo refuses, and the role caps still hold through `pool_of`. Every
server is faked; a request that reaches one is recorded.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from jbrain.coder import llm_route as coder_route
from jbrain.llm import (
    FakeLlmClient,
    LlmRouter,
    UserMessage,
    gufo_cache,
    local_catalog,
    openai_compat,
)
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.openai_slot_fit import strip_client_overrides
from jbrain.llm.slot_roles import SlotCapError, SlotRole
from tests.unit.streamed import whole_answer

GUFO = local_catalog.GUFO_QWEN4_ID


def _served(model_id: str) -> str:
    model = local_catalog.get(model_id)
    assert model is not None
    return model.served_model


# --- the wire ------------------------------------------------------------------------------


def _adapter(sent: list[dict[str, Any]]) -> openai_compat.OpenAiCompatClient:
    def handle(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return whole_answer(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    return openai_compat.OpenAiCompatClient(
        "http://local-llm:8080/v1", "", provider="local", transport=httpx.MockTransport(handle)
    )


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high"])
def test_a_gufo_request_carries_one_effort_field_never_two(effort: str) -> None:
    payload: dict[str, Any] = {"model": _served(GUFO)}
    openai_compat.apply_local_reasoning(payload, effort)
    assert "reasoning_effort" not in payload
    assert payload["chat_template_kwargs"]["enable_thinking"] is (effort != "none")


def test_a_relayed_gufo_request_loses_speculation_and_the_duplicate_effort() -> None:
    payload: dict[str, Any] = {
        "model": _served(GUFO),
        "id_slot": 2,  # a client's slot choice goes too
        "speculative.n_max": 8,
        "speculative.p_min": 0.5,
        "n_draft": 4,
        "draft_model": "x",
        "cache_sacrificial": False,
        "reasoning_effort": "low",
        "chat_template_kwargs": {"reasoning_effort": "xhigh"},
        "temperature": 0.6,
    }
    strip_client_overrides(payload)
    assert payload == {
        "model": _served(GUFO),
        "chat_template_kwargs": {"reasoning_effort": "xhigh"},
        "temperature": 0.6,
        "cache_persist": False,  # a relay's conversation stays off Gufo's disk tier,
        "cache_persist_prefix": True,  # but for its starting prompt, as every call's
        "cache_ram": False,  # and out of its RAM cache, which is the owner's chats'
    }
    # and its idle tool rounds hold the keeper's persona primes back, as a chat's do
    assert gufo_cache.owner_quiet_s(_served(GUFO)) < 5.0


def test_a_lone_top_level_effort_is_kept_on_gufo() -> None:
    payload: dict[str, Any] = {"model": _served(GUFO), "reasoning_effort": "low"}
    strip_client_overrides(payload)
    assert payload["reasoning_effort"] == "low"


# --- the router ----------------------------------------------------------------------------


async def test_the_router_still_holds_the_role_cap_on_gufo() -> None:
    fake = FakeLlmClient(turns=[])
    router = LlmRouter(
        {"local": fake},
        {"agent.turn": ("local", _served(GUFO))},
    )
    pool = local_catalog.pool_of(_served(GUFO))
    assert pool is not None
    huge = "word " * (pool.cap(SlotRole.INTERACTIVE) * 2)
    with pytest.raises(SlotCapError):
        await router.converse(
            "agent.turn", system="s", messages=[UserMessage(huge)], slot_role=SlotRole.INTERACTIVE
        )
    assert fake.converse_calls == []


async def test_a_watched_gufo_turn_fills_to_the_slot_budget_with_no_tender() -> None:
    """Owner, 2026-12-19: a Research turn on Gufo was cut off mid-think at the base 16k, since
    the fill was held back for want of a tender Gufo does not need."""
    fake = FakeLlmClient()
    router = LlmRouter(
        {"local": fake},
        {"agent.turn": ("local", _served(GUFO))},
    )
    await router.converse(
        "agent.turn", system="s", messages=[UserMessage("hi")], max_tokens=16_384, fill_slot=True
    )
    pool = local_catalog.pool_of(_served(GUFO))
    assert pool is not None
    cap = pool.cap(SlotRole.INTERACTIVE)
    assert cap - 2_000 < fake.converse_calls[0]["max_tokens"] <= cap


async def test_an_unwatched_gufo_call_keeps_the_base_budget() -> None:
    fake = FakeLlmClient()
    router = LlmRouter(
        {"local": fake},
        {"agent.turn": ("local", _served(GUFO))},
    )
    await router.converse("agent.turn", system="s", messages=[UserMessage("hi")], max_tokens=16_384)
    assert fake.converse_calls[0]["max_tokens"] == 16_384


# --- the gateway's own requests, the coder relay --------------------------------------------


async def test_a_gufo_warm_or_probe_stays_out_of_the_ram_cache() -> None:
    bodies: list[dict[str, Any]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/running":
            running = [{"model": _served(GUFO), "state": "ready"}]
            return httpx.Response(200, json={"running": running})
        if req.method == "POST":
            bodies.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 3}},
        )

    gw = LocalGatewayClient("http://gw/v1", transport=httpx.MockTransport(handle))
    await gw._warm(_served(GUFO), system="you are jerv", tools=[])
    await gw.tool_probe(_served(GUFO))
    await gw.text_probe(_served(GUFO))
    assert len(bodies) == 3 and all(b["cache_ram"] is False for b in bodies)


def test_the_coder_scrub_keeps_only_the_standard_usage_counts() -> None:
    chunk: dict[str, Any] = {
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "cached_tokens": 9,
            "prompt_tokens_details": {"cached_tokens": 9},
            "cache_hit": True,
        },
        "timings": {"cache_n": 9},
    }
    out: dict[str, Any] = {}
    coder_route.scrub(chunk, out)
    assert chunk == {"usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}
    assert out == {"cached_tokens": 9, "prompt_tokens": 10, "completion_tokens": 2}
