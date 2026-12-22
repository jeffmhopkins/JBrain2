"""The pool guard: what it projects from `/slots`, which slots it frees and in what order,
when it waits, and how it degrades (a stale layout, an unreadable `/slots`, a server that
cannot erase). Faked `/slots` bodies in the shape llama-server sends (see test_prefill.py)."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import httpx
import pytest

from jbrain.llm.kv_pool_guard import LAYOUT_TTL_S, NO_ERASE_TTL_S, KvPoolBusyError, KvPoolGuard
from jbrain.llm.local_gateway import LocalGatewayClient, LocalGatewayError
from jbrain.llm.slot_map import SlotView
from jbrain.llm.slot_roles import FLASH_NEXT_POOL, KvPool, SlotCapError, SlotRole

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

# The guard's arithmetic is pinned to a fixed 1M pool so these numbers don't move when the
# shipped pool is resized.
POOL = dataclasses.replace(FLASH_NEXT_POOL, n_ctx=1_048_576)
MODEL = "qwen3.8-flash-next"

# Where each role's call is placed in these tests. Which slot the map picks is test_slot_map's
# business; the guard only frees room for the slot it is given. The ids are the eleven-slot
# layout these numbers were first written against, so the arithmetic below still reads off it;
# slot 9 holds a second jerv conversation, and slots 11-19 sit empty.
AT = {
    SlotRole.INTERACTIVE: 0,
    SlotRole.INGEST: 1,
    SlotRole.SCHEDULED: 2,
    SlotRole.RESEARCH: 3,
    SlotRole.JCODE: 4,
    SlotRole.WORKSHOP: 5,
    SlotRole.PET: 6,
    SlotRole.SMALL: 7,
    SlotRole.BROWSE: 8,
    SlotRole.GROWBOT: 10,
}
_OCCUPANT = {**{slot: role for role, slot in AT.items()}, 9: SlotRole.INTERACTIVE}


def _view(pool: KvPool = POOL) -> SlotView:
    """The slot map's view of that layout: the empty slots, then the occupants by role rank
    (the second jerv slot last), each charged its occupant's cap."""
    ranked = sorted(_OCCUPANT, key=lambda s: (pool.reservation(_OCCUPANT[s]).eviction_rank, s == 0))
    return SlotView(
        order=(*range(11, pool.n_slots), *ranked),
        caps={s: pool.cap(r) for s, r in _OCCUPANT.items()},
        roles={s: r.value for s, r in _OCCUPANT.items()},
    )


def _slot(
    sid: int, held: int = 0, *, busy: bool = False, remain: int = 0, decoded: int = 0
) -> dict[str, object]:
    return {
        "id": sid,
        "n_ctx": 262_144,
        "is_processing": busy,
        "n_prompt_tokens": held,
        "next_token": [{"n_remain": remain, "n_decoded": decoded}],
    }


def _layout(**held: dict[str, object]) -> list[dict[str, object]]:
    """The pool's slots, empty unless named (`s3=_slot(3, ...)`)."""
    return [held.get(f"s{i}", _slot(i)) for i in range(POOL.n_slots)]


class _Gateway:
    """Scripted `/slots` reads (the last repeats); a slot it erased reads empty afterwards.
    `refuse` names slots whose erase raises, `stall` slots whose erase never returns (a slot
    that turned busy, where llama-server defers the erase)."""

    def __init__(
        self,
        *reads: list[dict[str, object]],
        erase_ok: bool = True,
        refuse: frozenset[int] = frozenset(),
        stall: frozenset[int] = frozenset(),
    ) -> None:
        self._reads = list(reads)
        self.reads = 0
        self.erased: list[int] = []
        self.cleared: set[int] = set()
        self._erase_ok = erase_ok
        self._refuse = refuse
        self._stall = stall

    async def read(self, model: str) -> list[dict[str, object]]:
        assert model == MODEL
        body = self._reads[min(self.reads, len(self._reads) - 1)]
        self.reads += 1
        return [_slot(s["id"]) if s["id"] in self.cleared else s for s in body]  # type: ignore[arg-type]

    async def erase(self, model: str, slot: int) -> bool:
        self.erased.append(slot)
        if slot in self._refuse:
            raise LocalGatewayError("boom")
        if slot in self._stall:
            await asyncio.Event().wait()
        if self._erase_ok:
            self.cleared.add(slot)
        return self._erase_ok


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        # Yield like the real sleep, so a background tender cannot spin the loop forever.
        await asyncio.sleep(0)


def _guard(
    gw: _Gateway, *, wait_s: float = 10.0, clock: _Clock | None = None, pool: KvPool = POOL
) -> KvPoolGuard:
    clock = clock or _Clock()
    guard = KvPoolGuard(
        gw.read,
        gw.erase,
        wait_s=wait_s,
        poll_s=2.0,
        erase_timeout_s=0.05,
        sleep=clock.sleep,
        clock=clock,
    )
    view = _view(pool)
    guard.set_slot_view(lambda _m: view)
    return guard


async def test_a_call_that_fits_is_pinned_to_its_roles_slot_and_erases_nothing() -> None:
    gw = _Gateway(_layout(s0=_slot(0, 30_000)))
    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.RESEARCH,
        slot=AT[SlotRole.RESEARCH],
        prompt_tokens=10_000,
        max_tokens=4_000,
    ) as placed:
        assert placed.slot == AT[SlotRole.RESEARCH]
        assert placed.max_tokens == 4_000
    assert gw.erased == []


async def test_idle_slots_are_freed_in_eviction_order_never_the_target_or_a_busy_one() -> None:
    # 980k held elsewhere + 200k for this call overruns the 1,048,576-cell pool by ~131k.
    # SMALL (7) goes first, PET (6) is busy and skipped, WORKSHOP (5) is next and that fits.
    gw = _Gateway(
        _layout(
            s0=_slot(0, 250_000),  # the target's own cached prefix: replaced, never erased
            s1=_slot(1, 100_000),
            s2=_slot(2, 250_000),
            s3=_slot(3, 200_000),
            s4=_slot(4, 250_000),
            s5=_slot(5, 100_000),
            s6=_slot(6, 30_000, busy=True),
            s7=_slot(7, 50_000),
        )
    )
    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=190_000,
        max_tokens=10_000,
    ) as placed:
        assert placed.slot == 0
    assert gw.erased == [7, 5]


def _busy_pool() -> list[dict[str, object]]:
    # Busy slots 1-5 project 130k + 3 x 255k + 130k = 1,025k of the 1,048,576-cell pool.
    held = {1: 125_000, 2: 250_000, 3: 250_000, 4: 250_000, 5: 125_000}
    return _layout(**{f"s{i}": _slot(i, n, busy=True, remain=5_000) for i, n in held.items()})


async def test_busy_slots_holding_the_pool_make_the_call_wait_then_fail_transiently() -> None:
    gw = _Gateway(_busy_pool())
    with pytest.raises(KvPoolBusyError):
        async with _guard(gw, wait_s=10.0).placed(
            MODEL,
            POOL,
            SlotRole.INTERACTIVE,
            slot=AT[SlotRole.INTERACTIVE],
            prompt_tokens=50_000,
            max_tokens=10_000,
        ):
            pytest.fail("must not be placed")
    assert gw.erased == []
    assert gw.reads > 2  # it polled while it waited


async def test_a_busy_slot_that_finishes_inside_the_wait_lets_the_call_through() -> None:
    settled = _layout(**{f"s{i}": _slot(i, 20_000) for i in range(1, 6)})
    gw = _Gateway(_busy_pool(), _busy_pool(), _busy_pool(), settled)
    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=50_000,
        max_tokens=10_000,
    ) as placed:
        assert placed.slot == 0
    assert gw.reads == 4 and gw.erased == []


async def test_an_unbounded_busy_generation_is_charged_its_whole_cap() -> None:
    # n_remain -1 (no output budget): each slot may grow to its 256k cap, and four of them
    # are the whole pool however little they hold now.
    busy = {i: _slot(i, 1_000, busy=True, remain=-1) for i in (0, 2, 3, 4)}
    gw = _Gateway(_layout(**{f"s{i}": s for i, s in busy.items()}))
    with pytest.raises(KvPoolBusyError):
        async with _guard(gw, wait_s=0.0).placed(
            MODEL,
            POOL,
            SlotRole.WORKSHOP,
            slot=AT[SlotRole.WORKSHOP],
            prompt_tokens=1_000,
            max_tokens=1_000,
        ):
            pass


async def test_a_server_that_cannot_erase_is_logged_once_and_let_through() -> None:
    crowded = _layout(**{f"s{i}": _slot(i, 200_000) for i in range(1, 8)})
    gw = _Gateway(crowded, erase_ok=False)
    guard = _guard(gw)
    for _ in range(2):
        async with guard.placed(
            MODEL,
            POOL,
            SlotRole.INTERACTIVE,
            slot=AT[SlotRole.INTERACTIVE],
            prompt_tokens=100_000,
            max_tokens=10_000,
        ) as placed:
            assert placed.slot == 0
    assert gw.erased == [7]  # tried once; the second call does not ask again


async def test_a_live_layout_that_does_not_match_the_pool_goes_unpinned() -> None:
    # A pre-pool config still serving four slots would wrap id_slot 4..7 onto the wrong slot.
    gw = _Gateway([_slot(i) for i in range(4)])
    async with _guard(gw).placed(
        MODEL, POOL, SlotRole.PET, slot=AT[SlotRole.PET], prompt_tokens=1_000, max_tokens=500
    ) as placed:
        assert placed.slot is None
    assert gw.erased == []


async def test_the_cap_still_holds_when_the_layout_does_not() -> None:
    gw = _Gateway([_slot(i) for i in range(4)])
    with pytest.raises(SlotCapError):
        async with _guard(gw).placed(
            MODEL, POOL, SlotRole.PET, slot=AT[SlotRole.PET], prompt_tokens=40_000, max_tokens=500
        ):
            pass


async def test_an_unreadable_slots_endpoint_degrades_to_unpinned() -> None:
    async def boom(model: str) -> list[dict[str, object]]:
        raise LocalGatewayError("down")

    async def never(model: str, slot: int) -> bool:
        raise AssertionError("nothing to erase")

    async with KvPoolGuard(boom, never).placed(
        MODEL, POOL, SlotRole.SMALL, slot=AT[SlotRole.SMALL], prompt_tokens=100, max_tokens=100
    ) as placed:
        assert placed.slot is None


async def test_output_is_clamped_to_what_the_slot_has_left() -> None:
    gw = _Gateway(_layout())
    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.INGEST,
        slot=AT[SlotRole.INGEST],
        prompt_tokens=120_000,
        max_tokens=20_000,
    ) as placed:
        assert placed.max_tokens == POOL.cap(SlotRole.INGEST) - 120_000


async def test_calls_placed_but_not_yet_running_count_against_the_pool() -> None:
    # Placed calls llama-server has not picked up yet read as idle, empty slots; without the
    # guard's own record each new call would see an empty pool.
    gw = _Gateway(_layout())
    guard = _guard(gw, wait_s=0.0)
    big: dict[str, Any] = {"prompt_tokens": 252_000, "max_tokens": 10_000}
    async with (
        guard.placed(MODEL, POOL, SlotRole.RESEARCH, slot=AT[SlotRole.RESEARCH], **big),
        guard.placed(MODEL, POOL, SlotRole.JCODE, slot=AT[SlotRole.JCODE], **big),
        guard.placed(MODEL, POOL, SlotRole.SCHEDULED, slot=AT[SlotRole.SCHEDULED], **big),
        guard.placed(MODEL, POOL, SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE], **big),
    ):
        with pytest.raises(KvPoolBusyError):
            async with guard.placed(
                MODEL,
                POOL,
                SlotRole.SMALL,
                slot=AT[SlotRole.SMALL],
                prompt_tokens=50_000,
                max_tokens=10_000,
            ):
                pass
    # Released on the way out: the same call fits an empty pool.
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.SMALL,
        slot=AT[SlotRole.SMALL],
        prompt_tokens=50_000,
        max_tokens=10_000,
    ) as placed:
        assert placed.slot == AT[SlotRole.SMALL]


async def test_the_gateway_erases_through_llama_swaps_upstream_passthrough() -> None:
    seen: list[tuple[str, str]] = []
    status = {"code": 200}

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/running":
            return httpx.Response(200, json={"running": [{"model": MODEL}]})
        seen.append((req.method, str(req.url)))
        return httpx.Response(status["code"], json={"id_slot": 7, "n_erased": 1})

    gw = LocalGatewayClient("http://gw:8080/v1", transport=httpx.MockTransport(handle))
    assert await gw.erase_slot(MODEL, 7) is True
    assert seen == [("POST", f"http://gw:8080/upstream/{MODEL}/slots/7?action=erase")]
    status["code"] = 501
    assert await gw.erase_slot(MODEL, 7) is False
    status["code"] = 500
    with pytest.raises(LocalGatewayError):
        await gw.erase_slot(MODEL, 7)
    with pytest.raises(LocalGatewayError):
        await gw.erase_slot("not-resident", 0)


def _crowded() -> list[dict[str, object]]:
    # 7 x 140k idle = 980k; a 200k call needs about 131k of it freed.
    return _layout(**{f"s{i}": _slot(i, 140_000) for i in range(1, 8)})


async def test_a_prefilling_slot_is_charged_its_cap_and_a_decoding_one_its_budget() -> None:
    # While prefilling, `n_prompt_tokens` grows a batch at a time: 5k now says nothing about a
    # 200k prompt still being eaten, so each slot is held at its cap.
    prefilling = _layout(
        **{f"s{i}": _slot(i, 5_000, busy=True, remain=1_000) for i in (0, 1, 2, 3)}
    )
    with pytest.raises(KvPoolBusyError):
        async with _guard(_Gateway(prefilling), wait_s=0.0).placed(
            MODEL,
            POOL,
            SlotRole.JCODE,
            slot=AT[SlotRole.JCODE],
            prompt_tokens=250_000,
            max_tokens=10_000,
        ):
            pass
    decoding = _layout(
        **{f"s{i}": _slot(i, 5_000, busy=True, remain=1_000, decoded=10) for i in (0, 2, 3)}
    )
    async with _guard(_Gateway(decoding), wait_s=0.0).placed(
        MODEL,
        POOL,
        SlotRole.JCODE,
        slot=AT[SlotRole.JCODE],
        prompt_tokens=250_000,
        max_tokens=10_000,
    ) as placed:
        assert placed.slot == AT[SlotRole.JCODE]


async def test_an_erase_that_fails_or_stalls_moves_on_to_the_next_candidate() -> None:
    # SMALL's erase raises and PET's never returns (the slot turned busy and llama-server
    # deferred it); neither counts as freed, and WORKSHOP is erased instead.
    gw = _Gateway(_crowded(), refuse=frozenset({7}), stall=frozenset({6}))
    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=190_000,
        max_tokens=10_000,
    ) as placed:
        assert placed.slot == 0
    assert gw.erased == [7, 6, 5]
    assert gw.cleared == {5}


async def test_cells_freed_are_what_the_server_reports_after_the_erase() -> None:
    # The erase "succeeds" but the re-read shows the slot still full (it was picked up in
    # between): the guard must keep going rather than trust its own arithmetic.
    gw = _Gateway(_crowded())
    real_erase = gw.erase

    async def erase_without_effect(model: str, slot: int) -> bool:
        ok = await real_erase(model, slot)
        if slot == 7:
            gw.cleared.discard(7)
        return ok

    guard = KvPoolGuard(gw.read, erase_without_effect, wait_s=10.0)
    view = _view()
    guard.set_slot_view(lambda _m: view)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=190_000,
        max_tokens=10_000,
    ):
        pass
    assert gw.erased == [7, 6]


async def test_a_501_is_retried_once_the_ttl_lapses() -> None:
    clock = _Clock()
    gw = _Gateway(_crowded(), erase_ok=False)
    guard = _guard(gw, clock=clock)
    call: dict[str, Any] = {"prompt_tokens": 190_000, "max_tokens": 10_000}
    async with guard.placed(
        MODEL, POOL, SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE], **call
    ):
        pass
    async with guard.placed(
        MODEL, POOL, SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE], **call
    ):
        pass
    assert gw.erased == [7]
    clock.now += NO_ERASE_TTL_S + 1
    async with guard.placed(
        MODEL, POOL, SlotRole.INTERACTIVE, slot=AT[SlotRole.INTERACTIVE], **call
    ):
        pass
    assert gw.erased == [7, 7]


async def test_two_contending_calls_do_not_both_count_the_same_free_cells() -> None:
    # Three placed calls hold 3 x 256k. JCODE's 256k fits what is left exactly, INGEST's 128k
    # fits on its own too, but not both: whichever decides second must see the first.
    gw = _Gateway(_layout())
    guard = _guard(gw, wait_s=0.0)
    full: dict[str, Any] = {"prompt_tokens": 252_144, "max_tokens": 10_000}
    release = asyncio.Event()

    async def hold(role: SlotRole, **call: Any) -> str:
        try:
            async with guard.placed(MODEL, POOL, role, slot=AT[role], **call):
                await release.wait()
        except KvPoolBusyError:
            return "busy"
        return "ok"

    holders = [
        asyncio.create_task(hold(r, **full))
        for r in (SlotRole.RESEARCH, SlotRole.SCHEDULED, SlotRole.INTERACTIVE)
    ]
    contenders = [
        asyncio.create_task(hold(SlotRole.JCODE, **full)),
        asyncio.create_task(hold(SlotRole.INGEST, prompt_tokens=120_000, max_tokens=10_000)),
    ]
    await asyncio.wait(contenders, return_when=asyncio.FIRST_COMPLETED)
    release.set()
    results = await asyncio.gather(*holders, *contenders)
    assert results[:3] == ["ok", "ok", "ok"]
    assert sorted(results[3:]) == ["busy", "ok"]
    assert guard._pending == {}  # every placement released on the way out


class _FlakyReads:
    """`/slots` that answers with `body` until `fail` is set, then raises (or hangs)."""

    def __init__(self, body: list[dict[str, object]], *, hang: bool = False) -> None:
        self.body = body
        self.fail = False
        self._hang = hang
        self.erased: list[int] = []

    async def read(self, model: str) -> list[dict[str, object]]:
        if self.fail:
            if self._hang:
                await asyncio.Event().wait()
            raise LocalGatewayError("down")
        return self.body

    async def erase(self, model: str, slot: int) -> bool:
        self.erased.append(slot)
        return True


async def test_a_slots_read_that_hangs_is_bounded_and_reads_as_unreadable() -> None:
    gw = _FlakyReads(_layout(), hang=True)
    gw.fail = True
    guard = KvPoolGuard(gw.read, gw.erase, read_timeout_s=0.01)
    async with guard.placed(
        MODEL, POOL, SlotRole.SMALL, slot=AT[SlotRole.SMALL], prompt_tokens=100, max_tokens=100
    ) as placed:
        assert placed.slot is None  # never seen a matching layout: nothing to trust


async def test_an_unreadable_read_after_a_recent_match_stays_pinned_until_the_ttl() -> None:
    clock = _Clock()
    gw = _FlakyReads(_layout())
    guard = KvPoolGuard(gw.read, gw.erase, sleep=clock.sleep, clock=clock)
    call: dict[str, Any] = {"prompt_tokens": 1_000, "max_tokens": 500}
    async with guard.placed(
        MODEL, POOL, SlotRole.RESEARCH, slot=AT[SlotRole.RESEARCH], **call
    ) as placed:
        assert placed.slot == AT[SlotRole.RESEARCH]
    gw.fail = True
    clock.now += LAYOUT_TTL_S - 1
    async with guard.placed(
        MODEL, POOL, SlotRole.RESEARCH, slot=AT[SlotRole.RESEARCH], **call
    ) as placed:
        # Pinned off the recent match, and recorded so the next decision counts it.
        assert placed.slot == AT[SlotRole.RESEARCH]
        assert guard._pending_on(MODEL, AT[SlotRole.RESEARCH]) == 1_500
    assert gw.erased == []
    clock.now += 2
    async with guard.placed(
        MODEL, POOL, SlotRole.RESEARCH, slot=AT[SlotRole.RESEARCH], **call
    ) as placed:
        assert placed.slot is None


async def test_a_mismatched_read_forgets_the_last_good_layout() -> None:
    gw = _FlakyReads(_layout())
    guard = KvPoolGuard(gw.read, gw.erase)
    call: dict[str, Any] = {"prompt_tokens": 1_000, "max_tokens": 500}
    async with guard.placed(MODEL, POOL, SlotRole.SMALL, slot=AT[SlotRole.SMALL], **call) as placed:
        assert placed.slot == AT[SlotRole.SMALL]
    gw.body = [_slot(i) for i in range(4)]
    async with guard.placed(MODEL, POOL, SlotRole.SMALL, slot=AT[SlotRole.SMALL], **call) as placed:
        assert placed.slot is None
    gw.fail = True
    async with guard.placed(MODEL, POOL, SlotRole.SMALL, slot=AT[SlotRole.SMALL], **call) as placed:
        assert placed.slot is None


async def test_a_slot_that_turns_busy_before_its_erase_is_skipped() -> None:
    # The read that chose SMALL showed it idle; the read right before its erase shows it
    # running, so the next candidate (PET) is erased instead.
    now_busy = {**_crowded()[7], "is_processing": True, "next_token": [{"n_decoded": 5}]}
    gw = _Gateway(_crowded(), [*_crowded()[:7], now_busy, *_crowded()[8:]])
    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=190_000,
        max_tokens=10_000,
    ) as placed:
        assert placed.slot == 0
    assert gw.erased == [6]


def _jerv_last_resort(*, jerv_busy: bool) -> list[dict[str, object]]:
    # Busy slots 1-5 hold 960k; jerv's idle 250k is the only cell left to free.
    held = {1: 125_000, 2: 230_000, 3: 230_000, 4: 250_000, 5: 125_000}
    slots = {f"s{i}": _slot(i, n, busy=True, decoded=1) for i, n in held.items()}
    return _layout(s0=_slot(0, 250_000, busy=jerv_busy, decoded=1), **slots)


async def test_jervs_slot_is_erased_only_off_a_read_taken_just_before() -> None:
    gw = _Gateway(_jerv_last_resort(jerv_busy=False), _jerv_last_resort(jerv_busy=True))
    with pytest.raises(KvPoolBusyError):
        async with _guard(gw, wait_s=0.0).placed(
            MODEL,
            POOL,
            SlotRole.SMALL,
            slot=AT[SlotRole.SMALL],
            prompt_tokens=50_000,
            max_tokens=10_000,
        ):
            pass
    assert gw.erased == []
    idle = _Gateway(_jerv_last_resort(jerv_busy=False))
    async with _guard(idle).placed(
        MODEL,
        POOL,
        SlotRole.SMALL,
        slot=AT[SlotRole.SMALL],
        prompt_tokens=50_000,
        max_tokens=10_000,
    ):
        pass
    assert idle.erased == [0]


async def test_an_unreadable_pool_erases_nothing() -> None:
    gw = _FlakyReads(_jerv_last_resort(jerv_busy=False))
    real = gw.read

    async def once_then_down(model: str) -> list[dict[str, object]]:
        body = await real(model)
        gw.fail = True
        return body

    # Jerv's slot would be freed, but the read before its erase fails: wait, never erase blind.
    clock = _Clock()
    guard = KvPoolGuard(once_then_down, gw.erase, wait_s=10.0, sleep=clock.sleep, clock=clock)
    with pytest.raises(KvPoolBusyError):
        async with guard.placed(
            MODEL,
            POOL,
            SlotRole.SMALL,
            slot=AT[SlotRole.SMALL],
            prompt_tokens=50_000,
            max_tokens=10_000,
        ):
            pass
    assert gw.erased == []


async def test_a_call_of_ours_still_prefilling_is_charged_its_own_size_not_the_cap() -> None:
    # Our jcode call (30k) is prefilling in slot 4. Charged its 256k cap, the 720k idle in
    # slots 0/2/3 plus this 110k call would overrun and force an erase; charged 30k, it fits.
    crowded = _layout(
        s0=_slot(0, 240_000),
        s2=_slot(2, 240_000),
        s3=_slot(3, 240_000),
        s4=_slot(4, 5_000, busy=True, remain=10_000),
    )
    gw = _Gateway(_layout(), crowded)
    guard = _guard(gw, wait_s=0.0)
    async with (
        guard.placed(
            MODEL,
            POOL,
            SlotRole.JCODE,
            slot=AT[SlotRole.JCODE],
            prompt_tokens=20_000,
            max_tokens=10_000,
        ),
        guard.placed(
            MODEL,
            POOL,
            SlotRole.INGEST,
            slot=AT[SlotRole.INGEST],
            prompt_tokens=100_000,
            max_tokens=10_000,
        ) as placed,
    ):
        assert placed.slot == AT[SlotRole.INGEST]
    assert gw.erased == []


async def test_a_per_call_wait_overrides_the_guards_default() -> None:
    clock = _Clock()
    gw = _Gateway(_busy_pool())
    with pytest.raises(KvPoolBusyError):
        async with _guard(gw, wait_s=100.0, clock=clock).placed(
            MODEL,
            POOL,
            SlotRole.INTERACTIVE,
            slot=AT[SlotRole.INTERACTIVE],
            prompt_tokens=50_000,
            max_tokens=10_000,
            wait_s=4.0,
        ):
            pass
    assert clock.now <= 6.0


# --- disk restores fitted through the guard (FLASH_NEXT F4) -------------------------------------


def _never_run(sid: int) -> dict[str, object]:
    # A slot that never ran a request: llama-server sends no `n_prompt_tokens` at all.
    return {"id": sid, "n_ctx": 262_144, "is_processing": False}


async def test_a_restore_fits_only_beside_the_calls_this_process_has_placed() -> None:
    gw = _Gateway(_layout(s1=_slot(1, 100_000)))
    guard = _guard(gw)
    assert await guard.fits(MODEL, POOL, 2, 100_000)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.RESEARCH,
        slot=AT[SlotRole.RESEARCH],
        prompt_tokens=200_000,
        max_tokens=4,
    ):
        # The placed research call is not running yet (it reads idle), but it is counted.
        assert not await guard.fits(MODEL, POOL, 2, 800_000)
        assert await guard.fits(MODEL, POOL, 2, 100_000)


async def test_a_restored_never_run_slot_is_charged_until_it_reports_or_is_erased() -> None:
    restored = [_never_run(i) if i == 2 else _slot(i) for i in range(POOL.n_slots)]
    restored[1] = _slot(1, 700_000)
    gw = _Gateway(restored)
    guard = _guard(gw)
    erased: list[tuple[str, int]] = []
    guard.add_erase_listener(lambda model, slot: erased.append((model, slot)))
    guard.note_restored(MODEL, 2, 300_000)
    # 700k + the 300k restored into slot 2 leaves no room for 100k more.
    assert not await guard.fits(MODEL, POOL, 3, 100_000)
    # A call that needs the room frees the restored slot like any idle one, and says so.
    async with guard.placed(
        MODEL, POOL, SlotRole.SMALL, slot=AT[SlotRole.SMALL], prompt_tokens=50_000, max_tokens=1_000
    ):
        pass
    assert 2 in gw.erased and (MODEL, 2) in erased
    assert await guard.fits(MODEL, POOL, 3, 100_000)


async def test_a_reload_forgets_what_was_restored() -> None:
    gw = _Gateway([_never_run(i) for i in range(POOL.n_slots)])
    guard = _guard(gw)
    guard.note_restored(MODEL, 2, 1_000_000)
    assert not await guard.fits(MODEL, POOL, 3, 100_000)
    guard.forget_restored(MODEL)
    assert await guard.fits(MODEL, POOL, 3, 100_000)


# ---- the chat pair's re-warm erase and eviction order ----------------------------------------


async def test_a_restore_erase_goes_only_to_an_idle_slot_with_no_other_call_placed() -> None:
    told: list[tuple[str, int]] = []
    gw = _Gateway(_layout(s0=_slot(0, 47_000)))
    guard = _guard(gw)
    guard.add_erase_listener(lambda m, s: told.append((m, s)))
    ticket = await guard.reserve_restore(MODEL, POOL, 0, 29_000)
    assert ticket is not None
    # Another call of this process is placed on the slot: refused.
    guard._hold(MODEL, 0, ticket + 1000, 5_000)
    assert not await guard.erase_for_restore(MODEL, POOL, 0, ticket)
    guard.end_restore(MODEL, 0, ticket + 1000)
    # Only the restore's own hold: erased, and the store is told.
    assert await guard.erase_for_restore(MODEL, POOL, 0, ticket)
    assert gw.erased == [0] and told == [(MODEL, 0)]
    guard.end_restore(MODEL, 0, ticket)


async def test_a_restore_erase_never_reaches_a_busy_slot_or_a_stale_layout() -> None:
    busy = _Gateway(_layout(s0=_slot(0, 47_000, busy=True, decoded=5)))
    assert not await _guard(busy).erase_for_restore(MODEL, POOL, 0, 1)
    assert busy.erased == []
    stale = _Gateway([_slot(i) for i in range(4)])
    assert not await _guard(stale).erase_for_restore(MODEL, POOL, 0, 1)
    assert stale.erased == []


async def test_a_server_that_cannot_erase_is_remembered() -> None:
    gw = _Gateway(_layout(s0=_slot(0, 47_000)), erase_ok=False)
    guard = _guard(gw)
    assert not await guard.erase_for_restore(MODEL, POOL, 0, 1)
    assert guard._cannot_erase(MODEL)
    refused = _Gateway(_layout(s0=_slot(0, 47_000)), refuse=frozenset({0}))
    assert not await _guard(refused).erase_for_restore(MODEL, POOL, 0, 1)


async def test_a_call_runs_in_the_slot_it_was_placed_in_beside_a_busy_one_of_its_role() -> None:
    # No role overflows to another's slot any more: the map already placed the call in an idle
    # slot, so a busy slot of the same role is simply another slot.
    gw = _Gateway(_layout(s6=_slot(6, 5_000, busy=True, remain=100)))
    async with _guard(gw).placed(
        MODEL, POOL, SlotRole.PET, slot=9, prompt_tokens=2_000, max_tokens=500
    ) as placed:
        assert (placed.slot, placed.role) == (9, SlotRole.PET)


async def test_a_prefill_in_a_1m_slot_is_charged_the_planned_262k_not_its_cap() -> None:
    # Qwen4's agent roles cap at 1M on a 2M pool. Charged at their caps, a scheduled and a
    # research prefill seen from the other process would fill the pool on paper and refuse a
    # small chat turn; charged 262k each (what those slots capped at before), it fits.
    pool = dataclasses.replace(
        FLASH_NEXT_POOL,
        n_ctx=2_097_152,
        ctx_train=1_048_576,
        cell_choices=(2_097_152,),
        reservations=tuple(
            dataclasses.replace(r, cap_tokens=1_048_576)
            if r.role in (SlotRole.INTERACTIVE, SlotRole.SCHEDULED, SlotRole.RESEARCH)
            else r
            for r in FLASH_NEXT_POOL.reservations
        ),
    )
    background = (AT[SlotRole.SCHEDULED], AT[SlotRole.RESEARCH])
    slots = [
        _slot(i, 5_000, busy=True, remain=1_000) if i in background else _slot(i)
        for i in range(pool.n_slots)
    ]
    async with _guard(_Gateway(slots), wait_s=0.0, pool=pool).placed(
        MODEL, pool, SlotRole.INTERACTIVE, slot=0, prompt_tokens=40_000, max_tokens=8_000
    ) as placed:
        assert placed.slot == 0
    # A foreign prompt already past 262k is charged what it holds, so a chat that would
    # overrun the pool beside two of them still waits.
    huge = [
        _slot(i, 900_000, busy=True, remain=1_000) if i in background else _slot(i)
        for i in range(pool.n_slots)
    ]
    with pytest.raises(KvPoolBusyError):
        async with _guard(_Gateway(huge), wait_s=0.0, pool=pool).placed(
            MODEL, pool, SlotRole.INTERACTIVE, slot=0, prompt_tokens=300_000, max_tokens=8_000
        ):
            pass


async def test_no_slot_sends_the_call_unpinned_without_reading_the_pool() -> None:
    # The placer had no slot to give (no map, or the api unreachable from the worker).
    gw = _Gateway(_layout())
    async with _guard(gw).placed(
        MODEL, POOL, SlotRole.RESEARCH, slot=None, prompt_tokens=1_000, max_tokens=500
    ) as placed:
        assert placed.slot is None and placed.max_tokens == 500
    assert gw.reads == 0
    with pytest.raises(SlotCapError):
        async with _guard(gw).placed(
            MODEL, POOL, SlotRole.PET, slot=None, prompt_tokens=40_000, max_tokens=500
        ):
            pass


# ---- the slot map's eviction order -------------------------------------------------------


async def test_idle_slots_are_freed_in_the_slot_maps_order() -> None:
    # The map says: the older conversation (slot 4) goes before the newer one (slot 2), and
    # jerv's warm slot (0) last. Each holds 300k; the call needs ~300k freed.
    gw = _Gateway(_layout(s0=_slot(0, 300_000), s2=_slot(2, 300_000), s4=_slot(4, 300_000)))
    guard = _guard(gw)
    view = SlotView(order=(4, 2, 0), caps={}, roles={0: "interactive", 2: "jcode", 4: "jcode"})
    guard.set_slot_view(lambda _m: view)
    async with guard.placed(
        MODEL, POOL, SlotRole.RESEARCH, slot=3, prompt_tokens=250_000, max_tokens=4_000
    ):
        pass
    assert gw.erased == [4]


async def test_a_slot_the_map_leaves_out_is_never_freed() -> None:
    # A claimed or tending slot is missing from the map's order: it stays whatever it holds.
    gw = _Gateway(_layout(s0=_slot(0, 700_000), s2=_slot(2, 300_000)))
    guard = _guard(gw, wait_s=0.0)
    view = SlotView(order=(2,), caps={}, roles={})
    guard.set_slot_view(lambda _m: view)
    with pytest.raises(KvPoolBusyError):
        async with guard.placed(
            MODEL, POOL, SlotRole.RESEARCH, slot=3, prompt_tokens=250_000, max_tokens=4_000
        ):
            pass
    assert 0 not in gw.erased


async def test_without_a_map_the_smaller_cache_goes_first() -> None:
    """The worker before its first brokered placement, or a map that raises: the larger cache
    is the costlier loss (a conversation grown past its prefix), so it is freed last."""
    layout = _layout(s0=_slot(0, 700_000), s9=_slot(9, 100_000))
    gw = _Gateway(layout)
    guard = KvPoolGuard(gw.read, gw.erase)
    assert guard._eviction_order(MODEL, POOL, layout)[-2:] == [9, 0]

    def broken(_m: str) -> SlotView | None:
        raise RuntimeError("store gone")

    guard.set_slot_view(broken)
    assert guard._eviction_order(MODEL, POOL, layout)[-2:] == [9, 0]
    async with guard.placed(
        MODEL, POOL, SlotRole.RESEARCH, slot=3, prompt_tokens=250_000, max_tokens=4_000
    ):
        pass
    assert gw.erased == [9]


async def test_an_occupied_slot_is_charged_its_occupants_cap_or_the_largest() -> None:
    # A busy prefill (no output budget known) is charged its cap: the view's for a known
    # occupant, the pool's largest role cap for one the map does not know.
    prefilling = _layout(s5=_slot(5, 5_000, busy=True, remain=-1))
    guard = _guard(_Gateway(prefilling))
    total, _ = guard._occupancy(MODEL, POOL, prefilling, 0, 0)
    assert total == POOL.cap(SlotRole.WORKSHOP)
    bare = KvPoolGuard(_Gateway(prefilling).read, _Gateway(prefilling).erase)
    total, _ = bare._occupancy(MODEL, POOL, prefilling, 0, 0)
    assert total == POOL.max_cap


# ---- the worker's view: kept across a pass, fetched afresh before each erase ----------------


def _two_victim_layout() -> list[dict[str, object]]:
    """An old conversation (4), a newer one (2) and jerv's warm prefix (0, the smallest), with
    busy calls in 6 and 8: a 250k turn into slot 3 needs two of them freed."""
    return _layout(
        s0=_slot(0, 100_000),
        s2=_slot(2, 300_000),
        s4=_slot(4, 300_000),
        s6=_slot(6, 260_000, busy=True, decoded=5),
        s8=_slot(8, 150_000, busy=True, decoded=5),
    )


def _brokered_guard(
    gw: _Gateway, view_answers: list[httpx.Response]
) -> tuple[KvPoolGuard, Any, list[str]]:
    """A worker guard wired as `worker.py` wires it, to a broker whose api placed the call in
    slot 3 with the order [old conversation, newer conversation, warm jerv]."""
    from jbrain.llm.slot_broker import SlotBroker

    paths: list[str] = []
    placed_view = {"order": [4, 2, 0], "caps": {}, "roles": {"0": "interactive"}}

    def handle(req: httpx.Request) -> httpx.Response:
        paths.append(req.url.path)
        if req.url.path.endswith("/place"):
            return httpx.Response(
                200, json={"slot": 3, "pooled": True, "claim": "c-1", "view": placed_view}
            )
        if req.url.path.endswith("/view"):
            return view_answers.pop(0) if view_answers else httpx.Response(503)
        return httpx.Response(200, json={"ok": True})

    broker = SlotBroker("http://api:8000", "sek", transport=httpx.MockTransport(handle))
    guard = KvPoolGuard(gw.read, gw.erase, wait_s=10.0, poll_s=2.0, erase_timeout_s=0.05)
    guard.set_slot_view(broker.view, broker.refresh_view)
    guard.add_erase_listener(broker.note_erased)
    return guard, broker, paths


async def test_one_erase_keeps_the_rest_of_the_order_for_the_same_pass() -> None:
    """After the first erase the pass still follows the api's order (the newer conversation
    next), never the smallest-first fallback that would take jerv's warm slot."""
    gw = _Gateway(_two_victim_layout())
    views = [{"order": [4, 2, 0], "caps": {}, "roles": {"0": "interactive"}}] * 4
    guard, broker, paths = _brokered_guard(
        gw, [httpx.Response(200, json={"view": v}) for v in views]
    )
    slot = await broker.place(MODEL, SlotRole.SCHEDULED, None, wait_s=1.0)
    assert slot == 3
    async with guard.placed(
        MODEL, POOL, SlotRole.SCHEDULED, slot=slot, prompt_tokens=250_000, max_tokens=4_000
    ):
        pass
    assert gw.erased == [4, 2]
    assert "/internal/llm/slots/view" in paths, "the view is asked for before each erase"
    await broker.release(MODEL, slot)
    await asyncio.gather(*broker._tasks)


async def test_no_fresh_view_means_no_erase_this_pass() -> None:
    """The api cannot say what it placed since: the last view may predate a returning chat's
    restore, so the worker erases nothing and waits, rather than wiping it."""
    gw = _Gateway(_two_victim_layout())
    guard, broker, paths = _brokered_guard(gw, [])
    guard._wait_s, guard._poll_s = 0.2, 0.05
    slot = await broker.place(MODEL, SlotRole.SCHEDULED, None, wait_s=1.0)
    with pytest.raises(KvPoolBusyError):
        async with guard.placed(
            MODEL, POOL, SlotRole.SCHEDULED, slot=slot, prompt_tokens=250_000, max_tokens=4_000
        ):
            pass
    assert gw.erased == []
    assert paths.count("/internal/llm/slots/view") == 1
    await broker.release(MODEL, slot)


async def test_a_slot_the_api_placed_a_call_in_since_is_spared() -> None:
    """Between the worker's placement and its erase the api placed a returning chat in slot 4
    (its turn still restoring, so `/slots` reads idle). The fresh view leaves 4 out."""
    gw = _Gateway(_two_victim_layout())
    after = {"order": [2, 0], "caps": {}, "roles": {"0": "interactive"}}
    guard, broker, _paths = _brokered_guard(gw, [httpx.Response(200, json={"view": after})] * 4)
    slot = await broker.place(MODEL, SlotRole.SCHEDULED, None, wait_s=1.0)
    assert slot == 3
    async with guard.placed(
        MODEL, POOL, SlotRole.SCHEDULED, slot=slot, prompt_tokens=250_000, max_tokens=4_000
    ):
        pass
    assert 4 not in gw.erased and gw.erased[0] == 2
    await broker.release(MODEL, slot)
    await asyncio.gather(*broker._tasks)


async def test_a_fresh_read_says_which_slots_placement_must_skip() -> None:
    clock = _Clock()
    gw = _Gateway(_layout(s6=_slot(6, 20_000, busy=True, decoded=5)))
    guard = _guard(gw, clock=clock)
    assert guard.recent_busy(MODEL) == frozenset(), "no read yet: nothing to go on"
    assert await guard.fits(MODEL, POOL, 3, 1_000)
    assert guard.recent_busy(MODEL) == frozenset({6})
    from jbrain.llm.kv_pool_guard import BUSY_READ_TTL_S

    clock.now += BUSY_READ_TTL_S + 1
    assert guard.recent_busy(MODEL) == frozenset(), "a stale read steers nothing"


async def test_a_restore_erase_asks_its_caller_last_thing_before_erasing() -> None:
    gw = _Gateway(_layout(s4=_slot(4, 47_000)))
    guard = _guard(gw)
    assert not await guard.erase_for_restore(MODEL, POOL, 4, None, still=lambda: False)
    assert gw.erased == []
    assert await guard.erase_for_restore(MODEL, POOL, 4, None, still=lambda: True)
    assert gw.erased == [4]


async def test_a_long_generation_keeps_a_buffer_by_evicting_as_it_grows() -> None:
    # Placed booking only 16k of a 200k budget: room enough then. Once the reply holds 240k,
    # the buffer ahead of it no longer fits beside the idle caches and the tender frees one.
    roomy = _layout(s1=_slot(1, 400_000), s5=_slot(5, 100_000), s7=_slot(7, 300_000))
    grown = _layout(
        s0=_slot(0, 240_000, busy=True, remain=20_000, decoded=230_000),
        s1=_slot(1, 400_000),
        s5=_slot(5, 100_000),
        s7=_slot(7, 300_000),
    )
    gw = _Gateway(roomy, grown)

    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=10_000,
        max_tokens=200_000,
    ) as placed:
        assert placed.max_tokens == 200_000
        assert gw.erased == []
        for _ in range(20):
            await asyncio.sleep(0)
    assert gw.erased == [7]


async def test_a_generation_within_its_booking_is_not_tended() -> None:
    gw = _Gateway(_layout())
    async with _guard(gw).placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=10_000,
        max_tokens=16_384,
    ):
        reads = gw.reads
        for _ in range(5):
            await asyncio.sleep(0)
        assert gw.reads == reads


async def test_the_tender_never_lowers_the_booking_of_a_call_still_prefilling() -> None:
    prefilling = _layout(s0=_slot(0, 20_000, busy=True, remain=200_000, decoded=0))
    gw = _Gateway(_layout(), prefilling)
    guard = _guard(gw)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=120_000,
        max_tokens=200_000,
    ):
        booked = guard._pending_on(MODEL, 0)
        for _ in range(20):
            await asyncio.sleep(0)
        assert guard._pending_on(MODEL, 0) == booked == 120_000 + 16_384


async def test_a_generation_the_pool_cannot_keep_room_for_is_marked_out_of_room() -> None:
    # Everything else is busy: nothing idle to evict, and the reply is about to overrun.
    full = _layout(
        s0=_slot(0, 250_000, busy=True, remain=10_000, decoded=240_000),
        s2=_slot(2, 200_000, busy=True, remain=0, decoded=1),
        s3=_slot(3, 200_000, busy=True, remain=0, decoded=1),
        s4=_slot(4, 200_000, busy=True, remain=0, decoded=1),
        s9=_slot(9, 200_000, busy=True, remain=0, decoded=1),
    )
    gw = _Gateway(_layout(), full)
    guard = _guard(gw)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=10_000,
        max_tokens=252_144,
    ) as placed:
        assert not guard.out_of_room(placed)
        for _ in range(20):
            await asyncio.sleep(0)
        assert guard.out_of_room(placed)
    assert not guard.out_of_room(placed)
    assert gw.erased == []


async def test_a_reply_is_not_stopped_while_a_few_thousand_cells_remain() -> None:
    # ~5k free: short of the 16k buffer, but room for the reply to go on.
    tight = _layout(
        s0=_slot(0, 240_000, busy=True, remain=100_000, decoded=230_000),
        s2=_slot(2, 200_000, busy=True, remain=0, decoded=1),
        s3=_slot(3, 200_000, busy=True, remain=0, decoded=1),
        s4=_slot(4, 200_000, busy=True, remain=0, decoded=1),
        s9=_slot(9, 203_576, busy=True, remain=0, decoded=1),
    )
    gw = _Gateway(_layout(), tight)
    guard = _guard(gw)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=10_000,
        max_tokens=252_144,
    ) as placed:
        for _ in range(20):
            await asyncio.sleep(0)
        assert not guard.out_of_room(placed)


async def test_a_refused_erase_does_not_stop_the_reply() -> None:
    # An idle slot could free the room; its erase failing this tick is retried, not fatal.
    blocked = _layout(
        s0=_slot(0, 200_000, busy=True, remain=100_000, decoded=190_000),
        s2=_slot(2, 200_000, busy=True, remain=0, decoded=1),
        s3=_slot(3, 200_000, busy=True, remain=0, decoded=1),
        s4=_slot(4, 200_000, busy=True, remain=0, decoded=1),
        s7=_slot(7, 300_000),
    )
    gw = _Gateway(_layout(), blocked, refuse=frozenset({7}))
    guard = _guard(gw)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=10_000,
        max_tokens=200_000,
    ) as placed:
        for _ in range(20):
            await asyncio.sleep(0)
        assert 7 in gw.erased
        assert not guard.out_of_room(placed)


async def test_one_full_reading_is_not_enough_to_stop_a_reply() -> None:
    full = _layout(
        s0=_slot(0, 250_000, busy=True, remain=10_000, decoded=240_000),
        s2=_slot(2, 200_000, busy=True, remain=0, decoded=1),
        s3=_slot(3, 200_000, busy=True, remain=0, decoded=1),
        s4=_slot(4, 200_000, busy=True, remain=0, decoded=1),
        s9=_slot(9, 200_000, busy=True, remain=0, decoded=1),
    )
    freed = _layout(s0=_slot(0, 250_000, busy=True, remain=10_000, decoded=240_000))
    # Placement, then one tend reading full (its eviction pass and its room check), then
    # the background work finishes.
    gw = _Gateway(_layout(), full, full, freed)
    guard = _guard(gw)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=10_000,
        max_tokens=252_144,
    ) as placed:
        for _ in range(20):
            await asyncio.sleep(0)
        assert not guard.out_of_room(placed)


async def test_the_booking_stops_at_where_the_call_ends_on_its_own() -> None:
    near_end = _layout(s0=_slot(0, 205_000, busy=True, remain=5_000, decoded=195_000))
    gw = _Gateway(_layout(), near_end)
    guard = _guard(gw)
    async with guard.placed(
        MODEL,
        POOL,
        SlotRole.INTERACTIVE,
        slot=AT[SlotRole.INTERACTIVE],
        prompt_tokens=10_000,
        max_tokens=200_000,
    ):
        for _ in range(20):
            await asyncio.sleep(0)
        assert guard._pending_on(MODEL, 0) == 210_000


class _SwallowingReads:
    """`/slots` reads that once the call is finished swallow the cancel aimed at them and then
    block: the shape of a tender that held a finished turn for 15 minutes on the box."""

    def __init__(self, gw: _Gateway, *, hold_after: bool = False) -> None:
        self._gw = gw
        self.finished = False
        self.swallowed = 0
        # Keep blocking after the swallow, so the tender is still running when the call leaves.
        self.release = asyncio.Event() if hold_after else None

    async def read(self, model: str) -> list[dict[str, object]]:
        if self.finished:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.swallowed += 1
            if self.release is not None:
                await self.release.wait()
        return await self._gw.read(model)


def _tended(reads: _SwallowingReads, gw: _Gateway) -> KvPoolGuard:
    clock = _Clock()
    guard = KvPoolGuard(reads.read, gw.erase, read_timeout_s=3600.0, sleep=clock.sleep, clock=clock)
    guard.set_slot_view(lambda _m: _view())
    return guard


async def test_a_tender_that_swallows_its_cancel_does_not_hold_the_finished_call() -> None:
    growing = _layout(s0=_slot(0, 20_000, busy=True, remain=150_000, decoded=10_000))
    gw = _Gateway(growing)
    reads = _SwallowingReads(gw)
    guard = _tended(reads, gw)

    async def call() -> None:
        async with guard.placed(
            MODEL,
            POOL,
            SlotRole.INTERACTIVE,
            slot=AT[SlotRole.INTERACTIVE],
            prompt_tokens=10_000,
            max_tokens=200_000,
        ):
            for _ in range(5):
                await asyncio.sleep(0)
            reads.finished = True
            for _ in range(5):
                await asyncio.sleep(0)

    task = asyncio.create_task(call())
    done, _ = await asyncio.wait({task}, timeout=5.0)
    assert task in done, "the finished call waited on its tender"
    assert reads.swallowed == 1
    # Nothing of the finished call stays booked, whatever its tender does next.
    assert guard._pending == {}


async def test_a_callers_cancel_during_the_tender_wait_is_not_swallowed() -> None:
    growing = _layout(s0=_slot(0, 20_000, busy=True, remain=150_000, decoded=10_000))
    gw = _Gateway(growing)
    reads = _SwallowingReads(gw, hold_after=True)
    guard = _tended(reads, gw)
    leaving = asyncio.Event()

    async def call() -> str:
        async with guard.placed(
            MODEL,
            POOL,
            SlotRole.INTERACTIVE,
            slot=AT[SlotRole.INTERACTIVE],
            prompt_tokens=10_000,
            max_tokens=200_000,
        ):
            for _ in range(5):
                await asyncio.sleep(0)
            reads.finished = True
            for _ in range(5):
                await asyncio.sleep(0)
            leaving.set()
        return "ran on"

    task = asyncio.create_task(call())
    await leaving.wait()
    await asyncio.sleep(0)
    assert not task.done()  # inside the bounded wait for the still-running tender
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=5.0)
    assert task in done, "the caller's cancel was swallowed"
    assert task.cancelled()
    assert guard._pending == {}
    assert reads.release is not None
    reads.release.set()
