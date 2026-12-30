"""What Gufo keeps of each call (`llm/gufo_cache.py`): on its disk tier only the keeper's
primed prefixes, and in its sessions the owner's chats ahead of automated work (patch 0010's
`cache_sacrificial`). Owner, 2026-12-21. Every server is faked."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from jbrain import model_calls
from jbrain.agent.agents import MINECRAFT_DAVE_AGENT
from jbrain.agent.priming import FIXED_PROMPT_PERSONAS
from jbrain.analysis.converse import NOTE_CONVERSE_AGENT
from jbrain.llm import LlmRouter, UserMessage, gufo_cache, local_catalog, openai_compat
from jbrain.llm.errors import LlmError
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.openai_slot_fit import strip_client_overrides
from jbrain.llm.types import LlmTool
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


_TOOLS = [LlmTool("t", "a tool", {"type": "object", "properties": {}})]


async def _turn(router: LlmRouter) -> None:
    await router.converse("agent.turn", system="s", messages=[UserMessage(text="hi")], tools=_TOOLS)


async def test_a_chat_turn_stays_off_disk_and_keeps_its_session() -> None:
    sent: list[dict[str, Any]] = []
    with (
        model_calls.about(activity=model_calls.CHAT, kind="Chat", ref="chat:1"),
        gufo_cache.fixed_prompt(True),
    ):
        await _turn(_router(sent, GUFO))
    (body,) = sent
    assert body["cache_persist"] is False
    assert body["cache_persist_prefix"] is True  # its persona's starting prompt only (patch 0014)
    assert "cache_sacrificial" not in body


async def test_automated_work_gives_up_its_session_first() -> None:
    abouts: tuple[dict[str, Any], ...] = (
        {"activity": model_calls.JOBS, "kind": "Scheduled task"},
        {"activity": model_calls.JOBS, "kind": "Sub-agent"},
        {},
    )
    for about in abouts:
        sent: list[dict[str, Any]] = []
        with model_calls.about(**about):
            await _turn(_router(sent, GUFO))
        assert sent[0]["cache_sacrificial"] is True, about
        assert sent[0]["cache_persist"] is False
        # Its system prompt may carry its own brief or state, which Gufo would write whole.
        assert "cache_persist_prefix" not in sent[0]


async def test_a_chats_sub_agent_keeps_its_session_and_marks_the_owner_busy() -> None:
    sent: list[dict[str, Any]] = []
    assert gufo_cache.owner_quiet_s(GUFO) == float("inf")
    with model_calls.about(activity=model_calls.CHAT, kind="Sub-agent"):
        await _turn(_router(sent, GUFO))
    assert "cache_sacrificial" not in sent[0]
    assert gufo_cache.owner_quiet_s(GUFO) < 5.0


async def test_automated_work_leaves_the_owner_quiet() -> None:
    with model_calls.about(activity=model_calls.JOBS, kind="Scheduled task"):
        await _turn(_router([], GUFO))
    with gufo_cache.priming():
        await _turn(_router([], GUFO))
    assert gufo_cache.owner_quiet_s(GUFO) == float("inf")


async def test_a_keeper_prime_writes_only_its_prefix_and_yields_its_session() -> None:
    """Box, 2026-12-29: a prime that wrote its whole prompt wrote about 26 GB a day. It reaches
    the disk as every call does, its starting prompt only."""
    sent: list[dict[str, Any]] = []
    with gufo_cache.priming():
        await _turn(_router(sent, GUFO))
    assert sent[0]["cache_persist"] is False and sent[0]["cache_persist_prefix"] is True
    assert sent[0]["cache_sacrificial"] is True


async def test_a_persona_whose_prompt_carries_the_chat_keeps_it_off_disk() -> None:
    """Minecraft Dave's prompt carries the chat's player and their memory, the note persona's
    the owner's standing instructions: Gufo would write them whole."""
    for fixed in (False, None):
        sent: list[dict[str, Any]] = []
        with contextlib.ExitStack() as stack:
            stack.enter_context(model_calls.about(activity=model_calls.CHAT, kind="Chat"))
            if fixed is not None:
                stack.enter_context(gufo_cache.fixed_prompt(fixed))
            await _turn(_router(sent, GUFO))
        assert sent[0]["cache_persist"] is False and "cache_persist_prefix" not in sent[0]


def test_only_personas_with_a_fixed_prompt_keep_it_on_disk() -> None:
    assert "jerv" in FIXED_PROMPT_PERSONAS
    assert not {MINECRAFT_DAVE_AGENT, NOTE_CONVERSE_AGENT, "curator"} & FIXED_PROMPT_PERSONAS


async def test_a_chat_call_without_tools_keeps_its_prompt_off_disk() -> None:
    """A chat's helpers (its title) are no persona's fixed prompt: they may carry the chat."""
    sent: list[dict[str, Any]] = []
    with (
        model_calls.about(activity=model_calls.CHAT, kind="Chat", ref="chat:1"),
        gufo_cache.fixed_prompt(True),
    ):
        await _router(sent, GUFO).converse(
            "agent.turn", system="s", messages=[UserMessage(text="hi")]
        )
    assert sent[0]["cache_persist"] is False and "cache_persist_prefix" not in sent[0]


async def test_a_model_outside_the_catalog_never_sees_gufos_fields() -> None:
    sent: list[dict[str, Any]] = []
    with gufo_cache.priming():
        await _turn(_router(sent, "an-operator-model"))
    assert (
        not {
            "cache_persist",
            "cache_persist_prefix",
            "cache_sacrificial",
            "cache_ram",
        }
        & sent[0].keys()
    )


def test_a_relayed_clients_request_stays_off_gufos_disk() -> None:
    payload: dict[str, Any] = {"model": GUFO, "cache_persist": True}
    strip_client_overrides(payload)
    assert payload["cache_persist"] is False and "cache_persist_prefix" not in payload


# --- The RAM cache: only chats the owner replied in, latest first (owner, 2026-12-22) ---------


@pytest.fixture
def _fresh_replies() -> Iterator[None]:
    gufo_cache._replied.clear()
    yield
    gufo_cache._replied.clear()
    local_catalog.set_kv_type_selection({})
    local_catalog.set_cache_ram_selection({})


async def _chat_turn(router: LlmRouter, chat: str, *, task: str = "agent.turn", **about: str):
    scope: dict[str, Any] = {
        "activity": model_calls.CHAT,
        "kind": "Chat",
        "ref": f"chat:{chat}",
        **about,
    }
    with model_calls.about(**scope), gufo_cache.fixed_prompt(True):
        await router.converse(task, system="s", messages=[UserMessage(text="hi")], tools=_TOOLS)


@pytest.mark.usefixtures("_fresh_replies")
async def test_only_a_chat_the_owner_replied_in_keeps_a_checkpoint() -> None:
    sent: list[dict[str, Any]] = []
    router = _router(sent, GUFO)
    await _chat_turn(router, "a")
    gufo_cache.owner_replied("a")
    await _chat_turn(router, "a")
    # A plan step or a reminder in the same chat carries on what the owner replied to.
    await _chat_turn(router, "a", purpose="Working the next step of your plan")
    # What runs under or beside the chat is not the chat.
    await _chat_turn(router, "a", kind="Sub-agent", ref="chat:child")
    await _chat_turn(router, "a", kind="Browsing")
    with model_calls.about(activity=model_calls.JOBS, kind="Scheduled task", ref="task:1"):
        await _turn(router)
    with gufo_cache.priming():
        await _chat_turn(router, "a")
    assert [b["cache_ram"] for b in sent] == [False, True, True, False, False, False, False]
    # No conversation reaches the disk, whatever the RAM cache holds: only the chat's starting
    # prompt, never a sub-agent's, a browsing run's or a scheduled task's.
    assert [b["cache_persist"] for b in sent] == [False] * 7
    assert [b.get("cache_persist_prefix", False) for b in sent] == [
        True,
        True,
        True,
        False,
        False,
        False,
        True,
    ]


@pytest.mark.usefixtures("_fresh_replies")
async def test_the_streamed_turn_says_the_same() -> None:
    sent: list[dict[str, Any]] = []
    router = _router(sent, GUFO)
    gufo_cache.owner_replied("a")
    with model_calls.about(activity=model_calls.CHAT, kind="Chat", ref="chat:a"):
        parts = router.converse_stream("agent.turn", system="s", messages=[UserMessage(text="hi")])
        async for _part in parts:
            pass
    assert sent[0]["cache_ram"] is True
    assert gufo_cache._replied["chat:a"] == 1  # the size the call reported


@pytest.mark.usefixtures("_fresh_replies")
async def test_a_stopped_call_still_leaves_the_chats_size() -> None:
    """A Stop ends a call before it reports its prompt, and a chat counted as empty would let
    another chat take the room its checkpoint is in."""
    sent: list[dict[str, Any]] = []
    router = _router(sent, GUFO)
    gufo_cache.owner_replied("a")
    with model_calls.about(activity=model_calls.CHAT, kind="Chat", ref="chat:a"):
        parts = router.converse_stream(
            "agent.turn", system="s" * 400_000, messages=[UserMessage(text="hi")]
        )
        await anext(parts)
        await parts.aclose()  # type: ignore[attr-defined]
    assert gufo_cache._replied["chat:a"] > 50_000


def _keeps(chat: str) -> bool:
    with model_calls.about(activity=model_calls.CHAT, kind="Chat", ref=f"chat:{chat}"):
        return gufo_cache.keeps_checkpoint(GUFO)


def _size(chat: str, tokens: int) -> None:
    with model_calls.about(activity=model_calls.CHAT, kind="Chat", ref=f"chat:{chat}"):
        gufo_cache.note_size(tokens)


@pytest.mark.usefixtures("_fresh_replies")
def test_the_latest_reply_comes_first_and_others_keep_what_fits_beside_it() -> None:
    for chat, tokens in (("old", 200_000), ("mid", 400_000), ("new", 300_000)):
        gufo_cache.owner_replied(chat)
        _size(chat, tokens)
    # 10 GiB holds about 740k tokens: new and mid fit, old does not.
    assert _keeps("new") and _keeps("mid") and not _keeps("old")
    # A reply moves a chat to the front, and pushes out what no longer fits.
    gufo_cache.owner_replied("old")
    assert _keeps("old") and _keeps("new") and not _keeps("mid")
    # The latest is never refused on an estimate; Gufo refuses what it cannot hold, and then it
    # takes no room from the others.
    _size("old", 900_000)
    assert _keeps("old") and _keeps("new") and _keeps("mid")
    # f16 rows are nearly twice as big, so fewer chats fit.
    _size("old", 80_000)
    assert _keeps("new")
    local_catalog.set_kv_type_selection({local_catalog.GUFO_QWEN4_ID: "f16"})
    assert _keeps("old") and _keeps("new") and not _keeps("mid")
    local_catalog.set_cache_ram_selection({local_catalog.GUFO_QWEN4_ID: 0})
    assert not any(_keeps(c) for c in ("old", "mid", "new"))


@pytest.mark.usefixtures("_fresh_replies")
def test_the_replies_remembered_are_bounded() -> None:
    for i in range(gufo_cache._REPLIED_MAX + 5):
        gufo_cache.owner_replied(str(i))
    assert len(gufo_cache._replied) == gufo_cache._REPLIED_MAX
    assert "chat:0" not in gufo_cache._replied


@pytest.mark.usefixtures("_fresh_replies")
def test_the_creatures_conversation_counts_as_a_chat_once_spoken_to() -> None:
    """Owner, 2026-12-22: "Yes, treat Dave as my chat". Talking to it is the reply; a beat of
    its own never pushes ahead of the chat the owner is in."""
    assert not gufo_cache.keeps_creature(GUFO, "p")
    gufo_cache.owner_replied("a")
    _size("a", 720_000)
    gufo_cache.creature_turn("p", spoken=False)
    gufo_cache.note_creature_size("p", 60_000)
    assert _keeps("a") and not gufo_cache.keeps_creature(GUFO, "p")
    gufo_cache.creature_turn("p", spoken=True)
    assert gufo_cache.keeps_creature(GUFO, "p") and not _keeps("a")
    gufo_cache.creature_turn("p", spoken=False)
    assert gufo_cache._replied == {"chat:a": 720_000, "creature:p": 60_000}
    assert not gufo_cache.keeps_creature("an-operator-model", "p")


def test_a_relayed_client_cannot_ask_for_the_ram_cache() -> None:
    payload: dict[str, Any] = {"model": GUFO, "cache_ram": True}
    strip_client_overrides(payload)
    assert payload["cache_ram"] is False


async def test_a_reread_keeps_the_chats_checkpoint_without_counting_as_the_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("_replied", "_replied_at", "_owner_at"):
        monkeypatch.setattr(gufo_cache, name, {})
    gufo_cache.remember_chats([("1", 100)])
    sent: list[dict[str, Any]] = []
    with (
        gufo_cache.rereading(),
        model_calls.about(activity=model_calls.CHAT, kind="Chat", ref="chat:1"),
    ):
        await _turn(_router(sent, GUFO))
    (body,) = sent
    assert body["cache_ram"] is True
    assert body["cache_persist"] is False
    assert "cache_sacrificial" not in body
    assert gufo_cache.owner_quiet_s(GUFO) == float("inf")


def test_stored_chats_go_behind_the_ones_replied_in_since(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_replied", "_replied_at"):
        monkeypatch.setattr(gufo_cache, name, {})
    gufo_cache.owner_replied("now")
    gufo_cache.remember_chats([("newer", 5), ("now", 7), ("older", 9)])
    assert list(gufo_cache._replied) == ["chat:older", "chat:newer", "chat:now"]  # noqa: SLF001
    assert gufo_cache.replied_since("now", 0.0)
    assert not gufo_cache.replied_since("newer", 0.0)


@pytest.mark.parametrize(("rereading", "asks"), [(True, 1), (False, 3)])
async def test_a_cut_reread_is_not_asked_again(rereading: bool, asks: int) -> None:
    """Its engine went, for a render as a rule; the gateway would load it back beside that."""
    sent: list[int] = []

    def cut(_req: httpx.Request) -> httpx.Response:
        sent.append(1)
        return httpx.Response(200, text="", headers={"content-type": "text/event-stream"})

    client = openai_compat.OpenAiCompatClient(
        "http://local-llm:8080/v1", "", provider="local", transport=httpx.MockTransport(cut)
    )
    router = LlmRouter({"local": client}, {"agent.turn": ("local", GUFO)})
    with gufo_cache.rereading() if rereading else contextlib.nullcontext(), pytest.raises(LlmError):
        await _turn(router)
    assert len(sent) == asks


async def test_an_unload_stops_a_reread() -> None:
    task = asyncio.create_task(asyncio.sleep(60))
    gufo_cache.reread_running(task)
    gateway = LocalGatewayClient(
        "http://local-llm:8080", transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    )
    try:
        await gateway.unload(GUFO)
        await asyncio.wait({task}, timeout=1)
    finally:
        gufo_cache.reread_running(None)
    assert task.cancelled()


async def test_a_rereads_own_unload_is_not_cut_short() -> None:
    """A load it sets off aborts by unloading when memory runs short; that must go out."""
    sent: list[str] = []

    async def handle(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        sent.append(req.url.path)
        return httpx.Response(200)

    gateway = LocalGatewayClient("http://local-llm:8080", transport=httpx.MockTransport(handle))
    task = asyncio.create_task(gateway.unload(GUFO))
    gufo_cache.reread_running(task)
    try:
        await task
    finally:
        gufo_cache.reread_running(None)
    assert any("unload" in path for path in sent)
