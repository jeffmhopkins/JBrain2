"""Keep a shared `--kv-unified` pool from running out under a pinned request.

When the pool runs dry mid-decode, llama-server first purges idle slots in ITS order, then
halves its batch, and if that still fails answers HTTP 500 "Context size has been exceeded."
to EVERY busy slot and clears their KV (FLASH_NEXT_ENGINE_PLAN §4a). One oversized research
turn would kill the owner's chat mid-answer. So before a pinned request is sent this projects
what the pool will hold once it runs, and frees idle slots in the slot map's order
(`slot_map.SlotMap.eviction_order`: unclaimed leftovers, conversations oldest-first, then warm
prefixes by role rank, jerv's last) until the projection fits — the call's own projection, never
a role's whole cap. Busy slots are never chosen,
and every erase is preceded by a fresh `/slots` read that must still show its slot idle: an
erase that reaches a busy slot is deferred by the server until that slot finishes, and the
guard abandons it after `ERASE_TIMEOUT_S`. An abandoned erase may still land later — whether
the client's cancel drops it server-side is unverified — wiping that slot's prefix after its
turn. The fresh read is what keeps that rare; it costs a re-prefill, never a broken answer.

Slots float (docs/plans/WARM_SLOT_POOL_PLAN.md): the slot a call goes to is chosen by the api's
slot map before it gets here, and a slot's cap is its current occupant role's. The guard reads
both from a `SlotView` (`set_slot_view`) — the api's own map, or in the worker the view the api
sent with its last placement. Without one it frees the smallest caches first and charges an
unknown slot the pool's largest cap. A slot missing from the view's order (claimed by a call or
tended by the keeper, in either process) is never erased, so in the worker the view is fetched
again from the api right before each erase (`set_slot_view`'s `refresh`): one the api placed a
conversation in since the worker's last placement is spared, as is the rest of a pass's order
when one erase is reported.

`/slots` is the shared truth between the api and worker processes, each with its own guard. A
guard also remembers what it has itself just placed (`_pending`): a request is not
`is_processing` until llama-server picks it up, and two calls placed back to back would
otherwise each see the other's slot as empty. The OTHER process's placements are not in it:
between that process's read and the moment llama-server starts its request, the slot still
reads idle and empty here. That window (one HTTP round trip) is the residual race this wave
accepts; a busy slot still prefilling is charged its cap (to `PREFILL_CHARGE_TOKENS`) to cover
the rest of it —
unless this process placed a call there, whose size it knows.

The same `/slots` read is the layout check (`slot_roles.layout_matches`). A server still on a
pre-pool config would WRAP an `id_slot` past its count onto the wrong slot with no error, so
on a mismatch the call goes unpinned — its cap still applies. A call the slot map could not
place (the worker cut off from the api) goes unpinned the same way. An UNREADABLE `/slots` (a
slow or failed read) is not a mismatch: if this model's layout matched within `LAYOUT_TTL_S` the
call is still pinned, and only the eviction projection is skipped.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import count
from typing import Final

import structlog

from jbrain.llm import local_catalog
from jbrain.llm.errors import LlmTransientError
from jbrain.llm.prefill import SlotsReader
from jbrain.llm.slot_map import SlotView
from jbrain.llm.slot_roles import (
    KvPool,
    SlotAdmission,
    SlotRole,
    admit,
    layout_matches,
)

log = structlog.get_logger()

# How long a read of the saved pool size is trusted (`KvPoolGuard._sized`). A resize also
# unloads the model, so the window where a stale size could matter is a reload, not a call.
POOL_SIZE_TTL_S: Final = 10.0

# Erase one slot of a served model. False means the server cannot erase at all (501: it was
# started without `--slot-save-path`, i.e. a stale config); any other failure raises.
SlotEraser = Callable[[str, int], Awaitable[bool]]

# How long a call may wait for busy slots to finish before it is deferred. Long enough for a
# typical background turn to end, short against the job queue's own retry backoff.
DEFAULT_WAIT_S: Final = 120.0
# The owner's chat turn: he is watching a spinner, so it says "busy" fast rather than sit two
# minutes behind a research run.
INTERACTIVE_WAIT_S: Final = 15.0
DEFAULT_POLL_S: Final = 2.0
# A `/slots` read that takes longer than this is treated as unreadable. The read sits in front
# of every pinned call, and the gateway client's own timeout is far longer.
READ_TIMEOUT_S: Final = 4.0
# How long a matching layout is trusted when `/slots` cannot be read. Short: the other process
# may re-stamp and reload the model, and nothing here hears about it.
LAYOUT_TTL_S: Final = 60.0
# An erase llama-server defers (the slot turned busy after our read) blocks until that slot
# finishes. It frees nothing now, so it is abandoned quickly and the next candidate tried.
ERASE_TIMEOUT_S: Final = 3.0
# How long a server that answered erase with 501 is trusted to still lack `--slot-save-path`;
# a re-stamped config gains it without this process restarting.
NO_ERASE_TTL_S: Final = 600.0
# How long a `/slots` read's busy slots steer placement (`recent_busy`). Every pinned call reads
# right before it is sent, so under load one is nearly always this fresh; an older read says
# nothing a placement can trust.
BUSY_READ_TTL_S: Final = 5.0


class KvPoolBusyError(LlmTransientError):
    """The pool cannot hold this call until busy slots finish, and they did not finish in
    time. Transient: the worker retries the job later; the chat reports a busy box."""


@dataclass(frozen=True)
class Placement:
    """Where a call goes: its slot (None = unpinned), role, and the output budget to send."""

    slot: int | None
    role: SlotRole
    max_tokens: int
    prompt_tokens: int
    # Which placement this is, for `KvPoolGuard.out_of_room`.
    model: str = ""
    ticket: int = -1


def _next_token(slot: Mapping[str, object]) -> Mapping[str, object]:
    # A list on current builds, a bare object on older ones.
    raw = slot.get("next_token")
    if isinstance(raw, list) and raw and isinstance(raw[0], Mapping):
        return raw[0]
    return raw if isinstance(raw, Mapping) else {}


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _busy(slot: Mapping[str, object]) -> bool:
    return bool(slot.get("is_processing"))


def _prefilling(slot: Mapping[str, object]) -> bool:
    return _busy(slot) and _int(_next_token(slot).get("n_decoded")) == 0


def _held(slot: Mapping[str, object]) -> int:
    # The slot's whole cached sequence on its own: llama-server pushes each sampled token into
    # the slot's prompt tokens as it decodes (server-context.cpp ~510 at 869034b).
    return _int(slot.get("n_prompt_tokens"))


# What a prefilling slot is charged at least, when its cap is larger. Qwen4's agent slots cap at
# 1M on a 2M pool, so charging each foreign prefill its cap let two background prefills (each
# process sees the other's only as `/slots`) fill the whole pool on paper and refuse a small
# chat turn after its wait. 262k is the cap those slots had before, which the pool was planned
# around; a prompt past it shows in `n_prompt_tokens` as it grows, and is charged that.
PREFILL_CHARGE_TOKENS: Final = 262_144

# How far ahead of what a call has generated its output is booked. The owner's chat may run to
# its slot's whole room (`fill_slot`), so `n_remain` says where it is allowed to stop, not where
# it will: booking all of it would erase warm slots for a reply that ends a page later. Cells are
# taken as tokens are produced, and each placement reads `/slots` again, so a long reply is
# charged what it holds plus this much. The pre-`fill_slot` per-step cap, which every other call
# stays within.
BOOKED_OUTPUT_TOKENS: Final = 16_384
# While a call that may outrun its booking generates, how often its buffer is re-checked: once
# fewer than `BOOKED_OUTPUT_TOKENS` cells lie ahead of what it holds, idle slots are evicted as
# for a new placement. At the box's ~60 tok/s a 10 s tick is ~600 tokens of the buffer.
TEND_S: Final = 10.0
# How long one tend may spend erasing before it waits for the next tick.
TEND_ERASE_S: Final = 5.0
# When even this much room cannot be kept ahead of a long generation, it is stopped: past it
# llama-server would fail every busy request in the pool and clear their caches. About 35 s of
# tokens at the box's ~60 tok/s: room for `OUT_OF_ROOM_TICKS` ticks to stop it in.
OUT_OF_ROOM_TOKENS: Final = 2_048
# Consecutive tends that must find no room before the call is stopped (~20 s, inside the margin).
OUT_OF_ROOM_TICKS: Final = 2
# How long a finished call waits for its tender to stop. A tender has nothing left to do once
# the call is out of the block, so the call never waits on it longer than this: a tender stuck
# in a read that swallowed its cancel once held a finished 18-minute video turn for 15 more
# minutes, until the turn's idle watchdog ended it and lost its last tool calls (2026-12-17).
TENDER_STOP_S: Final = 1.0


def _projected(slot: Mapping[str, object], cap: int) -> int:
    """Cells the slot is charged. A busy one grows by what it may still generate, booked at
    most `BOOKED_OUTPUT_TOKENS` ahead and bounded by its cap; an unbounded generation
    (`n_remain` < 0) is charged the whole cap.

    A slot still PREFILLING (busy, nothing decoded) is charged at least its cap, up to
    `PREFILL_CHARGE_TOKENS`: there `n_prompt_tokens` grows a batch at a time and says nothing
    about the prompt's real size."""
    if not _busy(slot):
        return _held(slot)
    token = _next_token(slot)
    remain = token.get("n_remain")
    if _prefilling(slot):
        ahead = min(_int(remain), BOOKED_OUTPUT_TOKENS)
        return max(_held(slot) + ahead, min(cap, PREFILL_CHARGE_TOKENS))
    if not isinstance(remain, int) or remain < 0:
        return cap
    return min(_held(slot) + min(remain, BOOKED_OUTPUT_TOKENS), cap)


def _booked(prompt_tokens: int, admission: SlotAdmission) -> int:
    return prompt_tokens + min(admission.max_tokens, BOOKED_OUTPUT_TOKENS)


def _charge(slot: Mapping[str, object], cap: int, pending: int) -> int:
    """What a slot is charged against the pool, given this process's pending figure on it."""
    if pending and _prefilling(slot):
        # Most likely our own call being prefilled, whose real size (prompt + output budget)
        # is known here — the whole cap would overstate it, and could refuse a call that fits.
        return max(_held(slot), pending)
    return max(_projected(slot, cap), pending)


def _by_id(slots: Sequence[Mapping[str, object]]) -> dict[int, Mapping[str, object]]:
    return {i: s for i, s in ((s.get("id"), s) for s in slots) if isinstance(i, int)}


def _extra_ids(pool: KvPool, live: Mapping[int, object]) -> list[int]:
    """Live slots past the ones the router places in: a trial `-np` (`KvPool.slot_choices`)
    serves them, and an unpinned call can still land there (llama-server hands it the least
    recently used slot), so their cells count against the pool and they are freed first."""
    return sorted(i for i in live if i >= pool.n_slots)


def _ids(pool: KvPool, live: Mapping[int, object]) -> list[int]:
    return [*range(pool.n_slots), *_extra_ids(pool, live)]


def projected_cells(
    pool: KvPool,
    slots: Sequence[Mapping[str, object]],
    *,
    exclude: int | None = None,
    caps: Mapping[int, int] | None = None,
) -> int:
    """Cells the pool will hold at most, off one `/slots` read, leaving out slot `exclude`.

    For a writer outside the router — the disk prefix store restoring a file into an idle slot
    — that must not push the pool past `n_ctx` under a busy call, which llama-server answers by
    failing every busy request. Same charging rule as the guard's own projection; `caps` are
    the slots' occupant caps (the pool's largest where unknown)."""
    live = _by_id(slots)
    caps = caps or {}
    return sum(
        _projected(live.get(i, {}), caps.get(i, pool.max_cap))
        for i in _ids(pool, live)
        if i != exclude
    )


class KvPoolGuard:
    def __init__(
        self,
        read: SlotsReader,
        erase: SlotEraser,
        *,
        wait_s: float = DEFAULT_WAIT_S,
        poll_s: float = DEFAULT_POLL_S,
        read_timeout_s: float = READ_TIMEOUT_S,
        erase_timeout_s: float = ERASE_TIMEOUT_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        windows_loader: Callable[[], Awaitable[Mapping[str, int]]] | None = None,
    ) -> None:
        self._read = read
        # The saved per-model overrides, where a pooled model's pool size lives
        # (`local_catalog.effective_pool`). Without it the guard holds calls to the catalog
        # default, which on a box serving a larger pool only frees idle slots sooner.
        self._windows_loader = windows_loader
        # (read at, overrides) — the size changes only on an owner/debug PUT, so a short TTL
        # spares a settings read on every pinned call.
        self._windows_cache: tuple[float, Mapping[str, int]] | None = None
        self._erase = erase
        self._wait_s = wait_s
        self._poll_s = poll_s
        self._read_timeout_s = read_timeout_s
        self._erase_timeout_s = erase_timeout_s
        self._sleep = sleep
        self._clock = clock
        # One decision at a time per process: two calls deciding together would each count
        # the same idle cells as free.
        self._lock = asyncio.Lock()
        # (served model, slot) -> {ticket: projected cells} for calls placed and not finished.
        self._pending: dict[tuple[str, int], dict[int, int]] = {}
        self._tickets = count()
        # Model -> when its server answered erase with 501; logged once, let through until
        # the entry expires.
        self._no_erase: dict[str, float] = {}
        # Model -> when a `/slots` read last matched its pool's layout.
        self._layout_seen: dict[str, float] = {}
        # Tenders that outlived their call's wait; they end at their next tick (`_tend`).
        self._lingering: set[asyncio.Task[None]] = set()
        # Placements (model, slot, ticket) the tender found the pool full ahead of.
        self._out_of_room: set[tuple[str, int, int]] = set()
        # (served model, slot) -> tokens the disk prefix store restored there and no request
        # has used yet. Such a slot's `/slots` entry carries no `n_prompt_tokens` when it never
        # ran a request, so without this it would read as free while its cells are taken.
        self._restored: dict[tuple[str, int], int] = {}
        # Told of each slot this guard erases (the disk store drops what it knew of the slot;
        # in the worker, the broker tells the api's map).
        self._erase_listeners: list[Callable[[str, int], None]] = []
        # The slot map's order and caps for a served model (`set_slot_view`). None: the
        # smallest caches go first and an unknown slot is charged the pool's largest cap.
        self._view: Callable[[str], SlotView | None] | None = None
        # Fetches a fresh view before an erase (the worker's, from the api); None when the
        # view is always live (the api's own map).
        self._view_refresh: Callable[[str], Awaitable[bool]] | None = None
        # Model -> (read at, the slots that read processing): see `recent_busy`.
        self._busy_seen: dict[str, tuple[float, frozenset[int]]] = {}

    async def _slots(self, model: str) -> list[dict[str, object]] | None:
        try:
            async with asyncio.timeout(self._read_timeout_s):
                read = await self._read(model)
        except Exception:  # noqa: BLE001 — an unreadable /slots degrades, never fails the call
            log.warning("llm.slot_read_failed", model=model, exc_info=True)
            return None
        busy = frozenset(i for i, s in _by_id(read).items() if _busy(s))
        self._busy_seen[model] = (self._clock(), busy)
        return read

    def recent_busy(self, model: str) -> frozenset[int]:
        """The slots this process's latest `/slots` read showed processing, when that read is
        under `BUSY_READ_TTL_S` old; else none. The slot map skips them for a new placement: a
        call it holds no claim for still runs there."""
        seen = self._busy_seen.get(model)
        if seen is None or self._clock() - seen[0] > BUSY_READ_TTL_S:
            return frozenset()
        return seen[1]

    async def _layout(self, model: str, pool: KvPool) -> list[dict[str, object]] | None:
        """A fresh read when it is this pool's layout, else None (unreadable or mismatched)."""
        read = await self._slots(model)
        if read is None:
            return None
        if layout_matches(pool, read):
            self._layout_seen[model] = self._clock()
            return read
        self._layout_seen.pop(model, None)
        return None

    async def _sized(self, model: str, pool: KvPool) -> KvPool:
        """`pool` at the size `model` is actually served with. A failed read keeps the catalog
        default: the smaller pool, so the guard errs toward evicting early, never overrunning."""
        if self._windows_loader is None or not pool.sizes:
            return pool
        model_id = local_catalog.id_for_served(model)
        if model_id is None:
            return pool
        cached = self._windows_cache
        if cached is not None and self._clock() - cached[0] < POOL_SIZE_TTL_S:
            return pool.resized(cached[1].get(model_id))
        try:
            windows = await self._windows_loader()
        except Exception:  # noqa: BLE001 — a settings hiccup must not fail the call
            log.warning("llm.pool_size_unread", model=model, exc_info=True)
            return pool
        self._windows_cache = (self._clock(), dict(windows))
        return pool.resized(windows.get(model_id))

    def _layout_recent(self, model: str) -> bool:
        seen = self._layout_seen.get(model)
        return seen is not None and self._clock() - seen < LAYOUT_TTL_S

    @contextlib.asynccontextmanager
    async def placed(
        self,
        model: str,
        pool: KvPool,
        role: SlotRole,
        *,
        slot: int | None,
        prompt_tokens: int,
        max_tokens: int,
        wait_s: float | None = None,
    ) -> AsyncIterator[Placement]:
        """Admit a call against its role's cap, make room for it in the pool in `slot` (the
        slot map's placement), and hold its projected cells as pending for as long as the
        caller is inside the block. With no slot the call is admitted and sent unpinned.

        Raises `SlotCapError` (permanent) before anything else when the call cannot fit its
        cap, and `KvPoolBusyError` (transient) when busy slots hold the room it needs for
        longer than `wait_s` (the guard's default when None)."""
        pool = await self._sized(model, pool)
        admission = admit(pool, role, prompt_tokens=prompt_tokens, max_tokens=max_tokens)
        if slot is None or not 0 <= slot < pool.n_slots:
            self._log_clamp(model, admission, prompt_tokens, max_tokens)
            yield Placement(None, admission.role, admission.max_tokens, prompt_tokens)
            return
        read = await self._slots(model)
        ticket = next(self._tickets)
        if read is not None and layout_matches(pool, read):
            self._layout_seen[model] = self._clock()
            await self._make_room(
                model,
                pool,
                admission,
                slot,
                prompt_tokens,
                read,
                ticket,
                self._wait_s if wait_s is None else wait_s,
            )
        elif read is None and self._layout_recent(model):
            # The layout matched moments ago, so the slot id is safe to send; only the
            # projection needs a read. The call is still recorded for the next decision.
            log.info("llm.slot_pinned_unread", model=model, role=str(admission.role))
            self._hold(
                model, slot, ticket, prompt_tokens + min(admission.max_tokens, BOOKED_OUTPUT_TOKENS)
            )
        else:
            if read is not None:
                self._layout_seen.pop(model, None)
                log.warning(
                    "llm.slot_layout_mismatch",
                    model=model,
                    live_slots=len(read),
                    pool_slots=pool.n_slots,
                )
            self._log_clamp(model, admission, prompt_tokens, max_tokens)
            yield Placement(None, admission.role, admission.max_tokens, prompt_tokens)
            return
        self._log_clamp(model, admission, prompt_tokens, max_tokens)
        key = (model, slot)
        stop = asyncio.Event()
        tender = (
            asyncio.create_task(
                self._tend(model, pool, slot, ticket, prompt_tokens + admission.max_tokens, stop)
            )
            if admission.max_tokens > BOOKED_OUTPUT_TOKENS
            else None
        )
        try:
            yield Placement(
                slot, admission.role, admission.max_tokens, prompt_tokens, model, ticket
            )
        finally:
            # The booking is released before the wait below, which a caller's own cancel can
            # end: a cancelled wait must not leave the finished call holding cells.
            stop.set()
            held = self._pending.get(key, {})
            held.pop(ticket, None)
            if not held:
                self._pending.pop(key, None)
            if tender is not None:
                tender.cancel()
                # `asyncio.wait`, not `await tender` under a suppress: that suppress also ate a
                # cancel aimed at the CALLER, so a turn its watchdog had ended ran on. The stop
                # flag ends a tender that missed its cancel at its next tick.
                try:
                    await asyncio.wait({tender}, timeout=TENDER_STOP_S)
                    if not tender.done():
                        log.warning("llm.slot_tender_lingered", model=model, slot=slot)
                        # Held until it ends: a pending task nothing references can be
                        # collected mid-await.
                        self._lingering.add(tender)
                        tender.add_done_callback(self._lingering.discard)
                finally:
                    self._out_of_room.discard((model, slot, ticket))

    async def _tend(
        self, model: str, pool: KvPool, slot: int, ticket: int, limit: int, stop: asyncio.Event
    ) -> None:
        """Keep `BOOKED_OUTPUT_TOKENS` of room ahead of a long generation in `slot`.

        It was placed booking only that much, and it grows a cell per token: each tick re-reads
        the pool, re-books the call at what it holds now plus the buffer, and evicts idle slots
        until that fits, as a new placement would. Until the slot is decoding its size says
        nothing (a prefill grows a batch at a time, and a request not yet picked up still shows
        the last occupant), so the booking is only ever raised. When no eviction can keep even
        `OUT_OF_ROOM_TOKENS` ahead, the call is marked out of room (`out_of_room`) so the router
        stops it cleanly before llama-server fails every busy request. A failed read or erase
        never ends the call: only a pool whose every other cell is held by busy work does.

        `stop` is set when the call leaves its block. It is checked as well as the task's cancel,
        because a cancel a read swallows would otherwise leave a tender re-booking and evicting
        for a call that has ended."""
        # The projection is conservative (a foreign prefill is charged up to 262k whatever its
        # size), and a stop cannot be taken back: the pool must read full on consecutive ticks.
        full_ticks = 0
        while not stop.is_set():
            await self._sleep(TEND_S)
            if stop.is_set():
                return
            try:
                read = await self._layout(model, pool)
                if read is None:
                    continue
                live = _by_id(read).get(slot, {})
                if not _busy(live) or _prefilling(live):
                    continue
                held = _held(live)
                # Never past where the call stops on its own (`limit`: prompt + its budget).
                booked = self._pending.get((model, slot), {}).get(ticket, 0)
                need = min(max(held + BOOKED_OUTPUT_TOKENS, booked), max(limit, booked))
                async with self._lock:
                    if stop.is_set():
                        return
                    self._hold(model, slot, ticket, need)
                    fits = await self._evict_until_fits(
                        model, pool, slot, need, read, self._clock() + TEND_ERASE_S
                    )
                    full = not fits and await self._no_room_left(model, pool, slot, limit)
                full_ticks = full_ticks + 1 if full else 0
                if full_ticks >= OUT_OF_ROOM_TICKS:
                    if stop.is_set():
                        return
                    self._out_of_room.add((model, slot, ticket))
                    log.warning("llm.slot_out_of_room", model=model, slot=slot, held=held)
                    return
                if not fits:
                    log.warning("llm.slot_tend_short", model=model, slot=slot, need=need)
            except Exception:  # noqa: BLE001 — tending is best effort; the call goes on
                log.warning("llm.slot_tend_failed", model=model, slot=slot, exc_info=True)

    async def _no_room_left(self, model: str, pool: KvPool, slot: int, limit: int) -> bool:
        """Whether even `OUT_OF_ROOM_TOKENS` more would overrun the pool once every idle slot
        were erased. A tend that fell short for any other reason (an erase refused or slow, a
        failed read, its deadline) leaves erasable slots, so it is retried next tick."""
        fresh = await self._layout(model, pool)
        if fresh is None:
            return False
        total, freeable = self._occupancy(model, pool, fresh, slot, 0)
        live = _by_id(fresh).get(slot, {})
        if not _busy(live):
            return False
        pending = self._pending_on(model, slot)
        # Measured without this call's own booking, which is what fell short.
        target = _charge(live, self._caps(model).get(slot, pool.max_cap), pending)
        others = total - target - sum(freeable.values())
        held = _held(live)
        return others + min(held + OUT_OF_ROOM_TOKENS, max(limit, held)) > pool.n_ctx

    def out_of_room(self, placement: Placement) -> bool:
        """Whether the pool can no longer hold this placed call's next tokens."""
        return placement.slot is not None and (
            (placement.model, placement.slot, placement.ticket) in self._out_of_room
        )

    @staticmethod
    def _log_clamp(model: str, admission: SlotAdmission, prompt_tokens: int, asked: int) -> None:
        if admission.clamped:
            log.info(
                "llm.slot_output_clamped",
                model=model,
                role=str(admission.role),
                prompt_tokens=prompt_tokens,
                asked=asked,
                sent=admission.max_tokens,
            )

    def _hold(self, model: str, slot: int, ticket: int, cells: int) -> None:
        self._pending.setdefault((model, slot), {})[ticket] = cells

    def _pending_on(self, model: str, slot: int) -> int:
        return max(self._pending.get((model, slot), {}).values(), default=0)

    def note_restored(self, model: str, slot: int, tokens: int) -> None:
        """A disk restore put `tokens` cells into `slot`; charge them until a read shows the
        slot's own size or this guard erases it."""
        self._restored[(model, slot)] = tokens

    def forget_restored(self, model: str) -> None:
        """The model was unloaded or reloaded: every restored slot of it is gone."""
        for key in [k for k in self._restored if k[0] == model]:
            del self._restored[key]

    def add_erase_listener(self, listener: Callable[[str, int], None]) -> None:
        self._erase_listeners.append(listener)

    def set_slot_view(
        self,
        source: Callable[[str], SlotView | None],
        refresh: Callable[[str], Awaitable[bool]] | None = None,
    ) -> None:
        self._view = source
        self._view_refresh = refresh

    async def _refresh_view(self, model: str) -> bool:
        """True when the view is fresh enough to erase by (or there is no remote view)."""
        if self._view_refresh is None:
            return True
        try:
            return await self._view_refresh(model)
        except Exception:  # noqa: BLE001 — no erase this pass; never a failed call
            return False

    def _spared_by_view(self, model: str, slot: int) -> bool:
        """The (fresh) view leaves `slot` out of its order: a call claims it or the keeper
        tends it, so it is not this guard's to erase."""
        view = self._slot_view(model)
        return view is not None and slot not in view.order

    def _slot_view(self, model: str) -> SlotView | None:
        if self._view is None:
            return None
        with contextlib.suppress(Exception):  # an ordering hint, never a failed call
            return self._view(model)
        return None

    def _caps(self, model: str) -> Mapping[int, int]:
        view = self._slot_view(model)
        return {} if view is None else view.caps

    def _eviction_order(
        self, model: str, pool: KvPool, slots: Sequence[Mapping[str, object]] = ()
    ) -> list[int]:
        live = _by_id(slots)
        extra = _extra_ids(pool, live)
        view = self._slot_view(model)
        if view is not None:
            return [*extra, *view.order]
        # No map to ask (the worker before its first placement, or the api unreachable): the
        # smaller cache is the cheaper loss, so the largest conversation is freed last.
        return [*extra, *sorted(range(pool.n_slots), key=lambda i: _held(live.get(i, {})))]

    async def reserve_restore(self, model: str, pool: KvPool, slot: int, need: int) -> int | None:
        """`fits`, and when it does, hold `need` cells on `slot` as pending in the SAME locked
        decision — so a placement deciding while the multi-second restore streams already
        counts it. Returns the ticket to pass to `end_restore`, or None when it does not fit
        (nothing held)."""
        pool = await self._sized(model, pool)
        async with self._lock:
            read = await self._layout(model, pool)
            if read is None:
                return None
            total, _freeable = self._occupancy(model, pool, read, slot, need)
            if total > pool.n_ctx:
                return None
            ticket = next(self._tickets)
            self._hold(model, slot, ticket, need)
            return ticket

    def end_restore(self, model: str, slot: int, ticket: int) -> None:
        """Release a restore's pending hold. A successful restore has called `note_restored`
        first, so the slot stays charged across the hand-over; a failed one frees the cells."""
        held = self._pending.get((model, slot), {})
        held.pop(ticket, None)
        if not held:
            self._pending.pop((model, slot), None)

    async def erase_for_restore(
        self,
        model: str,
        pool: KvPool,
        slot: int,
        ticket: int | None,
        *,
        still: Callable[[], bool] | None = None,
    ) -> bool:
        """Erase `slot` so the disk store can restore over what it holds — or, with no
        `ticket`, free an idle conversation slot (the idle timeout) — under the decision lock
        and off a fresh `/slots` read that must still show it idle with no call but the
        restore's own placed on it: the same discipline as an eviction's erase, so a turn that
        started on the slot meanwhile is never wiped. `still`, asked after that read with no
        await before the erase, is the caller's own last word (the slot map's: nobody claimed
        the slot meanwhile). Tells the erase listeners."""
        async with self._lock:
            read = await self._layout(model, pool)
            if read is None:
                return False
            others = {t for t in self._pending.get((model, slot), {}) if t != ticket}
            if _busy(_by_id(read).get(slot, {})) or others:
                return False
            if still is not None and not still():
                return False
            erased = await self._erase_one(model, slot)
            if erased is False:
                self._no_erase[model] = self._clock()
            if not erased:
                return False
            self._restored.pop((model, slot), None)
            for listener in self._erase_listeners:
                listener(model, slot)
            return True

    async def fits(self, model: str, pool: KvPool, slot: int, need: int) -> bool:
        """Whether writing `need` cells into idle `slot` keeps the pool within its size, judged
        like a placement: a fresh `/slots` read under the decision lock, this process's pending
        calls included. A writer outside the router — the disk prefix store's restores — asks
        here so it can never push the pool past `n_ctx` under a busy call. An unreadable or
        mismatched layout fits nothing."""
        pool = await self._sized(model, pool)
        async with self._lock:
            read = await self._layout(model, pool)
            if read is None:
                return False
            total, _freeable = self._occupancy(model, pool, read, slot, need)
            return total <= pool.n_ctx

    def _occupancy(
        self,
        model: str,
        pool: KvPool,
        slots: Sequence[Mapping[str, object]],
        target: int,
        need: int,
    ) -> tuple[int, dict[int, int]]:
        """Projected pool cells with this call placed, and what each idle non-target slot
        would free if erased."""
        total = 0
        freeable: dict[int, int] = {}
        live = _by_id(slots)
        caps = self._caps(model)
        for i in _ids(pool, live):
            slot = live.get(i, {})
            cap = caps.get(i, pool.max_cap)
            pending = self._pending_on(model, i)
            if "n_prompt_tokens" in slot:
                self._restored.pop((model, i), None)
            restored = self._restored.get((model, i), 0)
            if i == target:
                # This call replaces the slot's contents, but a busy occupant finishes first.
                current = _charge(slot, cap, pending) if _busy(slot) else pending
                total += max(current, need)
                continue
            # A restored-unused slot is charged its restored size, and stays erasable.
            projected = max(_charge(slot, cap, pending), restored)
            total += projected
            if not _busy(slot) and pending == 0 and projected > 0:
                freeable[i] = projected
        return total, freeable

    async def _make_room(
        self,
        model: str,
        pool: KvPool,
        admission: SlotAdmission,
        target: int,
        prompt_tokens: int,
        slots: Sequence[Mapping[str, object]],
        ticket: int,
        wait_s: float,
    ) -> None:
        """Wait until the pool can hold the call in `target`, freeing idle slots as needed,
        then record it as pending — all inside the lock, so the next decision already counts
        it."""
        deadline = self._clock() + wait_s
        # The read `placed` just made is reused when nothing else was deciding; after waiting
        # for the lock it may be stale (another call erased or placed), so it is read again.
        current: Sequence[Mapping[str, object]] | None = None if self._lock.locked() else slots
        need = _booked(prompt_tokens, admission)
        while True:
            async with self._lock:
                if current is None:
                    current = await self._layout(model, pool) or slots
                if await self._evict_until_fits(model, pool, target, need, current, deadline):
                    self._hold(model, target, ticket, need)
                    return
            if self._clock() >= deadline:
                raise KvPoolBusyError(
                    f"the {admission.role} call needs ~{need} cells of the {pool.n_ctx}-cell "
                    "pool, and busy slots hold them"
                )
            await self._sleep(self._poll_s)
            current = None

    def _cannot_erase(self, model: str) -> bool:
        since = self._no_erase.get(model)
        if since is None:
            return False
        if self._clock() - since < NO_ERASE_TTL_S:
            return True
        del self._no_erase[model]
        return False

    async def _erase_one(self, model: str, slot: int) -> bool | None:
        """True erased, False the server cannot erase at all (501), None not freed now."""
        try:
            async with asyncio.timeout(self._erase_timeout_s):
                return await self._erase(model, slot)
        except TimeoutError:
            # Abandoned here, possibly still queued server-side (module docstring).
            log.warning("llm.slot_erase_deferred", model=model, slot=slot)
        except Exception:  # noqa: BLE001 — a failed erase just frees nothing
            log.warning("llm.slot_erase_failed", model=model, slot=slot, exc_info=True)
        return None

    async def _evict_until_fits(
        self,
        model: str,
        pool: KvPool,
        target: int,
        need: int,
        slots: Sequence[Mapping[str, object]],
        deadline: float,
    ) -> bool:
        """Erase idle slots in eviction order until the projection fits.

        Each erase is preceded by its own `/slots` read, and goes ahead only if that read
        still shows the slot idle with nothing of ours placed on it — the read that chose it
        may be seconds old, and a slot the other process just started on must not be wiped.
        That includes jerv's warm slot, which ranks last: it is only ever erased off a read
        taken immediately before. An unreadable pool erases nothing. After every erase the pool is
        read again: the cells freed are whatever the server now reports, not what was
        promised."""
        tried: set[int] = set()
        while True:
            total, freeable = self._occupancy(model, pool, slots, target, need)
            if total <= pool.n_ctx:
                return True
            if self._cannot_erase(model):
                # Without `--slot-save-path` nothing can be erased; the engine purges idle
                # slots itself in its own order, which is worse but not a reason to refuse.
                return True
            slot = next(
                (
                    s
                    for s in self._eviction_order(model, pool, slots)
                    if s in freeable and s not in tried
                ),
                None,
            )
            if slot is None or self._clock() >= deadline:
                return False
            tried.add(slot)
            if not await self._refresh_view(model):
                return False
            fresh = await self._layout(model, pool)
            if fresh is None:
                return False
            slots = fresh
            total, freeable = self._occupancy(model, pool, slots, target, need)
            if total <= pool.n_ctx:
                return True
            if slot not in freeable or (slot < pool.n_slots and self._spared_by_view(model, slot)):
                continue
            erased = await self._erase_one(model, slot)
            if erased is False:
                self._no_erase[model] = self._clock()
                log.warning("llm.slot_erase_unsupported", model=model)
                return True
            if erased is None:
                continue
            self._restored.pop((model, slot), None)
            for listener in self._erase_listeners:
                listener(model, slot)
            log.info(
                "llm.slot_evicted",
                model=model,
                slot=slot,
                role=(self._slot_view(model) or SlotView((), {}, {})).roles.get(slot),
                tokens_freed=freeable[slot],
            )
            after = await self._layout(model, pool)
            slots = after if after is not None else [s for s in slots if s.get("id") != slot]
