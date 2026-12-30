"""WarmKeeper.reconcile_once: keep the interactive (agent.turn) local model resident AND
primed with jerv's persona + tools, by issuing a throwaway turn down the SAME path a real
turn takes (router.converse) so the primed prefix matches. It no-ops once primed with the
current tool set, and re-primes when the hidden-tool set flips (the model-gated canvas
pair) or the model is evicted.
"""

import asyncio
import contextlib
import time
from collections.abc import Collection, Sequence
from typing import Any, cast

import pytest

from jbrain import model_calls
from jbrain.agent.chat_reread import ChatPrompt, RecentChat
from jbrain.agent.priming import DISK_PRIMED_PERSONAS
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.llm import gufo_cache, gufo_disk, local_catalog, warm_keeper
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.router import LlmRouter
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTool, LlmTurn, LlmUsage, UserMessage
from jbrain.llm.warm_keeper import WarmKeeper
from jbrain.settings_store import RENDER_HOLD_NAME


@pytest.fixture(autouse=True)
def _owner_not_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """`gufo_cache` keeps "the owner just sent a message" as a module global, which a chat test
    run earlier on the same worker leaves set; every test here starts with no one waiting."""
    monkeypatch.setattr(gufo_cache, "_waiting_at", float("-inf"))


class _FakeGateway:
    def __init__(self, *, running: Collection[str] = ()):
        self._running = set(running)
        self.events: list[str] = []  # load/prime, in the order they happened

    async def running(self) -> set[str]:
        return set(self._running)

    async def load(self, served_model: str, *, warm_system=None, warm_tools=None) -> None:
        # The real load brings weights up and runs a one-token readiness probe. Passing no warm
        # system/tools means it does NOT prefill the persona: the prime after it does.
        assert warm_system is None and warm_tools is None
        self.events.append("load")
        self._running.add(served_model)


class _FakeRouter:
    def __init__(self, served: str | None, gateway: "_FakeGateway | None" = None):
        self._served = served
        self.converses: list[dict[str, object]] = []
        self.fail = False
        self.admitted: list[str] = []
        # Set for the no-coordinator configuration, where admission is inert and the keeper
        # has to do the load itself.
        self.admit_without_loading = False
        # Shared so the prime can be ordered against the load/restore the gateway records.
        self._gateway = gateway
        self.effort: str | None = "low"
        # Every prime's max_tokens. The store's exact-integer save gate is sound ONLY because
        # the prime generates exactly one token; nothing asserted it.
        self.max_tokens: list[int] = []
        self.efforts: list[str | None] = []
        # The role every prime and re-read named.
        self.roles: list[object] = []
        # Set to keep a chat's re-read running until the test lets it go.
        self.hold: asyncio.Event | None = None
        self.held = asyncio.Event()

    async def primary_local_served_model(self) -> str | None:
        return self._served

    async def effective_reasoning_effort(self, task: str) -> str | None:
        # The live box carries a stored "low" on agent.turn — the value whose absence from
        # the gateway warm caused the 2026-08-23 mismatch. Distinctive, not None, so a
        # keeper that drops it on the way to the store cannot pass. Settable, so a test can
        # do what the owner does in Settings and change it under a running keeper.
        return self.effort

    async def admit_local_load(self, served_model: str) -> None:
        # The REAL one loads. `ensure_room` takes the slow path for a non-resident target and
        # calls `gateway.load` itself, so admission and load are one step in production. A fake
        # that only recorded the call hid a double load in the keeper for exactly one review
        # cycle; model the behavior, not the signature.
        self.admitted.append(served_model)
        if self._gateway is not None and not self.admit_without_loading:
            await self._gateway.load(served_model)

    async def converse(
        self,
        task: str,
        *,
        system: str,
        messages,
        tools=(),
        max_tokens=4096,
        slot_role=None,
        effort_override=None,
    ):
        if self.hold is not None and "warmup" not in repr(messages):
            self.held.set()
            await self.hold.wait()
        self.max_tokens.append(max_tokens)
        self.roles.append(slot_role)
        self.efforts.append(effort_override)
        if self._gateway is not None:
            self._gateway.events.append("prime")
        if self.fail:
            raise RuntimeError("gateway cold")
        self.converses.append(
            {"task": task, "system": system, "tools": list(tools), "messages": list(messages)}
        )
        # The keeper logs the turn's usage; distinctive, so it is read off this turn.
        return LlmTurn(
            text="",
            tool_calls=(),
            stop_reason="end_turn",
            usage=LlmUsage(input_tokens=12345, output_tokens=1),
        )


class _Registry:
    def schemas_for(self, scopes, allow=None, extra=(), hidden=()) -> list[LlmTool]:
        # Fewer tools when something is hidden, so a flip is observable via schemas_for.
        base = [LlmTool(name="web_search", description="d", input_schema={})]
        if "crop_regions" not in hidden:
            base.append(LlmTool(name="crop_regions", description="d", input_schema={}))
        return base


@pytest.fixture(autouse=True)
def _owner_never_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """gufo_cache's owner clock is the process's: any earlier test in this worker that sent a
    request through the api (test_coder_llm_route's relay does) leaves the owner looking busy,
    and the keeper's quiet-only work never runs."""
    monkeypatch.setattr(gufo_cache, "_owner_at", {})
    monkeypatch.setattr(gufo_cache, "_waiting_at", float("-inf"))


def _keeper(
    *,
    router: object,
    gateway: object,
    hold: Collection[str] = (),
) -> WarmKeeper:
    async def hold_loader() -> Collection[str]:
        return hold

    return WarmKeeper(
        gateway=cast(LocalGatewayClient, gateway),
        registry=cast(ToolRegistry, _Registry()),
        router=cast(LlmRouter, router),
        hold_loader=hold_loader,
        interval_ready=0.01,
        interval_wait=0.01,
    )


async def test_settles_without_priming_when_agent_turn_is_a_cloud_route() -> None:
    r = _FakeRouter(None)
    keeper = _keeper(router=r, gateway=_FakeGateway())
    assert await keeper.reconcile_once() is True
    assert r.converses == []


async def test_leaves_the_box_alone_while_a_hold_names_another_model() -> None:
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=_FakeGateway(), hold={"test-other"})
    assert await keeper.reconcile_once() is True
    assert r.converses == []


async def test_leaves_the_box_alone_while_a_render_holds_it_even_for_its_own_model() -> None:
    """A hold naming jerv's own model must not let it load beside a lent render."""
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=_FakeGateway(), hold={"test-model", "music-render"})
    assert await keeper.reconcile_once() is True
    assert r.converses == []


async def test_primes_via_the_real_turn_path_when_not_resident() -> None:
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=_FakeGateway())
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1
    c = r.converses[0]
    assert c["task"] == "agent.turn"  # primes as the real task so effort+tools match a turn
    assert c["system"] and c["tools"]  # persona AND tools, not persona-only


async def test_no_reprime_once_primed_with_the_same_tool_set() -> None:
    # Resident + already primed this (model, hidden) → leave any live conversation be.
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=_FakeGateway(running={"test-model"}))
    assert await keeper.reconcile_once() is True  # primes once
    assert await keeper.reconcile_once() is True  # no-op
    assert len(r.converses) == 1


async def test_reprimes_when_the_hidden_tool_set_flips() -> None:
    # The hidden set is model-gated (the crop lane): a route change from an unqualified
    # model to a canvas-qualified one flips it, so the earlier prime no longer matches a
    # live turn and the keeper re-primes with the new tool set.
    r = _FakeRouter("test-model")  # unqualified: the crop lane is hidden
    gw = _FakeGateway(running={"test-model", local_catalog.GUFO_FLASH_NEXT_ID})
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1 and len(cast(Sequence, r.converses[0]["tools"])) == 1
    r._served = (
        local_catalog.GUFO_FLASH_NEXT_ID
    )  # re-routed to a canvas-qualified model: nothing hidden
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 2 and len(cast(Sequence, r.converses[1]["tools"])) == 2


async def test_reprimes_after_the_model_is_evicted() -> None:
    gw = _FakeGateway(running={"test-model"})
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True  # primes
    gw._running.clear()  # evicted (a coder swap, an image render)
    assert await keeper.reconcile_once() is True  # re-primes (also reloads via converse)
    assert len(r.converses) == 2


async def test_note_prefix_lost_forces_a_reprime_the_running_check_would_miss() -> None:
    """The bug this closes: an evict and its end-of-turn restore that BOTH complete between
    ticks leave the model running and the memo set, so the keeper reports settled and the
    owner's next jerv turn pays a cold prefill in the FOREGROUND. Residency now reports the
    dropped prefix edge-wise, which is the only signal available when the level never changes."""
    gw = _FakeGateway(running={"test-model"})
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1
    # Evicted and restored between ticks: still resident, so `running` looks unchanged.
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1  # ...and without the hook it would stay stale here

    keeper.note_prefix_lost("test-model")
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 2


async def test_note_prefix_lost_ignores_a_different_model() -> None:
    """A coder or vision model losing its prefix says nothing about jerv's — clearing the memo
    then would cost a needless 56s re-prime on every unrelated eviction."""
    gw = _FakeGateway(running={"test-model"})
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True
    keeper.note_prefix_lost("test-other")
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1


async def test_retries_soon_when_the_prime_fails() -> None:
    r = _FakeRouter("test-model")
    r.fail = True
    keeper = _keeper(router=r, gateway=_FakeGateway())
    assert await keeper.reconcile_once() is False  # gateway down/cold → retry, never raise


async def test_a_hold_loader_error_does_not_wedge_the_keeper() -> None:
    r = _FakeRouter("test-model")

    async def boom_hold() -> Collection[str]:
        raise RuntimeError("settings read failed")

    keeper = WarmKeeper(
        gateway=cast(LocalGatewayClient, _FakeGateway()),
        registry=cast(ToolRegistry, _Registry()),
        router=cast(LlmRouter, r),
        hold_loader=boom_hold,
    )
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1  # degraded to "no hold" and primed


async def test_a_running_probe_error_is_treated_as_not_resident() -> None:
    class _BoomGateway(_FakeGateway):
        async def running(self) -> set[str]:
            raise RuntimeError("gateway unreachable")

    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=_BoomGateway())
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1  # proceeded to prime rather than raising


async def test_run_survives_a_reconcile_error_and_keeps_looping() -> None:
    class _BoomRouter:
        async def primary_local_served_model(self) -> str | None:
            raise RuntimeError("boom")

    keeper = _keeper(router=_BoomRouter(), gateway=_FakeGateway())
    task = asyncio.create_task(keeper.run())
    await asyncio.sleep(0.03)  # several ticks, each raising and being swallowed
    assert not task.done()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def test_run_primes_then_keeps_looping_until_cancelled() -> None:
    r = _FakeRouter("test-model")
    keeper = _keeper(router=r, gateway=_FakeGateway())
    task = asyncio.create_task(keeper.run())
    for _ in range(50):
        await asyncio.sleep(0.005)
        if r.converses:
            break
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert r.converses  # the boot reconcile primed the model


async def test_a_failed_preload_still_reaches_the_prime_rather_than_short_circuiting() -> None:
    """Best-effort: a preload failure must not skip the prime, so the outcome is decided by the
    same path that decided it before this reordering.

    Note what this does NOT claim. In production the usual cause — no room — fails the prime
    too, because `converse` calls the same `ensure_room`; the reconcile then returns False and
    retries, as it always did. What is pinned here is only that the keeper still ATTEMPTS the
    prime, i.e. the preload is not a new early exit."""

    class _NoRoomRouter(_FakeRouter):
        async def admit_local_load(self, served_model: str) -> None:
            raise RuntimeError("no room")

    gw = _FakeGateway(running=())
    router = _NoRoomRouter("test-model", gateway=gw)
    keeper = _keeper(gateway=gw, router=router)
    await keeper.reconcile_once()
    assert "prime" in gw.events  # the prime was reached
    assert "load" not in gw.events  # admission refused, so no load was attempted


def _kept(running: Collection[str] = ()) -> tuple[WarmKeeper, _FakeGateway, _FakeRouter]:
    gateway = _FakeGateway(running=running)
    router = _FakeRouter("test-model", gateway)
    return _keeper(router=router, gateway=gateway), gateway, router


async def test_changing_the_reasoning_effort_makes_the_keeper_re_prime() -> None:
    """The effort is in the RENDERED prompt, and so in the prefix the engine caches.

    Without it in the memo, the settled branch was unreachable-by-design: `want ==
    self._primed` stayed true across a Settings change, so the keeper never re-primed and
    every interactive turn re-prefilled the whole ~30k prefix until a restart or an
    eviction."""
    keeper, _gateway, router = _kept(running=("test-model",))
    assert await keeper.reconcile_once() is True
    primed_once = len(router.converses)
    assert primed_once == 1

    # Settled: the same identity does not re-prime, only re-checks the slot.
    assert await keeper.reconcile_once() is True
    assert len(router.converses) == primed_once

    # The owner changes agent.turn's effort in Settings. Nothing unloads the model.
    router.effort = "high"

    assert await keeper.reconcile_once() is True
    assert len(router.converses) == primed_once + 1, "a new effort is a new prefix to prime"


# ---- P4: the loop's own failure modes -----------------------------------------------------


async def test_a_loss_reported_during_a_prime_is_not_erased_by_that_prime() -> None:
    """The lost update. A cold prime is 60-200 s, and residency reporting a drop inside that
    window used to be overwritten by the prime's own completion re-asserting the memo — the
    model then sits resident, COLD, and believed primed, which is precisely the state the
    hook was added to prevent. The prime that no longer owns its generation says nothing."""
    keeper, _gateway, router = _kept(running=("test-model",))

    # Residency drops the model while the prime is in flight.
    async def converse_then_lose(*a: object, **kw: object):
        keeper.note_prefix_lost("test-model")
        return await _FakeRouter.converse(router, *a, **kw)  # type: ignore[arg-type]

    router.converse = converse_then_lose  # type: ignore[method-assign]

    assert await keeper.reconcile_once() is False, "a superseded prime has not settled"
    assert keeper._primed is None, "and it must not claim the cache it primed still holds it"


async def test_a_reported_loss_cuts_the_sleep_short() -> None:
    """The edge trigger was only half an edge: the hook fired immediately and the keeper then
    slept out the rest of its interval. Its main production caller is the end-of-turn restore,
    so it lands just after the owner sends a message — making their NEXT message, inside that
    same minute, the one that pays the prefill the hook exists to prevent."""
    keeper, _gateway, router = _kept(running=("test-model",))
    keeper._interval_ready = 30.0  # a steady interval no test should ever wait out

    task = asyncio.create_task(keeper.run())
    await asyncio.sleep(0.05)  # let it settle and enter the sleep
    primes = len(router.converses)

    keeper.note_prefix_lost("test-model")
    await asyncio.sleep(0.05)

    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert keeper._wake is not None
    # It woke: a second reconcile re-primed well inside the 30 s interval.
    assert len(router.converses) > primes


async def test_a_failing_prime_backs_off_instead_of_hammering_the_box() -> None:
    """A prime failing for a PERSISTENT reason retried at the eager cadence forever: ~17k log
    lines a day, and each attempt runs an admission that can EVICT to fit — so the keeper and
    the worker could trade the same 68 GB model back and forth every five seconds."""
    keeper, _gateway, _router = _kept()
    keeper._interval_wait = 1.0
    keeper._interval_ready = 60.0

    assert keeper._retry_delay() == 1.0  # no failures yet
    keeper._failures = 1
    assert keeper._retry_delay() == 2.0
    keeper._failures = 4
    assert keeper._retry_delay() == 16.0
    keeper._failures = 99
    assert keeper._retry_delay() == 60.0, "and never slower than the steady poll"


async def test_the_prime_generates_exactly_one_token() -> None:
    """We want the prefill in cache, not an answer: one token is all a prime pays for."""
    keeper, _gateway, router = _kept()
    assert await keeper.reconcile_once() is True
    assert router.max_tokens == [1], "a prime that generates more can never be identified"


# ---- an engine that keeps its own prompt cache (Gufo) ----------------------------------------


def _gufo_keeper(
    slots: list[dict[str, object]] | None = None,
) -> tuple[WarmKeeper, _FakeGateway, _FakeRouter]:
    served = local_catalog.GUFO_QWEN4_ID
    gateway = _FakeGateway(running={served})
    live = slots if slots is not None else [{"id": i, "is_processing": False} for i in range(4)]

    async def read(_served: str) -> list[dict[str, object]]:
        return live

    gateway.slots = read  # type: ignore[attr-defined]
    router = _FakeRouter(served, gateway)
    return _keeper(router=router, gateway=gateway), gateway, router


def _jerv(router: _FakeRouter) -> list[dict[str, Any]]:
    """The keeper's sends of jerv's own prefix (its first prime's), not the personas'."""
    first = router.converses[0]["system"]
    return [c for c in router.converses if c["system"] == first]


async def test_gufo_resends_jervs_prefix_once_the_refresh_interval_has_passed() -> None:
    """Gufo drops checkpoints as other chats fill its cache, and nothing here can see it: a
    prime sent once after a load left the next new chat re-reading the whole prompt."""
    keeper, _gateway, router = _gufo_keeper()
    assert await keeper.reconcile_once() is True  # the first prime
    assert await keeper.reconcile_once() is True  # too soon to resend
    assert len(_jerv(router)) == 1
    keeper._self_cached_at -= warm_keeper.SELF_CACHED_REPRIME_S
    assert await keeper.reconcile_once() is True
    assert len(_jerv(router)) == 2
    assert _jerv(router)[1]["tools"] == router.converses[0]["tools"]
    assert router.roles[-1] is SlotRole.INTERACTIVE
    assert await keeper.reconcile_once() is True  # the clock restarted at the resend
    assert len(_jerv(router)) == 2


async def test_gufo_never_resends_while_a_request_runs_there() -> None:
    busy: list[dict[str, object]] = [{"id": 0, "is_processing": True}]
    keeper, _gateway, router = _gufo_keeper(slots=busy)
    assert await keeper.reconcile_once() is True
    keeper._self_cached_at -= warm_keeper.SELF_CACHED_REPRIME_S
    assert await keeper.reconcile_once() is True
    assert len(_jerv(router)) == 1
    busy[0]["is_processing"] = False
    assert await keeper.reconcile_once() is True
    assert len(_jerv(router)) == 2


async def test_gufo_reads_an_unreadable_slots_as_busy() -> None:
    keeper, gateway, router = _gufo_keeper()
    assert await keeper.reconcile_once() is True

    async def broken(_served: str) -> list[dict[str, object]]:
        raise RuntimeError("gateway down")

    gateway.slots = broken  # type: ignore[attr-defined]
    keeper._self_cached_at -= warm_keeper.SELF_CACHED_REPRIME_S
    assert await keeper.reconcile_once() is True
    assert len(_jerv(router)) == 1


async def test_a_failed_gufo_resend_waits_out_the_interval() -> None:
    keeper, _gateway, router = _gufo_keeper()
    assert await keeper.reconcile_once() is True
    keeper._self_cached_at -= warm_keeper.SELF_CACHED_REPRIME_S
    router.fail = True
    assert await keeper.reconcile_once() is True  # settled: the memo still names the prime
    router.fail = False
    assert await keeper.reconcile_once() is True
    assert len(_jerv(router)) == 1


async def test_gufo_primes_every_personas_prefix_once_to_its_disk_tier(
    fresh_gufo_cache: None,
) -> None:
    """Owner, 2026-12-21: a prefix store on disk as the pooled engine had. Each persona's
    prefix is sent once per api start, one per tick and only while Gufo is idle, inside
    `gufo_cache.priming()`, so its checkpoint is the one kind written to Gufo's disk."""
    keeper, _gateway, router = _gufo_keeper()
    seen_priming: list[bool] = []
    real = router.converse

    async def watching(*a: Any, **kw: Any) -> LlmTurn:
        seen_priming.append(gufo_cache._priming.get())  # noqa: SLF001
        return await real(*a, **kw)

    router.converse = watching  # type: ignore[method-assign]
    for _ in range(len(DISK_PRIMED_PERSONAS) + 3):
        assert await keeper.reconcile_once() is True
    systems = [c["system"] for c in router.converses]
    others = [s for s in systems if s != systems[0]]
    assert others and len(others) == len(set(others))  # each persona once
    assert all(seen_priming)
    before = len(router.converses)
    assert await keeper.reconcile_once() is True
    assert len(router.converses) == before


async def test_gufo_holds_its_persona_primes_while_the_owner_is_chatting(
    fresh_gufo_cache: None,
) -> None:
    keeper, _gateway, router = _gufo_keeper()
    assert await keeper.reconcile_once() is True
    first = len(router.converses)
    for model in local_catalog.CATALOG:
        gufo_cache._owner_at[model.served_model] = time.monotonic()  # noqa: SLF001
    for _ in range(3):
        assert await keeper.reconcile_once() is True
    assert len(router.converses) == first


class _Chats:
    """`ChatRereads` with its rows and prompts given."""

    def __init__(self, *chats: RecentChat, unbuilt: Collection[str] = ()):
        self.chats = list(chats)
        self.unbuilt = unbuilt
        self.loads = 0

    async def recent(self) -> list[RecentChat]:
        self.loads += 1
        return list(self.chats)

    async def prompt(self, chat_id: str, served: str) -> ChatPrompt | None:
        if chat_id in self.unbuilt:
            return None
        return ChatPrompt(
            system="jerv", tools=[], messages=[UserMessage(text=chat_id)], effort="high"
        )


@pytest.fixture
def fresh_gufo_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_replied", "_replied_at", "_owner_at"):
        monkeypatch.setattr(gufo_cache, name, {})
    monkeypatch.setattr(gufo_cache, "_waiting_at", float("-inf"))


def _reread(router: _FakeRouter) -> list[str]:
    """The chats read again, in order: every other send is a `warmup` prime."""
    sent = [cast(list[UserMessage], c["messages"])[0].text for c in router.converses]
    return [text for text in sent if text != "warmup"]


def _rereading_keeper(*chats: RecentChat, **kw: Any) -> tuple[WarmKeeper, _FakeRouter, _Chats]:
    keeper, _gateway, router = _gufo_keeper()
    source = _Chats(*chats, **kw)
    keeper._chats = source  # type: ignore[assignment]
    return keeper, router, source


async def test_gufo_rereads_the_owners_chats_after_a_restart_the_latest_first(
    fresh_gufo_cache: None,
) -> None:
    """Owner, 2026-12-22: an update dropped a 535k-token chat, whose next message then waited
    4 min 17 s. Only chats whose checkpoints fit together are read, each once."""
    keeper, router, source = _rereading_keeper(
        RecentChat("last", "Starship", 500_000),
        RecentChat("too-big", "", 600_000),
        RecentChat("unbuilt", "", 1_000),
        RecentChat("small", "", 20_000),
        unbuilt={"unbuilt"},
    )
    for _ in range(3):
        assert await keeper.reconcile_once() is True
    assert _reread(router) == ["last", "small"]
    assert router.efforts.count("high") == 2  # the chat's own, not the task's
    assert source.loads == 1
    # The engine lost its cache again: so is everything it had read.
    keeper.note_prefix_lost(local_catalog.GUFO_QWEN4_ID)
    for _ in range(2):
        assert await keeper.reconcile_once() is True
    assert _reread(router) == ["last", "small"] * 2


async def test_a_chat_the_owner_replied_in_since_is_not_read_again(fresh_gufo_cache: None) -> None:
    keeper, router, _source = _rereading_keeper(RecentChat("a", "", 10), RecentChat("b", "", 10))
    gufo_cache.owner_replied("a")
    for _ in range(2):
        assert await keeper.reconcile_once() is True
    assert _reread(router) == ["b"]


async def test_no_chat_is_read_again_while_the_owner_is_chatting(fresh_gufo_cache: None) -> None:
    keeper, router, _source = _rereading_keeper(RecentChat("a", "", 10))
    served = local_catalog.GUFO_QWEN4_ID
    gufo_cache.owner_request(served)
    for _ in range(2):
        assert await keeper.reconcile_once() is True
    assert _reread(router) == []
    gufo_cache._owner_at[served] -= warm_keeper.REREAD_QUIET_S  # noqa: SLF001
    gufo_cache._waiting_at -= warm_keeper.REREAD_QUIET_S  # noqa: SLF001
    assert await keeper.reconcile_once() is True
    assert _reread(router) == ["a"]


@pytest.mark.parametrize("arrives", ["message", "render"])
async def test_nothing_is_read_when_the_box_is_wanted_while_a_prompt_is_built(
    fresh_gufo_cache: None, arrives: str
) -> None:
    """Building a long chat's prompt takes seconds, and until it is sent there is nothing for the
    owner's message, or a render, to stop."""
    keeper, router, source = _rereading_keeper(RecentChat("a", "", 10))
    held: set[str] = set()

    async def hold_loader() -> Collection[str]:
        return held

    keeper._hold_loader = hold_loader
    build = source.prompt

    async def slow(chat_id: str, served: str) -> ChatPrompt | None:
        if arrives == "message":
            gufo_cache.owner_waiting()
        else:
            held.add(RENDER_HOLD_NAME)
        return await build(chat_id, served)

    source.prompt = slow  # type: ignore[method-assign]
    for _ in range(3):
        assert await keeper.reconcile_once() is True
    assert len(router.converses) == 1  # jerv's own first prime: no persona's either


async def test_a_reread_stops_for_the_owner_and_is_taken_up_again(fresh_gufo_cache: None) -> None:
    keeper, router, _source = _rereading_keeper(RecentChat("a", "", 10))
    assert await keeper.reconcile_once() is True  # jerv's own prime first
    router.hold = asyncio.Event()
    tick = asyncio.create_task(keeper.reconcile_once())
    await asyncio.wait_for(router.held.wait(), 1)
    gufo_cache.owner_waiting()
    assert await asyncio.wait_for(tick, 1) is True  # the keeper itself carries on
    assert gufo_cache._reread_task is None  # noqa: SLF001
    assert len(router.converses) == 1  # and primes nothing beside the owner's turn
    router.hold = None
    assert await keeper.reconcile_once() is True
    assert _reread(router) == []  # the owner is not quiet yet
    gufo_cache._waiting_at -= warm_keeper.REREAD_QUIET_S  # noqa: SLF001
    assert await keeper.reconcile_once() is True
    assert _reread(router) == ["a"]


async def test_stopping_the_keeper_stops_its_reread(fresh_gufo_cache: None) -> None:
    keeper, router, _source = _rereading_keeper(RecentChat("a", "", 10))
    assert await keeper.reconcile_once() is True
    router.hold = asyncio.Event()
    tick = asyncio.create_task(keeper.reconcile_once())
    await asyncio.wait_for(router.held.wait(), 1)
    reread = gufo_cache._reread_task  # noqa: SLF001
    assert reread is not None
    tick.cancel()
    with pytest.raises(asyncio.CancelledError):
        await tick
    await asyncio.wait({reread}, timeout=1)
    assert reread.cancelled()


@pytest.mark.parametrize("wanted", ["message", "render"])
async def test_no_persona_is_primed_when_the_box_is_wanted(
    fresh_gufo_cache: None, wanted: str
) -> None:
    """With no chat to read again, a persona's prime still waits for the owner and for renders."""
    keeper, router, _source = _rereading_keeper()

    async def held() -> Collection[str]:
        return {RENDER_HOLD_NAME}

    if wanted == "message":
        gufo_cache.owner_waiting()
    else:
        keeper._hold_loader = held
    await keeper._prime_self_cached_prefixes(local_catalog.GUFO_QWEN4_ID, "low")
    assert router.converses == []


async def test_a_failing_reread_is_given_up_after_a_few_tries(fresh_gufo_cache: None) -> None:
    keeper, router, _source = _rereading_keeper(RecentChat("a", "", 10))
    assert await keeper.reconcile_once() is True
    router.fail = True
    for _ in range(warm_keeper.REREAD_TRIES):
        assert await keeper.reconcile_once() is True
    router.fail = False
    keeper._note_chats_lost()  # a read that takes the engine down is not tried forever either
    assert await keeper.reconcile_once() is True
    assert _reread(router) == []


# ---- jerv light's voice prefix (WATCH_APP_PLAN.md W1) ----------------------------------------


def _voice(router: _FakeRouter) -> list[tuple[dict[str, Any], object, object]]:
    """The keeper's sends of jerv light's prefix, each with its role and level."""
    return [
        (c, role, effort)
        for c, role, effort in zip(router.converses, router.roles, router.efforts, strict=False)
        if c["task"] == "agent.voice_turn"
    ]


async def test_gufo_primes_jerv_lights_prefix_as_its_spoken_turn_sends_it() -> None:
    """The watch's first answer wants its prefix cached: the keeper sends it under the voice
    task, in the voice role and at the voice level, so the bytes match a real talk's."""
    from jbrain.agent.agents import AGENTS, JERV_LIGHT_AGENT

    keeper, _gateway, router = _gufo_keeper()
    assert await keeper.reconcile_once() is True  # jerv's own first prime
    assert _voice(router) == []
    assert await keeper.reconcile_once() is True
    [(sent, role, effort)] = _voice(router)
    assert sent["system"] == AGENTS[JERV_LIGHT_AGENT].prompt
    assert sent["messages"] == [UserMessage(text="warmup")]
    assert role is SlotRole.VOICE
    assert effort == "low"
    assert await keeper.reconcile_once() is True  # too soon to send again
    assert len(_voice(router)) == 1
    keeper._voice_at -= warm_keeper.SELF_CACHED_REPRIME_S
    assert await keeper.reconcile_once() is True
    assert len(_voice(router)) == 2


async def test_jerv_lights_prefix_waits_for_a_quiet_owner_and_an_idle_engine() -> None:
    busy: list[dict[str, object]] = [{"id": 0, "is_processing": False}]
    keeper, _gateway, router = _gufo_keeper(slots=busy)
    assert await keeper.reconcile_once() is True
    gufo_cache.owner_waiting()
    assert await keeper.reconcile_once() is True
    assert _voice(router) == []
    gufo_cache._waiting_at -= warm_keeper.REREAD_QUIET_S  # noqa: SLF001
    busy[0]["is_processing"] = True
    assert await keeper.reconcile_once() is True
    assert _voice(router) == []
    busy[0]["is_processing"] = False
    assert await keeper.reconcile_once() is True
    assert len(_voice(router)) == 1


async def test_jerv_lights_prefix_is_sent_again_after_the_cache_is_lost() -> None:
    keeper, _gateway, router = _gufo_keeper()
    assert await keeper.reconcile_once() is True
    assert await keeper.reconcile_once() is True
    assert len(_voice(router)) == 1
    keeper.note_prefix_lost(local_catalog.GUFO_QWEN4_ID)
    assert await keeper.reconcile_once() is True  # jerv's prefix first
    assert await keeper.reconcile_once() is True
    assert len(_voice(router)) == 2


async def test_a_failed_voice_prime_is_tried_on_the_next_tick() -> None:
    keeper, _gateway, router = _gufo_keeper()
    assert await keeper.reconcile_once() is True
    router.fail = True
    assert await keeper.reconcile_once() is True
    router.fail = False
    assert await keeper.reconcile_once() is True
    assert len(_voice(router)) == 1


async def test_each_prime_is_recorded_under_its_prompts_name_for_the_ssd_view() -> None:
    """Gufo's disk listing names no prompt, so the owner's SSD view names each checkpoint by
    the prime that wrote it (`llm/gufo_disk.py`): the call's subject and purpose."""
    keeper, _gateway, router = _kept(running=("test-model",))
    seen: list[model_calls.About] = []
    real = router.converse

    async def converse(*a: object, **kw: object):
        seen.append(model_calls.current())
        return await real(*a, **kw)  # type: ignore[arg-type]

    router.converse = converse  # type: ignore[method-assign]
    assert await keeper.reconcile_once() is True
    assert seen and seen[0].subject == warm_keeper.JERV_PROMPT
    assert seen[0].purpose == gufo_disk.PRIME_PURPOSE
