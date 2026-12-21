"""What Gufo keeps of each call (`llm/gufo_cache.py`): on its disk tier only the keeper's
primed prefixes, and in its sessions the owner's chats ahead of automated work (patch 0010's
`cache_sacrificial`). Owner, 2026-12-21. Every server is faked."""

from __future__ import annotations

import json
from typing import Any

import httpx

from jbrain import model_calls
from jbrain.llm import LlmRouter, UserMessage, gufo_cache, local_catalog, openai_compat
from jbrain.llm.openai_slot_fit import strip_client_overrides
from tests.unit.streamed import whole_answer


def _served(model_id: str) -> str:
    model = local_catalog.get(model_id)
    assert model is not None
    return model.served_model


GUFO = _served(local_catalog.GUFO_QWEN4_ID)


def _router(sent: list[dict[str, Any]], served: str) -> LlmRouter:
    def handle(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return whole_answer(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    client = openai_compat.OpenAiCompatClient(
        "http://local-llm:8080/v1", "", provider="local", transport=httpx.MockTransport(handle)
    )
    return LlmRouter({"local": client}, {"agent.turn": ("local", served)})


async def _turn(router: LlmRouter) -> None:
    await router.converse("agent.turn", system="s", messages=[UserMessage(text="hi")])


async def test_a_chat_turn_stays_off_disk_and_keeps_its_session() -> None:
    sent: list[dict[str, Any]] = []
    with model_calls.about(activity=model_calls.CHAT, kind="Chat", ref="chat:1"):
        await _turn(_router(sent, GUFO))
    (body,) = sent
    assert body["cache_persist"] is False
    assert "cache_sacrificial" not in body


async def test_automated_work_gives_up_its_session_first() -> None:
    for about in (
        {"activity": model_calls.JOBS, "kind": "Scheduled task"},
        {"activity": model_calls.JOBS, "kind": "Sub-agent"},
        {},
    ):
        sent: list[dict[str, Any]] = []
        with model_calls.about(**about):
            await _turn(_router(sent, GUFO))
        assert sent[0]["cache_sacrificial"] is True, about
        assert sent[0]["cache_persist"] is False


async def test_a_chats_sub_agent_keeps_its_session_and_marks_the_owner_busy() -> None:
    sent: list[dict[str, Any]] = []
    gufo_cache._owner_at.clear()
    assert gufo_cache.owner_quiet_s(GUFO) == float("inf")
    with model_calls.about(activity=model_calls.CHAT, kind="Sub-agent"):
        await _turn(_router(sent, GUFO))
    assert "cache_sacrificial" not in sent[0]
    assert gufo_cache.owner_quiet_s(GUFO) < 5.0


async def test_automated_work_leaves_the_owner_quiet() -> None:
    gufo_cache._owner_at.clear()
    with model_calls.about(activity=model_calls.JOBS, kind="Scheduled task"):
        await _turn(_router([], GUFO))
    with gufo_cache.priming():
        await _turn(_router([], GUFO))
    assert gufo_cache.owner_quiet_s(GUFO) == float("inf")


async def test_a_keeper_prime_persists_its_prefix_and_yields_its_session() -> None:
    sent: list[dict[str, Any]] = []
    with gufo_cache.priming():
        await _turn(_router(sent, GUFO))
    assert sent[0]["cache_persist"] is True and sent[0]["cache_sacrificial"] is True


async def test_a_slot_pinning_model_never_sees_gufos_fields() -> None:
    pinned = next(m for m in local_catalog.CATALOG if m.pins_slots and m.kv_pool is not None)
    sent: list[dict[str, Any]] = []
    with gufo_cache.priming():
        await _turn(_router(sent, pinned.served_model))
    assert "cache_persist" not in sent[0] and "cache_sacrificial" not in sent[0]


def test_a_relayed_clients_request_stays_off_gufos_disk() -> None:
    payload: dict[str, Any] = {"model": GUFO, "cache_persist": True}
    strip_client_overrides(payload)
    assert payload["cache_persist"] is False
