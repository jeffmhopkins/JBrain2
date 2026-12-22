"""Nothing pins, saves, restores or erases a slot on Gufo (docs/plans/GUFO_ENGINE_PLAN.md G2).

Gufo's sessions float and its own cache restores prefixes, so the catalog marks it
`pins_slots=False`: every slot-work path reads `slot_pool_of`, the gateway refuses a slot
action outright, and a relayed request loses the fields Gufo refuses. The role caps still
hold, through `pool_of`. Every server is faked; a request that reaches one is recorded.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from jbrain.coder import llm_route as coder_route
from jbrain.growbot import prefix as growbot_prefix
from jbrain.llm import (
    FakeLlmClient,
    LlmRouter,
    LlmTurn,
    LlmUsage,
    UserMessage,
    gufo_cache,
    kv_prefix,
    local_catalog,
    openai_compat,
)
from jbrain.llm.kv_pool_guard import KvPoolGuard
from jbrain.llm.local_gateway import LocalGatewayClient, LocalGatewayError
from jbrain.llm.openai_slot_fit import pinned_request, strip_client_overrides
from jbrain.llm.slot_roles import WARM_ROLE, SlotCapError, SlotRole
from tests.unit.streamed import whole_answer

GUFO = local_catalog.GUFO_QWEN4_ID
Q8E = "qwen4-35b-a3b-q8e"


def _served(model_id: str) -> str:
    model = local_catalog.get(model_id)
    assert model is not None
    return model.served_model


def test_gufo_pins_no_slots_but_keeps_its_pool_for_the_caps() -> None:
    gufo = _served(GUFO)
    assert not local_catalog.pins_slots(gufo)
    assert local_catalog.slot_pool_of(gufo) is None
    assert local_catalog.pool_of(gufo) is not None
    q8e = _served(Q8E)
    assert local_catalog.pins_slots(q8e)
    assert local_catalog.slot_pool_of(q8e) is local_catalog.pool_of(q8e)
    # A name outside the catalog keeps llama-server's behavior.
    assert local_catalog.pins_slots("not-in-the-catalog")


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


async def test_the_adapter_never_puts_id_slot_on_a_gufo_request() -> None:
    sent: list[dict[str, Any]] = []
    client = _adapter(sent)
    await client.converse(model=_served(GUFO), system="s", messages=[UserMessage("u")], id_slot=3)
    await client.complete(model=_served(GUFO), system="s", user_text="u", id_slot=3)
    await client.converse(model=_served(Q8E), system="s", messages=[UserMessage("u")], id_slot=3)
    assert ["id_slot" in body for body in sent] == [False, False, True]


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high"])
def test_a_gufo_request_carries_one_effort_field_never_two(effort: str) -> None:
    payload: dict[str, Any] = {"model": _served(GUFO)}
    openai_compat.apply_local_reasoning(payload, effort)
    assert "reasoning_effort" not in payload
    assert payload["chat_template_kwargs"]["enable_thinking"] is (effort != "none")


def test_a_relayed_gufo_request_loses_speculation_and_the_duplicate_effort() -> None:
    payload: dict[str, Any] = {
        "model": _served(GUFO),
        "id_slot": 2,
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
        "cache_persist": False,  # a relay's conversation stays off Gufo's disk tier
        "cache_ram": False,  # and out of its RAM cache, which is the owner's chats'
    }
    # and its idle tool rounds hold the keeper's persona primes back, as a chat's do
    assert gufo_cache.owner_quiet_s(_served(GUFO)) < 5.0


def test_a_lone_top_level_effort_is_kept_on_gufo() -> None:
    payload: dict[str, Any] = {"model": _served(GUFO), "reasoning_effort": "low"}
    strip_client_overrides(payload)
    assert payload["reasoning_effort"] == "low"


def test_a_llama_server_request_keeps_its_speculation_and_both_efforts() -> None:
    payload: dict[str, Any] = {
        "model": _served(Q8E),
        "id_slot": 2,
        "speculative.n_max": 8,
        "reasoning_effort": "low",
        "chat_template_kwargs": {"reasoning_effort": "low"},
    }
    strip_client_overrides(payload)
    assert "id_slot" not in payload
    assert payload["speculative.n_max"] == 8 and payload["reasoning_effort"] == "low"


# --- slot actions --------------------------------------------------------------------------


async def test_the_gateway_sends_no_slot_action_to_gufo() -> None:
    seen: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(200, json={"running": [{"model": _served(GUFO), "state": "ready"}]})

    gw = LocalGatewayClient("http://gw:8080/v1", transport=httpx.MockTransport(handle))
    served = _served(GUFO)
    with pytest.raises(LocalGatewayError, match="no slots"):
        await gw.save_slot(served, 0, "f.bin")
    with pytest.raises(LocalGatewayError, match="no slots"):
        await gw.restore_slot(served, 0, "f.bin")
    with pytest.raises(LocalGatewayError, match="no slots"):
        await gw.erase_slot(served, 0)
    with pytest.raises(LocalGatewayError, match="no slots"):
        await gw.probe_completion(served, {"id_slot": 0, "prompt": "x"}, 5.0)
    assert seen == []


def test_the_disk_prefix_store_never_takes_gufo() -> None:
    store = kv_prefix.KvPrefixStore.__new__(kv_prefix.KvPrefixStore)
    store._patch_absent = set()  # type: ignore[attr-defined]
    assert store._eligible(_served(GUFO)) is None


# --- the router ----------------------------------------------------------------------------


class _NoPlacer:
    async def place(self, *a: Any, **k: Any) -> int | None:
        raise AssertionError("nothing is placed on gufo")

    async def release(self, *a: Any, **k: Any) -> None:
        raise AssertionError("nothing is released on gufo")


def _untouchable_guard() -> KvPoolGuard:
    async def read(model: str) -> list[dict[str, object]]:
        raise AssertionError("gufo's slots are never read for placement")

    async def erase(model: str, slot: int) -> bool:
        raise AssertionError("gufo's slots are never erased")

    return KvPoolGuard(read, erase)


async def test_the_router_sends_a_gufo_call_unpinned_past_a_guard() -> None:
    turn = LlmTurn(text="ok", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(10, 2))
    fake = FakeLlmClient(turns=[turn])
    router = LlmRouter(
        {"local": fake},
        {"agent.turn": ("local", _served(GUFO))},
        pool_guard=_untouchable_guard(),
        slot_placer=_NoPlacer(),  # type: ignore[arg-type]
    )
    await router.converse(
        "agent.turn", system="s", messages=[UserMessage("hi")], slot_role=SlotRole.INTERACTIVE
    )
    assert fake.converse_calls[0]["id_slot"] is None


async def test_the_router_still_holds_the_role_cap_on_gufo() -> None:
    fake = FakeLlmClient(turns=[])
    router = LlmRouter(
        {"local": fake},
        {"agent.turn": ("local", _served(GUFO))},
        pool_guard=_untouchable_guard(),
        slot_placer=_NoPlacer(),  # type: ignore[arg-type]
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
        pool_guard=_untouchable_guard(),
        slot_placer=_NoPlacer(),  # type: ignore[arg-type]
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
        pool_guard=_untouchable_guard(),
        slot_placer=_NoPlacer(),  # type: ignore[arg-type]
    )
    await router.converse("agent.turn", system="s", messages=[UserMessage("hi")], max_tokens=16_384)
    assert fake.converse_calls[0]["max_tokens"] == 16_384


# --- the shared relay, the gateway's own pins, growbot -------------------------------------


async def test_a_relayed_gufo_request_is_never_placed_or_pinned() -> None:
    payload: dict[str, Any] = {"model": _served(GUFO), "messages": []}
    async with pinned_request(
        _untouchable_guard(),
        _served(GUFO),
        payload,
        100,
        SlotRole.INTERACTIVE,
        placer=_NoPlacer(),  # type: ignore[arg-type]
        key="k",
    ) as slot:
        assert slot is None
    assert "id_slot" not in payload


async def test_the_gateway_picks_no_slot_for_a_gufo_warm_or_probe() -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        raise AssertionError("gufo's slots are never read to pick one")

    gw = LocalGatewayClient("http://gw:8080/v1", transport=httpx.MockTransport(handle))
    gw.set_slot_picker(lambda model, role: 0)
    assert await gw.slot_for(_served(GUFO), WARM_ROLE) is None


async def test_a_gufo_warm_or_probe_stays_out_of_the_ram_cache() -> None:
    bodies: list[dict[str, Any]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/running":
            running = [{"model": _served(m), "state": "ready"} for m in (GUFO, Q8E)]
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
    await gw.text_probe(_served(Q8E))
    assert "cache_ram" not in bodies[-1]


def test_growbot_keeps_no_creature_slot_on_gufo() -> None:
    assert not growbot_prefix.pooled(_served(GUFO))
    assert growbot_prefix.pooled(_served(Q8E))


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
