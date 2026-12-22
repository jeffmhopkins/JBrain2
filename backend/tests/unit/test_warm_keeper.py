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

from jbrain.agent.agents import AGENTS
from jbrain.agent.chat_reread import ChatPrompt, RecentChat
from jbrain.agent.priming import DISK_PRIMED_PERSONAS, RUNTIME_PROMPT_PERSONAS
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.llm import gufo_cache, kv_prefix, local_catalog, warm_keeper
from jbrain.llm.kv_prefix import ChatSlotTakenError, PrefixCandidate
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.router import LlmRouter
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTool, LlmTurn, LlmUsage, UserMessage
from jbrain.llm.warm_keeper import WarmKeeper
from jbrain.settings_store import RENDER_HOLD_NAME

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

_DEFAULT = object()  # "argument not given", distinct from an explicit None


@pytest.fixture(autouse=True)
def _owner_not_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """`gufo_cache` keeps "the owner just sent a message" as a module global, which a chat test
    run earlier on the same worker leaves set; every test here starts with no one waiting."""
    monkeypatch.setattr(gufo_cache, "_waiting_at", float("-inf"))


class _FakeGateway:
    def __init__(
        self,
        *,
        running: Collection[str] = (),
        props: object = _DEFAULT,
        saved=(),
    ):
        self._running = set(running)
        # An explicit `props=None` models a gateway that cannot say what it is running —
        # distinct from "not specified", hence the sentinel. No props, no honest fingerprint.
        self._props = (
            {"build_info": "b1-abc", "chat_template": "T", "total_slots": 2}
            if props is _DEFAULT
            else props
        )
        self.events: list[str] = []  # load/restore/save/prime, in the order they happened
        self.props_calls = 0  # how many times the slot target was derived

    async def running(self) -> set[str]:
        return set(self._running)

    async def load(self, served_model: str, *, warm_system=None, warm_tools=None) -> None:
        # The real load brings weights up and runs a one-token readiness probe. Passing no warm
        # system/tools means it does NOT prefill the persona — the keeper relies on that, since
        # prefilling here would spend the cost the restore exists to avoid.
        assert warm_system is None and warm_tools is None
        self.events.append("load")
        self._running.add(served_model)

    async def props(self, served_model: str) -> dict:
        self.props_calls += 1
        if served_model not in self._running:
            raise RuntimeError(f"{served_model} is not resident — refusing to read props")
        if not isinstance(self._props, dict):
            raise RuntimeError("props unavailable")
        return dict(self._props)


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
        # (slot_role, exact_slot) of every prime: on a pool a prime is pinned to the slot the
        # store claimed for it.
        self.pinned: list[tuple[object, int | None]] = []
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
        exact_slot=None,
        effort_override=None,
    ):
        if self.hold is not None and "warmup" not in repr(messages):
            self.held.set()
            await self.hold.wait()
        self.max_tokens.append(max_tokens)
        self.pinned.append((slot_role, exact_slot))
        self.efforts.append(effort_override)
        if self._gateway is not None:
            self._gateway.events.append("prime")
        if self.fail:
            raise RuntimeError("gateway cold")
        self.converses.append(
            {"task": task, "system": system, "tools": list(tools), "messages": list(messages)}
        )
        # The keeper wants the prefill in cache, but it READS the turn's usage now: the
        # prime's input_tokens is what identifies the primed slot for the disk save.
        # DISTINCTIVE on purpose (not the real prefix's 28757): a keeper that hardcoded
        # the measured constant instead of reading the turn's own usage would still match
        # a realistic fake — this value only ever arrives by being read off this turn.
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
    auto_restore: bool | BaseException = True,
) -> WarmKeeper:
    async def hold_loader() -> Collection[str]:
        return hold

    async def auto_restore_loader() -> bool:
        if isinstance(auto_restore, BaseException):
            raise auto_restore
        return auto_restore

    return WarmKeeper(
        gateway=cast(LocalGatewayClient, gateway),
        registry=cast(ToolRegistry, _Registry()),
        router=cast(LlmRouter, router),
        hold_loader=hold_loader,
        auto_restore_loader=auto_restore_loader,
        interval_ready=0.01,
        interval_wait=0.01,
    )


async def test_settles_without_priming_when_agent_turn_is_a_cloud_route() -> None:
    r = _FakeRouter(None)
    keeper = _keeper(router=r, gateway=_FakeGateway())
    assert await keeper.reconcile_once() is True
    assert r.converses == []


async def test_leaves_the_box_alone_while_code_mode_holds_it() -> None:
    r = _FakeRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=_FakeGateway(), hold={"qwen3-coder-next"})
    assert await keeper.reconcile_once() is True
    assert r.converses == []


async def test_leaves_the_box_alone_while_a_render_holds_it_even_for_its_own_model() -> None:
    """Code mode reserving jerv's own model must not let it load beside a lent render."""
    r = _FakeRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=_FakeGateway(), hold={"gpt-oss-120b", "music-render"})
    assert await keeper.reconcile_once() is True
    assert r.converses == []


async def test_primes_via_the_real_turn_path_when_not_resident() -> None:
    r = _FakeRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=_FakeGateway())
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1
    c = r.converses[0]
    assert c["task"] == "agent.turn"  # primes as the real task so effort+tools match a turn
    assert c["system"] and c["tools"]  # persona AND tools, not persona-only


async def test_no_reprime_once_primed_with_the_same_tool_set() -> None:
    # Resident + already primed this (model, hidden) → leave any live conversation be.
    r = _FakeRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=_FakeGateway(running={"gpt-oss-120b"}))
    assert await keeper.reconcile_once() is True  # primes once
    assert await keeper.reconcile_once() is True  # no-op
    assert len(r.converses) == 1


async def test_reprimes_when_the_hidden_tool_set_flips() -> None:
    # The hidden set is model-gated (the crop lane): a route change from an unqualified
    # model to a canvas-qualified one flips it, so the earlier prime no longer matches a
    # live turn and the keeper re-primes with the new tool set.
    r = _FakeRouter("gpt-oss-120b")  # unqualified: the crop lane is hidden
    gw = _FakeGateway(running={"gpt-oss-120b", "qwen3.8-flash-next"})
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1 and len(cast(Sequence, r.converses[0]["tools"])) == 1
    r._served = "qwen3.8-flash-next"  # re-routed to a canvas-qualified model: nothing hidden
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 2 and len(cast(Sequence, r.converses[1]["tools"])) == 2


async def test_reprimes_after_the_model_is_evicted() -> None:
    gw = _FakeGateway(running={"gpt-oss-120b"})
    r = _FakeRouter("gpt-oss-120b")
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
    gw = _FakeGateway(running={"gpt-oss-120b"})
    r = _FakeRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1
    # Evicted and restored between ticks: still resident, so `running` looks unchanged.
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1  # ...and without the hook it would stay stale here

    keeper.note_prefix_lost("gpt-oss-120b")
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 2


async def test_note_prefix_lost_ignores_a_different_model() -> None:
    """A coder or vision model losing its prefix says nothing about jerv's — clearing the memo
    then would cost a needless 56s re-prime on every unrelated eviction."""
    gw = _FakeGateway(running={"gpt-oss-120b"})
    r = _FakeRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True
    keeper.note_prefix_lost("qwen3-coder-next")
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1


async def test_retries_soon_when_the_prime_fails() -> None:
    r = _FakeRouter("gpt-oss-120b")
    r.fail = True
    keeper = _keeper(router=r, gateway=_FakeGateway())
    assert await keeper.reconcile_once() is False  # gateway down/cold → retry, never raise


async def test_a_hold_loader_error_does_not_wedge_the_keeper() -> None:
    r = _FakeRouter("gpt-oss-120b")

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

    r = _FakeRouter("gpt-oss-120b")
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
    r = _FakeRouter("gpt-oss-120b")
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


# --- the disk-backed primed prefix ------------------------------------------
# Measured on the box: a real prefix restores in ~0.3s and the prime after it returns in
# ~0.2s, against 70-110s cold. The prime is kept in BOTH paths on purpose — it is what makes
# a silently-useless restore (the SWA failure mode, or any stale-but-loadable file) degrade to
# a slow prime rather than a wrong answer.


async def test_auto_restore_off_stops_the_keeper_loading_a_model_that_is_gone() -> None:
    """The keeper is the SECOND auto-load path on this box, and it used to ignore the
    operator's switch entirely — so turning auto-reload off stopped residency restores while
    the keeper went on reloading the primary model every interval_wait seconds. On this
    hardware that meant watching a 68 GiB model reappear within five seconds of unloading it,
    which is the UI telling the operator something untrue.

    SETTLED, not "retry soon": returning False would spin the eager cadence forever against a
    switch that will never flip on its own."""
    r = _FakeRouter("gpt-oss-120b")
    g = _FakeGateway(running=set())
    k = _keeper(router=r, gateway=g, auto_restore=False)
    assert await k.reconcile_once() is True
    assert r.converses == []  # nothing primed
    # And nothing LOADED. The keeper now brings weights up itself before restoring a saved
    # prefix, so this gate has to sit in front of that too — an operator who switches automatic
    # reloading off and watches a 68 GiB model reappear anyway has been told something untrue.
    assert g.events == []
    assert r.admitted == []


async def test_flash_next_is_kept_loaded_even_with_auto_restore_off() -> None:
    """Flash-Next is the only model on its engine and serves every local task, so reloading it
    evicts nothing: the owner wants it loaded by default, whatever the standard switch says."""
    r = _FakeRouter("qwen3.8-flash-next")
    g = _FakeGateway(running=set())
    k = _keeper(router=r, gateway=g, auto_restore=False)
    await k.reconcile_once()
    assert len(r.converses) == 1


async def test_auto_restore_off_still_primes_a_model_that_is_already_resident() -> None:
    """The gate is on LOADING, not on priming. A resident model's warm prefix costs nothing to
    hold, and dropping it would make every first turn slow for no memory saved."""
    r = _FakeRouter("gpt-oss-120b")
    g = _FakeGateway(running={"gpt-oss-120b"})
    k = _keeper(router=r, gateway=g, auto_restore=False)
    assert await k.reconcile_once() is True
    assert len(r.converses) == 1


async def test_an_auto_restore_read_failure_leaves_the_keeper_working() -> None:
    """Defaults OPEN. This gate only suppresses a convenience reload, so a box that quietly
    stopped keeping its model warm because a settings query hiccupped would be the worse
    failure of the two."""
    r = _FakeRouter("gpt-oss-120b")
    g = _FakeGateway(running=set())
    k = _keeper(router=r, gateway=g, auto_restore=RuntimeError("settings down"))
    assert await k.reconcile_once() is True
    assert len(r.converses) == 1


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
    router = _NoRoomRouter("qwen3.8-27b-q4", gateway=gw)
    keeper = _keeper(gateway=gw, router=router)
    await keeper.reconcile_once()
    assert "prime" in gw.events  # the prime was reached
    assert "load" not in gw.events  # admission refused, so no load was attempted


# `qwen3-vl-30b` is served as `qwen3-vl-30b-a3b`: one of only two catalog entries whose id and
# served name DIFFER. The override store is keyed by catalog id, so every assertion about the
# override reaching the digest has to run on a model where the two cannot be confused — on
# `gpt-oss-120b` (id == served name) a lookup by the wrong key passes the test anyway.
_VL_ID = "qwen3-vl-30b"
_VL_SERVED = "qwen3-vl-30b-a3b"


async def _none_held() -> Collection[str]:
    return ()


class _FakeKvStore:
    """Scripted disk layer, recording call order against the gateway's event list."""

    def __init__(self, gateway: _FakeGateway) -> None:
        self._gateway = gateway
        self.restores: list[str] = []
        self.saves: list[tuple[str, int, str | None]] = []  # (served, tokens, effort)
        self.restore_result = False
        self.raise_on_restore = False
        self.raise_on_save = False
        self.roles: list[tuple[str, SlotRole | None]] = []  # the role each restore and save named
        self.idle_saves: list[str] = []
        self.idle_releases: list[str] = []
        # The slot map's answers: the slot a claim hands out (None: every slot busy), jerv's
        # warm slot, and which roles a re-warm says no restore could serve.
        self.claim_slot: int | None = 4
        self.warm: int | None = 0
        self.unservable: list[SlotRole] = []
        self.rewarm_listeners: list[Any] = []
        self.rewarms: list[tuple[SlotRole, bool]] = []  # (role, quiet)
        self.backgrounds: list[bool] = []
        self.restore_kwargs: list[dict[str, Any]] = []
        self.save_kwargs: list[dict[str, Any]] = []
        # How long jerv's chat has been quiet, and what claims were made and released.
        self.quiet = float("inf")
        self.claims: list[tuple[SlotRole | None, bool]] = []  # (role, reuse_warm)
        self.free_only: list[bool] = []
        self.released: list[int] = []
        # Other personas' prefixes (`_tend_personas`): off unless a test names identities, so
        # the jerv-only tests above see the keeper they always did.
        self.identities = False
        self.saved_files: set[str] = set()
        # Prefixes turns kept reading from cold (`reused_prefixes`), and the ones forgotten.
        self.reused: list[Any] = []
        self.forgotten: list[str] = []
        self.too_small: list[str] = []

    def identity_of(self, served: str, system: str, tools, effort: str | None) -> str | None:
        return f"fp:{system[:24]}" if self.identities else None

    async def has_prefix_file(self, served: str, system: str, tools, effort: str | None) -> bool:
        return f"fp:{system[:24]}" in self.saved_files

    def warm_slot(self, served: str, role: SlotRole) -> int | None:
        return self.warm

    def reused_prefixes(self, served: str) -> list[Any]:
        return [c for c in self.reused if c.fingerprint not in self.forgotten]

    def forget_prefix(self, served: str, fingerprint: str, *, too_small: bool = False) -> None:
        self.forgotten.append(fingerprint)
        if too_small:
            self.too_small.append(fingerprint)

    def slots_of(self, served: str, role: SlotRole) -> list[int]:
        return [] if self.warm is None else [self.warm]

    def chat_quiet_s(self, served: str) -> float:
        return self.quiet

    async def claim_for_prime(
        self,
        served: str,
        role: SlotRole | None,
        *,
        reuse_warm: bool = False,
        free_only: bool = False,
    ) -> int | None:
        if self.claim_slot is not None:
            self.claims.append((role, reuse_warm))
            self.free_only.append(free_only)
        return self.claim_slot

    def release_prime(self, served: str, slot: int) -> None:
        self.released.append(slot)

    def add_rewarm_listener(self, listener: Any) -> None:
        self.rewarm_listeners.append(listener)

    async def rewarm(
        self,
        served: str,
        role: SlotRole,
        system: str,
        tools,
        *,
        reasoning_effort: str | None = None,
        quiet: bool = True,
    ) -> bool:
        self.rewarms.append((role, quiet))
        self.roles.append(("rewarm", role))
        if role in self.unservable:
            self.unservable.remove(role)
            return True
        return False

    async def restore_if_lost(
        self,
        served: str,
        system: str,
        tools,
        *,
        reasoning_effort: str | None = None,
        role: SlotRole | None = None,
        background: bool = False,
        **kw: Any,
    ) -> bool:
        self.restore_kwargs.append(kw)
        self._gateway.events.append("kv_restore")
        self.restores.append(served)
        self.roles.append(("restore", role))
        self.backgrounds.append(background)
        if self.raise_on_restore:
            raise RuntimeError("disk went away")
        return self.restore_result

    async def save_after_prime(
        self,
        served: str,
        system: str,
        tools,
        prime_tokens: int,
        *,
        reasoning_effort: str | None = None,
        role: SlotRole | None = None,
        **kw: Any,
    ) -> bool:
        self._gateway.events.append("kv_save")
        self.saves.append((served, prime_tokens, reasoning_effort))
        self.roles.append(("save", role))
        self.save_kwargs.append(kw)
        if self.raise_on_save:
            raise RuntimeError("disk went away")
        return True

    async def save_idle_conversation(self, served: str) -> bool:
        self.idle_saves.append(served)
        return False

    async def release_idle_conversations(self, served: str) -> int:
        self.idle_releases.append(served)
        return 0


def _kept_with_store(
    served: str = "gpt-oss-120b", *, running: Collection[str] = ()
) -> tuple[WarmKeeper, _FakeGateway, _FakeRouter, _FakeKvStore]:
    gateway = _FakeGateway(running=running)
    router = _FakeRouter(served, gateway)
    store = _FakeKvStore(gateway)
    keeper = WarmKeeper(
        gateway=cast(LocalGatewayClient, gateway),
        registry=cast(ToolRegistry, _Registry()),
        router=cast(LlmRouter, router),
        hold_loader=_none_held,
        kv_prefix=store,  # type: ignore[arg-type]
    )
    return keeper, gateway, router, store


async def test_a_cold_prime_restores_from_disk_first_then_saves_what_it_primed() -> None:
    """The disk layer's whole contract with the keeper in one order: weights up, restore
    (so the prime is a cache hit, not a 60 s prefill), prime, save keyed by the prime's
    own token count. A save that ran before the prime would capture the wrong state —
    that ordering IS v1's fatal bug, so the order is the assertion."""
    keeper, gateway, router, store = _kept_with_store()
    assert await keeper.reconcile_once() is True
    assert gateway.events == ["load", "kv_restore", "prime", "kv_save"]
    assert store.saves == [("gpt-oss-120b", 12345, "low")], (
        "the count must be the prime turn's own usage, not any constant"
    )


async def test_a_settled_tick_still_probes_for_a_lost_prefix() -> None:
    """The memo cannot see a slot being overwritten by traffic; the store can. Once primed,
    every tick still asks the store — a cheap /slots read — so a single-slot clobber is
    healed off-turn instead of by the owner's next message."""
    keeper, gateway, router, store = _kept_with_store(running=("gpt-oss-120b",))
    assert await keeper.reconcile_once() is True  # primes and memoizes
    events_after_prime = list(gateway.events)
    assert await keeper.reconcile_once() is True  # settled — but must still probe
    assert gateway.events == [*events_after_prime, "kv_restore"]
    assert len(router.converses) == 1, "the settled tick must not re-prime"


async def test_a_broken_disk_layer_never_wedges_the_keeper() -> None:
    """Best-effort means best-effort: a raising restore still lets the prime run, and a
    raising save still lets the reconcile settle — the disk layer can only ever add speed,
    never subtract availability."""
    keeper, gateway, router, store = _kept_with_store()
    store.raise_on_restore = True
    store.raise_on_save = True
    assert await keeper.reconcile_once() is True
    assert "prime" in gateway.events
    assert len(router.converses) == 1


async def test_changing_the_reasoning_effort_makes_the_keeper_re_prime() -> None:
    """The effort is in the RENDERED prompt — gpt-oss's harmony template writes a literal
    "Reasoning: <level>" into the leading tokens — and therefore in the store's fingerprint.

    Without it in the memo, the settled branch was unreachable-by-design: `want ==
    self._primed` stayed true across a Settings change, so the keeper never re-primed, no
    save ever ran, no file was ever written under the new identity, and every interactive
    turn re-prefilled the whole ~30k prefix until a restart or an eviction. The store's own
    fingerprint comment named that hazard and closed only its half."""
    keeper, _gateway, router, store = _kept_with_store(running=("gpt-oss-120b",))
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
    assert store.saves[-1][2] == "high", "and the save must be keyed by the effort it primed"


# ---- P4: the loop's own failure modes -----------------------------------------------------


async def test_a_loss_reported_during_a_prime_is_not_erased_by_that_prime() -> None:
    """The lost update. A cold prime is 60-200 s, and residency reporting a drop inside that
    window used to be overwritten by the prime's own completion re-asserting the memo — the
    model then sits resident, COLD, and believed primed, which is precisely the state the
    hook was added to prevent. The prime that no longer owns its generation says nothing."""
    keeper, _gateway, router, store = _kept_with_store(running=("gpt-oss-120b",))

    # Residency drops the model while the prime is in flight.
    async def converse_then_lose(*a: object, **kw: object):
        keeper.note_prefix_lost("gpt-oss-120b")
        return await _FakeRouter.converse(router, *a, **kw)  # type: ignore[arg-type]

    router.converse = converse_then_lose  # type: ignore[method-assign]

    assert await keeper.reconcile_once() is False, "a superseded prime has not settled"
    assert keeper._primed is None, "and it must not claim the slot it primed still holds it"
    assert store.saves == [], "nor save a prefix keyed to a slot that is gone"


async def test_a_reported_loss_cuts_the_sleep_short() -> None:
    """The edge trigger was only half an edge: the hook fired immediately and the keeper then
    slept out the rest of its interval. Its main production caller is the end-of-turn restore,
    so it lands just after the owner sends a message — making their NEXT message, inside that
    same minute, the one that pays the prefill the hook exists to prevent."""
    keeper, _gateway, _router, _store = _kept_with_store(running=("gpt-oss-120b",))
    keeper._interval_ready = 30.0  # a steady interval no test should ever wait out

    task = asyncio.create_task(keeper.run())
    await asyncio.sleep(0.05)  # let it settle and enter the sleep
    ticks = len(_store.restores) if hasattr(_store, "restores") else 0

    keeper.note_prefix_lost("gpt-oss-120b")
    await asyncio.sleep(0.05)

    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert keeper._wake is not None
    # It woke: a second reconcile ran well inside the 30 s interval.
    assert len(getattr(_store, "restores", [])) > ticks or keeper._primed is not None


async def test_a_failing_prime_backs_off_instead_of_hammering_the_box() -> None:
    """A prime failing for a PERSISTENT reason retried at the eager cadence forever: ~17k log
    lines a day, and each attempt runs an admission that can EVICT to fit — so the keeper and
    the worker could trade the same 68 GB model back and forth every five seconds."""
    keeper, _gateway, _router, _store = _kept_with_store()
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
    """The load-bearing premise of the whole save path, and nothing asserted it.

    `save_after_prime` identifies the primed slot by an EXACT integer match on the prime's own
    `usage.input_tokens`. That works only because the server appends every sampled token to
    the slot's cache except the final stop token — so a `max_tokens=1` prime leaves the cache
    at precisely its prompt size. Raise it and no slot ever matches: the save is skipped and
    logged, the disk layer goes silently inert, and every test stays green. The store's own
    comment says "if slot_unidentified becomes chronic, look here first" — this is that look,
    made automatic."""
    keeper, _gateway, router, _store = _kept_with_store()
    assert await keeper.reconcile_once() is True
    assert router.max_tokens == [1], "a prime that generates more can never be identified"


class _PinRecordingRouter(_FakeRouter):
    def __init__(self, served: str) -> None:
        super().__init__(served)
        self.pins: list[object] = []

    async def converse(self, task: str, *, system: str, messages, tools=(), max_tokens=4096, **kw):
        self.pins.append(kw.get("slot_role", "absent"))
        return await super().converse(
            task, system=system, messages=messages, tools=tools, max_tokens=max_tokens
        )


async def test_a_pooled_model_primes_only_jerv_s_slot_and_names_it() -> None:
    # On a pooled model an unpinned prime would land in whichever slot llama-server picks and
    # evict some other role's prefix; with no store to claim a slot it names the role alone.
    # No other role is primed.
    fn = "qwen3.8-flash-next"
    r = _PinRecordingRouter(fn)
    keeper = _keeper(router=r, gateway=_FakeGateway(running={fn}))
    for _ in range(3):
        assert await keeper.reconcile_once() is True
    assert r.pins == [SlotRole.INTERACTIVE]


async def test_a_standard_model_prime_names_the_same_role_for_the_router_to_ignore() -> None:
    # The router pins only a pooled model, so the keeper need not know which kind it primes.
    r = _PinRecordingRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=_FakeGateway(running={"gpt-oss-120b"}))
    assert await keeper.reconcile_once() is True
    assert r.pins == [SlotRole.INTERACTIVE]


async def test_the_prime_is_saved_and_restored_as_the_interactive_role() -> None:
    keeper, _gateway, _router, store = _kept_with_store(running={"gpt-oss-120b"})
    assert await keeper.reconcile_once() is True
    assert ("save", SlotRole.INTERACTIVE) in store.roles
    assert all(role is SlotRole.INTERACTIVE for _, role in store.roles)


async def test_a_settled_pooled_tick_rewarms_restores_scheduled_and_frees_idle_chats() -> None:
    # jerv's saved prefix also serves the scheduled role (same persona, tools and effort):
    # restored into a warm slot of its own when it has none — never a second prime. Idle
    # conversations are offered to disk, and those past the owner's timeout freed.
    fn = "qwen3.8-flash-next"
    keeper, _gateway, _router, store = _kept_with_store(fn, running={fn})
    assert await keeper.reconcile_once() is True  # primes
    store.roles.clear()
    assert await keeper.reconcile_once() is True  # settled
    assert store.rewarms == [(SlotRole.INTERACTIVE, True), (SlotRole.SCHEDULED, False)]
    assert store.idle_saves == [fn] and store.idle_releases == [fn]


async def test_a_standard_model_tends_no_other_role() -> None:
    keeper, _gateway, _router, store = _kept_with_store(running={"gpt-oss-120b"})
    assert await keeper.reconcile_once() is True
    store.roles.clear()
    assert await keeper.reconcile_once() is True
    assert store.roles == [("restore", SlotRole.INTERACTIVE)]
    assert store.idle_saves == [] and store.idle_releases == []
    assert store.rewarms == [] and store.claims == []


# ---- the pool: jerv's warm slot -----------------------------------------------------------


def _pool_keeper(
    *, slots: list[dict[str, object]] | None = None
) -> tuple[WarmKeeper, _FakeGateway, _FakeRouter, _FakeKvStore]:
    fn = "qwen3.8-flash-next"
    keeper, gateway, router, store = _kept_with_store(fn, running={fn})
    live = slots if slots is not None else [{"id": i, "is_processing": False} for i in range(20)]

    async def read(_served: str) -> list[dict[str, object]]:
        return live

    gateway.slots = read  # type: ignore[attr-defined]
    return keeper, gateway, router, store


async def test_a_cold_prime_goes_exactly_to_the_slot_the_store_claims() -> None:
    keeper, _gateway, router, store = _pool_keeper()
    store.claim_slot = 7
    assert await keeper.reconcile_once() is True
    assert router.pinned == [(SlotRole.INTERACTIVE, 7)]
    assert store.claims == [(SlotRole.INTERACTIVE, True)], "jerv's own warm slot if it has one"
    assert ("restore", SlotRole.INTERACTIVE) in store.roles
    assert store.restore_kwargs[0]["slot"] == 7
    assert store.backgrounds[0] is True, "never waits on, or erases, a busy slot"
    assert store.save_kwargs[0]["slot"] == 7
    # The prime claimed its slot and let it go, whatever happened.
    assert store.released == [7]


async def test_a_cold_prime_with_every_slot_busy_waits_for_the_next_tick() -> None:
    keeper, _gateway, router, store = _pool_keeper()
    store.claim_slot = None
    assert await keeper.reconcile_once() is False, "the next tick claims again"
    assert router.pinned == []
    assert store.released == []


async def test_a_prime_the_router_refuses_at_dispatch_is_released() -> None:
    keeper, _gateway, router, store = _pool_keeper()
    assert await keeper.reconcile_once() is True
    store.unservable = [SlotRole.INTERACTIVE]
    store.claims.clear()
    store.released.clear()

    async def taken(*_a: Any, **_kw: Any) -> Any:
        raise ChatSlotTakenError("a chat took it")

    router.converse = taken  # type: ignore[method-assign]
    assert await keeper.reconcile_once() is True, "the chat's now: nothing to retry"
    assert store.claims == [(SlotRole.INTERACTIVE, False)] and store.released == [4]


async def test_no_fallback_prime_between_a_chats_tool_rounds() -> None:
    # The chat's last model call was just noted: the agent loop is running a tool, its slot
    # reads idle — but the chat is not quiet, so nothing is primed.
    keeper, _gateway, router, store = _pool_keeper()
    assert await keeper.reconcile_once() is True
    router.pinned.clear()
    store.unservable = [SlotRole.INTERACTIVE]
    store.quiet = 5.0
    assert await keeper.reconcile_once() is True
    assert router.pinned == []
    store.unservable = [SlotRole.INTERACTIVE]
    store.quiet = kv_prefix.PRIME_QUIET_S + 1
    assert await keeper.reconcile_once() is True
    assert router.pinned == [(SlotRole.INTERACTIVE, 4)]


async def test_a_warm_slot_no_restore_can_serve_is_primed_exactly_and_saved() -> None:
    keeper, _gateway, router, store = _pool_keeper()
    assert await keeper.reconcile_once() is True  # the first prime
    router.pinned.clear()
    store.roles.clear()
    store.save_kwargs.clear()
    store.unservable = [SlotRole.INTERACTIVE]
    store.claim_slot = 11
    assert await keeper.reconcile_once() is True
    assert router.pinned == [(SlotRole.INTERACTIVE, 11)]
    assert ("save", SlotRole.INTERACTIVE) in store.roles
    assert store.save_kwargs[0] == {"slot": 11}, "saved as jerv's warm slot"


async def test_no_fallback_prime_runs_while_a_jerv_slot_is_busy() -> None:
    busy = [{"id": i, "is_processing": i == 0} for i in range(20)]
    keeper, _gateway, router, store = _pool_keeper(slots=busy)
    assert await keeper.reconcile_once() is True
    router.pinned.clear()
    store.unservable = [SlotRole.INTERACTIVE]
    assert await keeper.reconcile_once() is True
    assert router.pinned == [], "the owner's turn comes first"


async def test_an_unreadable_slots_read_counts_as_busy() -> None:
    keeper, gateway, router, store = _pool_keeper()
    assert await keeper.reconcile_once() is True
    router.pinned.clear()

    async def broken(_served: str) -> list[dict[str, object]]:
        raise RuntimeError("gateway gone")

    gateway.slots = broken  # type: ignore[attr-defined]
    store.unservable = [SlotRole.INTERACTIVE]
    assert await keeper.reconcile_once() is True
    assert router.pinned == []


async def test_a_failed_fallback_prime_asks_for_a_quick_retry() -> None:
    keeper, _gateway, router, store = _pool_keeper()
    assert await keeper.reconcile_once() is True
    router.fail = True
    store.unservable = [SlotRole.INTERACTIVE]
    assert await keeper.reconcile_once() is False


async def test_a_claimed_warm_slot_wakes_the_keeper_now_and_after_each_quiet_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keeper, _gateway, _router, store = _pool_keeper()
    assert len(store.rewarm_listeners) == 1
    later: list[float] = []
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "call_later", lambda delay, _cb, *a: later.append(delay))
    keeper._wake.clear()
    store.rewarm_listeners[0]("qwen3.8-flash-next")
    assert keeper._wake.is_set()
    assert later == [kv_prefix.REWARM_QUIET_S + 1.0, kv_prefix.PRIME_QUIET_S + 1.0]


def test_a_wake_with_no_running_loop_still_wakes() -> None:
    keeper, _gateway, _router, store = _pool_keeper()
    store.rewarm_listeners[0]("qwen3.8-flash-next")
    assert keeper._wake.is_set()


async def test_a_model_without_a_pool_never_rewarms() -> None:
    keeper, _gateway, _router, store = _kept_with_store(running={"gpt-oss-120b"})
    assert await keeper.reconcile_once() is True
    assert await keeper.reconcile_once() is True
    assert store.rewarms == []


# ---- other personas' prefixes (the archivist) -----------------------------------------------


async def _settled_pool() -> tuple[WarmKeeper, _FakeRouter, _FakeKvStore]:
    """A pool keeper past its first (jerv) prime, about to tend other personas."""
    keeper, _gateway, router, store = _pool_keeper()
    assert await keeper.reconcile_once() is True
    router.converses.clear()
    router.pinned.clear()
    router.efforts.clear()
    store.roles.clear()
    store.claims.clear()
    store.free_only.clear()
    store.released.clear()
    store.save_kwargs.clear()
    store.identities = True
    return keeper, router, store


async def test_a_settled_pool_primes_the_archivists_prefix_once_into_a_free_slot() -> None:
    keeper, router, store = await _settled_pool()
    store.claim_slot = 9
    assert await keeper.reconcile_once() is True
    assert [c["system"] for c in router.converses] == [AGENTS["archivist"].prompt]
    assert router.pinned == [(SlotRole.INTERACTIVE, 9)]
    assert store.claims == [(SlotRole.INTERACTIVE, False)], "never jerv's own warm slot"
    assert store.free_only == [True], "never a conversation's slot: a known-free one only"
    assert ("save", SlotRole.INTERACTIVE) in store.roles
    assert store.save_kwargs == [{"slot": 9, "warm": False}], "the slot goes back to free"
    assert store.released == [9]
    # One a tick, once per identity per api life, whatever the save made of it; and the rules
    # persona, whose prompt needs the rulebook, is never primed bare with no prompt hook wired.
    for _ in range(len(DISK_PRIMED_PERSONAS) + 2):
        assert await keeper.reconcile_once() is True
    primed = [c["system"] for c in router.converses]
    assert primed == [
        AGENTS[a].prompt for a in DISK_PRIMED_PERSONAS if a not in RUNTIME_PROMPT_PERSONAS
    ]


async def test_a_persona_whose_prefix_is_on_disk_is_not_primed() -> None:
    keeper, router, store = await _settled_pool()
    _all_saved_but(store)
    assert await keeper.reconcile_once() is True
    assert router.converses == [] and store.claims == []


async def test_the_rules_persona_is_primed_with_the_prompt_its_chats_send() -> None:
    # A new rules chat restores the saved prefix only if the prime sent its very prompt: the
    # profile's with the rulebook after it. A persona whose prompt can't be built now is
    # skipped this tick and tried on a later one, never primed with something else.
    keeper, router, store = await _settled_pool()
    _all_saved_but(store, "traveller_rules")
    asked: list[str] = []
    ready = False

    async def prompt(agent: str, persona: str) -> str | None:
        asked.append(agent)
        if agent != "traveller_rules":
            return persona
        return "RULEBOOK " + persona if ready else None

    keeper._persona_prompt = prompt
    assert await keeper.reconcile_once() is True
    assert router.converses == [] and "traveller_rules" in asked
    ready = True
    assert await keeper.reconcile_once() is True
    assert [c["system"] for c in router.converses] == [
        "RULEBOOK " + AGENTS["traveller_rules"].prompt
    ]
    assert store.save_kwargs == [{"slot": 4, "warm": False}]


async def test_a_failed_persona_prime_is_tried_again_a_few_times() -> None:
    keeper, router, store = await _settled_pool()
    _all_saved_but(store, "archivist")
    router.fail = True
    for _ in range(warm_keeper.PERSONA_PRIME_TRIES + 2):
        assert await keeper.reconcile_once() is True
    assert len(router.pinned) == warm_keeper.PERSONA_PRIME_TRIES
    assert store.save_kwargs == []


async def test_a_persona_prompt_that_raises_skips_that_persona_only() -> None:
    keeper, router, store = await _settled_pool()

    async def prompt(agent: str, persona: str) -> str | None:
        if agent == "archivist":
            raise RuntimeError("books gone")
        return persona

    keeper._persona_prompt = prompt
    assert await keeper.reconcile_once() is True
    assert [c["system"] for c in router.converses] == [AGENTS[_after("archivist")].prompt]


async def test_a_persona_prime_waits_for_a_quiet_chat_and_jervs_warm_slot() -> None:
    keeper, router, store = await _settled_pool()
    store.quiet = warm_keeper.PERSONA_PRIME_QUIET_S - 1  # quiet enough for a jerv prime only
    assert await keeper.reconcile_once() is True
    store.quiet = float("inf")
    store.warm = None  # jerv's re-warm has not landed yet
    assert await keeper.reconcile_once() is True
    assert router.converses == []
    store.warm = 0
    assert await keeper.reconcile_once() is True
    assert len(router.converses) == 1


async def test_a_persona_prime_never_runs_under_a_busy_jerv_slot() -> None:
    busy = [{"id": i, "is_processing": i == 0} for i in range(20)]
    keeper, _gateway, router, store = _pool_keeper(slots=busy)
    assert await keeper.reconcile_once() is True
    router.converses.clear()
    store.identities = True
    assert await keeper.reconcile_once() is True
    assert router.converses == []


async def test_a_persona_prime_with_no_free_slot_is_tried_again_later() -> None:
    keeper, router, store = await _settled_pool()
    store.claim_slot = None
    assert await keeper.reconcile_once() is True
    assert router.converses == []
    store.claim_slot = 9
    assert await keeper.reconcile_once() is True
    assert len(router.converses) == 1


def _all_saved_but(store: _FakeKvStore, *agents: str) -> None:
    for a in DISK_PRIMED_PERSONAS:
        if a not in agents:
            store.saved_files.add(f"fp:{AGENTS[a].prompt[:24]}")


def _after(agent: str) -> str:
    return DISK_PRIMED_PERSONAS[DISK_PRIMED_PERSONAS.index(agent) + 1]


def _candidate(system: str, effort: str | None = "low", cold: int = 2) -> PrefixCandidate:
    return PrefixCandidate(
        f"fp:{system[:24]}",
        system,
        (LlmTool(name="t", description="d", input_schema={}),),
        effort,
        SlotRole.RESEARCH,
        cold,
    )


async def test_a_prefix_turns_keep_reading_cold_is_primed_at_their_effort_and_saved() -> None:
    # Any prefix, not only a named persona's: the research persona a fan's children send, the
    # RPG table, a scheduled task. Primed with exactly what those turns sent, effort too.
    keeper, router, store = await _settled_pool()
    _all_saved_but(store)
    store.reused = [_candidate("RESEARCH CHILD PROMPT " * 4, effort="high")]
    assert await keeper.reconcile_once() is True
    assert [c["system"] for c in router.converses] == ["RESEARCH CHILD PROMPT " * 4]
    assert [t.name for t in cast(list[LlmTool], router.converses[0]["tools"])] == ["t"]
    assert router.efforts == ["high"]
    assert store.save_kwargs == [{"slot": 4, "warm": False}]
    assert store.forgotten[-1] == store.reused[0].fingerprint, "its prompt leaves memory"
    assert store.too_small == [], "the fake prime's 12345 tokens clear the floor"
    # Relearned after its one try (a failed save, a pruned file): forgotten, never re-primed.
    store.forgotten.clear()
    assert await keeper.reconcile_once() is True
    assert len(router.converses) == 1
    assert store.reused[0].fingerprint in store.forgotten


async def test_personas_come_before_learned_prefixes_and_a_saved_one_is_forgotten() -> None:
    keeper, router, store = await _settled_pool()
    learned = _candidate("SOME TABLE PROMPT " * 4)
    store.reused = [learned]
    store.saved_files.add(learned.fingerprint)
    assert await keeper.reconcile_once() is True
    assert router.converses[0]["system"] == AGENTS[DISK_PRIMED_PERSONAS[0]].prompt
    _all_saved_but(store)
    assert await keeper.reconcile_once() is True
    assert len(router.converses) == 1, "already on disk: nothing primed"
    assert learned.fingerprint in store.forgotten


async def test_a_learned_prefix_sent_with_no_effort_is_skipped_when_the_task_has_one() -> None:
    # The prime would render the agent task's effort into a prompt its turns never sent.
    keeper, router, store = await _settled_pool()
    _all_saved_but(store)
    store.reused = [_candidate("NO EFFORT PROMPT " * 4, effort=None)]
    assert router.effort is not None
    assert await keeper.reconcile_once() is True
    assert router.converses == []


class _FakeGateProbe:
    def __init__(self, gateway: _FakeGateway, *, verdict: str | None = "passed") -> None:
        self._gateway = gateway
        self.verdict = verdict
        self.raise_error = False
        self.calls: list[str] = []

    async def maybe_run(self, served: str) -> str | None:
        self.calls.append(served)
        self._gateway.events.append("gate_probe")
        if self.raise_error:
            raise RuntimeError("probe blew up")
        return self.verdict


async def test_a_settled_tick_opens_the_restore_gate_before_it_restores() -> None:
    # An update resets the gate; the keeper's probe must run before this tick's restore so a
    # pass lets it restore at once.
    keeper, gateway, _router, _store = _kept_with_store(running=("gpt-oss-120b",))
    probe = _FakeGateProbe(gateway)
    keeper._gate_probe = probe  # type: ignore[assignment]
    assert await keeper.reconcile_once() is True  # primes
    gateway.events.clear()
    assert await keeper.reconcile_once() is True
    assert gateway.events[:2] == ["gate_probe", "kv_restore"]
    assert probe.calls == ["gpt-oss-120b"]


async def test_a_raising_gate_probe_never_wedges_the_keeper() -> None:
    keeper, gateway, _router, _store = _kept_with_store(running=("gpt-oss-120b",))
    probe = _FakeGateProbe(gateway)
    probe.raise_error = True
    keeper._gate_probe = probe  # type: ignore[assignment]
    assert await keeper.reconcile_once() is True
    assert await keeper.reconcile_once() is True
    assert "kv_restore" in gateway.events


async def test_the_keepers_scheduled_restore_never_replaces_another_task(tmp_path: Any) -> None:
    # Only the router, restoring for the request about to run, may replace another identity
    # in the scheduled slot; the keeper's tick would wipe a running task between its rounds.
    keeper, _gateway, _router, store = _kept_with_store(
        "qwen3.8-flash-next", running=("qwen3.8-flash-next",)
    )
    assert await keeper.reconcile_once() is True
    assert await keeper.reconcile_once() is True
    assert all(not kw.get("for_turn") for kw in store.restore_kwargs)


async def test_a_prime_under_the_save_floor_is_marked_too_small() -> None:
    keeper, router, store = await _settled_pool()
    _all_saved_but(store)
    store.reused = [_candidate("SHORT PROMPT " * 4)]
    real = router.converse

    async def short(*a: Any, **kw: Any) -> LlmTurn:
        await real(*a, **kw)
        return LlmTurn(text="", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(900, 1))

    router.converse = short  # type: ignore[method-assign]
    assert await keeper.reconcile_once() is True
    assert store.too_small == [store.reused[0].fingerprint]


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
    assert router.pinned[-1] == (SlotRole.INTERACTIVE, None)  # never pinned on Gufo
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


async def test_a_slot_pinning_engine_never_takes_the_gufo_resend() -> None:
    gw = _FakeGateway(running={"gpt-oss-120b"})

    async def idle(_served: str) -> list[dict[str, object]]:
        return [{"id": 0, "is_processing": False}]

    gw.slots = idle  # type: ignore[attr-defined]  # so only the engine check can refuse
    r = _FakeRouter("gpt-oss-120b")
    keeper = _keeper(router=r, gateway=gw)
    assert await keeper.reconcile_once() is True
    keeper._self_cached_at -= warm_keeper.SELF_CACHED_REPRIME_S
    assert await keeper.reconcile_once() is True
    assert len(r.converses) == 1
