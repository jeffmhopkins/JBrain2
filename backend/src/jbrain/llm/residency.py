"""Residency: the app is the single evictor of the unified-memory box, and it restores.

On a single unified-memory box (Strix Halo) every local model shares one RAM pool, so
loading one can require unloading others. The gateway (llama-swap) is configured to never
evict on its own (every model is a `swap: false` member) — this coordinator is the sole
evictor. Three duties:

  - `plan_load` (dry-run): compute what loading a model would cost RIGHT NOW — which
    resident models would be evicted to hold the free-RAM floor, and the projected
    footprint — with no side effects. The settings screen's "stage" preview calls this so
    the operator sees the eviction before committing the load.
  - `ensure_room` (on the local completion path, awaited by the router before each load)
    and `free_room` (the operator's deliberate load from the settings screen): make room
    for a model. If it wouldn't fit under the free-RAM floor, evict resident models until
    it does — the operator's PINS last (`llm_local_keep_loaded`), biggest-footprint first
    within each group. A model bigger than the whole floor
    still loads: it evicts everything and gets the box to itself. That is the whole
    paradigm: load any model, unload until it fits. The two differ only in bookkeeping —
    ensure_room records each eviction as a TRANSIENT displacement to restore at end of
    turn; free_room does NOT, because the operator's manual load is a deliberate change to
    the steady state, not a displacement to undo.
  - `schedule_restore` (fired at end of turn): put back what a transient displacement took.
    Every ensure_room eviction — plus a code session giving the coder the box, an image
    render freeing the LLMs — records the served names it removed (`note_evicted`), and
    restore reloads those as far as the budget allows, so the box drifts back to the steady
    state it had before the displacement rather than cold-loading on demand.

The keep-hot set is therefore mostly not a fixed pin — it's whatever was resident before the
last displacement, remembered and restored. A model the operator uses stays warm on its own
that way, and a deliberate manual load via free_room is left in place rather than proactively
displaced.

THERE IS NOW ALSO AN EXPLICIT PIN, and it exists because the restore above does not cover the
case that actually bit. On 2026-09-22 the operator loaded a 4.3 GB pet model from the settings
screen; that is `free_room`, which deliberately records nothing to restore (a manual load is a
steady-state change, not a displacement) — and the biggest-first ranking chose gpt-oss-120b,
59 GB of weights and a minute to reload, as the victim. Nothing brought it back, correctly,
because nothing was supposed to. The owner: *"I would rather keep OSS 120 loaded all the time
and then the Qwen models be able to hotswap first."*

Which model that is cannot be read off a size. Biggest-first was minimizing the number of
unloads, and the number of unloads is not the cost — the reload is, and it scales with exactly
the thing that ranking evicted first. But even ranking smallest-first would be a guess at
intent: shedding two small models to keep one big one is right here and wrong on a box whose
big model is the disposable one. So the operator says it, per-model, in the PWA, and pinned
models sort LAST among victims. Still victims, though: a pin is a last resort, not a lock, or
a load the operator explicitly asked for could be refused by a setting they have forgotten.

Best-effort throughout: a cloud-only or disabled box no-ops, and any gateway/meminfo hiccup
is swallowed and logged — residency housekeeping must never fail or slow a turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import box_events
from jbrain.host_metrics import read_memory_gb
from jbrain.llm import admission, gpu_guard, local_catalog
from jbrain.llm import engine as engines
from jbrain.llm.ledger import ReservationLedger
from jbrain.llm.local_gateway import STATE_READY, LocalGateway, LocalGatewayError
from jbrain.llm.local_weights import weights_size_gb
from jbrain.settings_store import RENDER_HOLD_NAME

log = structlog.get_logger()

# A box-wide critical section around the EVICTION DECISION and the evictions themselves —
# never a load. `ResidencyCoordinator` is a PER-PROCESS evictor, so the api and the worker
# each hold the free-RAM floor on their own — two loads in different processes can both read
# low memory, both skip eviction, and co-load past the floor (the deferred-video-vs-chat
# race). The lock serializes the deciding; the LOAD then runs unlocked, protected by the
# ledger's charge row instead — holding this key across a load is what self-deadlocked the
# box on 2026-08-23, because the charge takes the same key on a second pooled connection.
# Returns an async context manager; `None` (the default) means no locking —
# single-process/cloud/test callers keep the old behavior.
BoxLock = Callable[[], "contextlib.AbstractAsyncContextManager[None]"]
# The non-blocking form: yields whether the lock was taken. See `pg_box_try_lock`.
BoxTryLock = Callable[[], "contextlib.AbstractAsyncContextManager[bool]"]

# A fixed, arbitrary advisory-lock key shared by every process on the box (the api and the
# worker), so `pg_advisory_xact_lock` serializes their model loads against each other.
# The single default for "how much RAM stays out of the model budget". Mirrors
# `Settings.local_llm_free_ram_fraction`; the operator override rides the settings
# store and is threaded in via `fraction_loader`.
DEFAULT_FREE_RAM_FRACTION = 0.15

_BOX_LOCK_KEY = admission.BOX_LOCK_KEY

# How long a skipped restore waits before trying again. Long enough that whatever held the box
# has finished a model load (measured at 100-200 s here), short enough that the box is back in
# its remembered state within one idle stretch rather than at the next conversation.
RESTORE_RETRY_S = 240.0
# A model a render was promised back is retried soon and often when it does not fit yet: the
# render's memory leaves ComfyUI a few seconds after its /free answers. Past the tries it is an
# ordinary displaced model again.
OWED_TRIES = 8
OWED_RETRY_S = 15.0


def pg_box_lock(maker: async_sessionmaker[AsyncSession]) -> BoxLock:
    """A cross-process box lock backed by a Postgres transaction-level advisory lock — the
    one lock that spans the api and worker processes (an asyncio.Lock is per-process). The
    transaction-level variant auto-releases when the txn ends (even if the pooled connection
    is reused) and when the holding process dies, so a crash can never leak the lock. Held
    only across a model's eviction decision and unloads, which is seconds and infrequent —
    NEVER across a load: `ledger.charge` takes this same key on its own connection, so a
    holder that loads inside the lock refuses its own admission (the 2026-08-23 incident)."""

    @contextlib.asynccontextmanager
    async def _lock() -> AsyncIterator[None]:
        async with maker() as session, session.begin():
            await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _BOX_LOCK_KEY})
            yield

    return _lock


def pg_box_try_lock(maker: async_sessionmaker[AsyncSession]) -> BoxTryLock:
    """The non-blocking form, for background work that must never queue behind a load.

    `pg_try_advisory_xact_lock` returns immediately: it either takes the lock or says no. That
    is the right primitive for `_restore`, where blocking is actively wrong — "another process
    is changing the box's residency right now" is precisely the condition under which restoring
    to a REMEMBERED steady state is meaningless, because the state being remembered is already
    out of date. A background task that never blocks also cannot WAIT behind a load, which
    matters because `_restore` holds the per-process load lock while it runs and a chat turn
    waits on that.

    NOT BLOCKING IS ONLY HALF OF IT, and the half that is easy to get wrong: a task that never
    waits on this lock can still make everyone else wait, by holding it. That is why `_restore`
    releases it before it loads anything — see the comment there. Never hold this across a model
    load.

    Yields True if the lock was taken (and holds it for the block), False if it was not. A
    failure to reach the DB yields False as well — the caller skips, which for opportunistic
    work is the safe direction, unlike `pg_box_lock` where a DB outage must not fail a turn."""

    @contextlib.asynccontextmanager
    async def _try() -> AsyncIterator[bool]:
        # `acquired` is the marker for "we got past the lock query", and it is what keeps this
        # from swallowing the CALLER's failures: an exception raised inside the caller's block
        # arrives here through the `yield`, and catching it would both hide the real error and
        # raise `generator didn't stop after throw()` at the second yield. Only a failure
        # BEFORE the lock was decided means "DB unreachable, skip".
        acquired: bool | None = None
        try:
            async with maker() as session, session.begin():
                acquired = bool(
                    await session.scalar(
                        text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": _BOX_LOCK_KEY}
                    )
                )
                yield acquired
                return
        except Exception as exc:  # noqa: BLE001 — unreachable DB → skip, don't guess
            if acquired is not None:
                raise
            log.warning("residency.box_try_lock_unavailable", error=repr(exc))
        yield False

    return _try


# Loads the live per-model context-window overrides (catalog id → tokens), so the memory
# budget sizes each model's KV against the window it actually serves.
WindowsLoader = Callable[[], Awaitable[Mapping[str, int]]]
# Reads the operator's live free-RAM floor override (fraction kept free), or None to use the
# construction-time config default. Called before every load so a settings-screen change
# takes effect with no restart; a read failure or junk value degrades to the config default.
FractionLoader = Callable[[], Awaitable[float | None]]
# The operator's keep-resident pins (catalog ids). See `LLM_LOCAL_KEEP_LOADED_KEY`.
KeepLoadedLoader = Callable[[], Awaitable[set[str]]]
# Reads the served-model names code mode has reserved the box for (empty when code mode is
# off) — jcode's own executor + planner. While non-empty, `ensure_room` refuses to load any
# model NOT in the set (unless it's already resident) — code mode owns the box, so nothing
# evicts its models and no contending big model co-loads past physical RAM. Read before every
# load so toggling code mode takes effect with no restart; a read failure degrades to empty
# (not held), never blocking a load on a housekeeping hiccup.
HoldLoader = Callable[[], Awaitable[frozenset[str]]]
# Notified with a served name when this coordinator drops that model's primed KV prefix
# (an eviction, or a bare reload on restore). Synchronous and best-effort — see
# `ResidencyCoordinator._prefix_lost`.
PrefixLostHook = Callable[[str], None]


class ResidencyError(Exception):
    """A deliberate refusal to load a model — distinct from the best-effort housekeeping
    errors that are swallowed. Raised when a model can't physically fit the box even after
    evicting everything (its footprint alone exceeds total RAM): loading it would drive the
    box into an out-of-memory hard-freeze, so the load is refused rather than attempted. The
    caller surfaces it (a 409 on the manual load, a failed completion on the router path)."""


@dataclass(frozen=True)
class EvictionPlan:
    """What loading `target` (a served name) would cost right now — computed from the live
    gateway + memory reading, with NO side effects. Shared by the dry-run preview and the
    two eviction paths, so the preview is exactly what the load will do."""

    target: str
    # Served names that would be evicted, unpinned first and biggest-footprint within each
    # group, to hold the free-RAM
    # floor after `target` is resident. Empty when it fits (or is already resident).
    victims: tuple[str, ...]
    # Measured used memory now (GiB), and the projected used after the load + evictions.
    resident_gb: float
    projected_gb: float
    # The TARGET's own footprint (GiB) — weights + KV, independent of what else is resident.
    # Distinct from `projected_gb` (the whole box after the load): the device-memory guard
    # needs the cost of this one model to judge whether its allocation is running away.
    # 0.0 when already resident (nothing is about to be allocated).
    target_gb: float
    # The free-RAM floor: used memory must stay at/under this (total * (1 - free_fraction)).
    ceiling_gb: float
    total_gb: float
    # Loads with no eviction (fits under the floor, or already resident).
    fits: bool
    # Even evicting every candidate leaves it over the floor — it takes the box alone.
    over: bool
    # Even evicting everything, the model's footprint exceeds TOTAL RAM: it physically can't
    # fit and loading it would OOM-crash the box. The load must be refused, not attempted.
    over_box: bool
    already_resident: bool


@dataclasses.dataclass(frozen=True, slots=True)
class ResidencyWiring:
    """Every switch the coordinator reads, as one explicit object.

    None is still a legal value for most of these — it means a documented fallback, and the
    comments on each field say which. What is no longer legal is LEAVING ONE OUT. These were
    optional keyword arguments, and the inventory found two coordinators quietly missing
    switches the other had: `router._default_residency` carried no `hold_loader`, so
    `_held_names()` returned an empty set and empty means ADMIT EVERYTHING, and the worker's
    carried no `auto_restore_loader` at all. An operator control was therefore enforced on one
    instance of the gate and invisible on another, with nothing in the type system objecting.

    Closing those two instances (c76288f) did not close the class: an omitted switch still
    compiled. Here it does not. Production must name EVERY field, so the next half-wired gate
    is a pyright error rather than a behavior difference nobody sees. Tests and cloud-only
    builds say `inert()` and mean it out loud."""

    # Per-model context windows and llama-server slot counts (catalog id -> -c / -np), read
    # live so an operator override sizes the eviction budget. KV is linear in both, so a
    # coordinator reading the catalog default plans against the wrong number.
    windows_loader: WindowsLoader | None
    slots_loader: WindowsLoader | None
    models_dir: str
    # Inert on a cloud-only box (no local hosting): ensure_room/restore no-op.
    enabled: bool
    # The config-default floor, with `fraction_loader` the live operator override that wins
    # per load. Required rather than defaulted because it silently WAS 0.25 against a config
    # of 0.15 — reserving 30 GiB instead of 18.2 on this box, one of the eight disagreeing
    # memory budgets recorded in docs/reference/MODEL_ACCESS_INVENTORY.md, "The eight
    # uncoordinated budgets" — where this constructor default was budget #4. Required here
    # is what removes it from that list.
    free_ram_fraction: float
    fraction_loader: FractionLoader | None
    # The operator's keep-resident pins, read live. Absent -> nothing pinned, which ranks
    # victims purely by footprint, the behavior before pins existed.
    keep_loaded_loader: KeepLoadedLoader | None
    # Code mode's box reservation: while held, ensure_room refuses to load any other
    # non-resident model. Absent loader -> nothing held -> admit everything.
    hold_loader: HoldLoader | None
    # The operator's end-of-turn RESTORE switch. Absent -> on, the long-standing behavior.
    auto_restore_loader: Callable[[], Awaitable[bool]] | None
    # Cross-process serialization of the eviction decision (never the load — see pg_box_lock).
    # None -> evict only, client triggers the load.
    box_lock: BoxLock | None
    # The non-blocking form, used ONLY by `_restore`. None → restore runs unserialized, which
    # is today's behavior and is what a DB-less build gets.
    box_try_lock: BoxTryLock | None
    # Fired when this coordinator drops a model's primed KV prefix (WarmKeeper's memo).
    on_prefix_lost: PrefixLostHook | None
    # Reads the iGPU's DEVICE memory (GTT). None -> the prior unguarded behavior.
    gpu_probe: gpu_guard.GpuMemProbe | None
    # THIS process's reservation ledger — the same instance the gateway charges through.
    # Wired, `_plan` decides evictions with the ledger's own arithmetic (declared rows,
    # min-ed with the measurement), so "whom must I evict" and "will the charge admit"
    # are one calculation. None (DB-less CLIs, cloud-only, tests) falls back to the
    # measured+predicted planner — the last place that duplicate survives (L3).
    ledger: ReservationLedger | None
    # The active (EFFECTIVE) on-box engine (`llm_local_engine_effective`), read per decision.
    # Only that engine's models are loaded or restored: the other engine's gateway is down, so a
    # load of its model can only fail after this coordinator has already evicted something
    # for it (FLASH_NEXT_ENGINE_PLAN §4d). None -> every catalog model is admissible, the
    # behavior before a second engine existed.
    engine_loader: Callable[[], Awaitable[engines.Engine]] | None
    # The cross-process local-admission gate (`jbrain.llm.drain.AdmissionGate.wait_open`),
    # closed while an engine switch drains: every admission waits for it, then refuses with a
    # `LocalAdmissionClosedError`. None -> always open (tests, CLIs).
    admission_gate: Callable[[], Awaitable[bool]] | None

    @classmethod
    def inert(
        cls,
        *,
        windows_loader: WindowsLoader | None = None,
        slots_loader: WindowsLoader | None = None,
        models_dir: str = "",
        enabled: bool = False,
        free_ram_fraction: float = DEFAULT_FREE_RAM_FRACTION,
        fraction_loader: FractionLoader | None = None,
        keep_loaded_loader: KeepLoadedLoader | None = None,
        hold_loader: HoldLoader | None = None,
        auto_restore_loader: Callable[[], Awaitable[bool]] | None = None,
        box_lock: BoxLock | None = None,
        box_try_lock: BoxTryLock | None = None,
        on_prefix_lost: PrefixLostHook | None = None,
        gpu_probe: gpu_guard.GpuMemProbe | None = None,
        ledger: ReservationLedger | None = None,
        engine_loader: Callable[[], Awaitable[engines.Engine]] | None = None,
        admission_gate: Callable[[], Awaitable[bool]] | None = None,
    ) -> ResidencyWiring:
        """A gate wired to do nothing, for tests and cloud-only builds. Named rather than
        implied: production code may not call this, and a guard test holds that."""
        return cls(
            windows_loader=windows_loader,
            slots_loader=slots_loader,
            models_dir=models_dir,
            enabled=enabled,
            free_ram_fraction=free_ram_fraction,
            fraction_loader=fraction_loader,
            keep_loaded_loader=keep_loaded_loader,
            hold_loader=hold_loader,
            auto_restore_loader=auto_restore_loader,
            box_lock=box_lock,
            box_try_lock=box_try_lock,
            on_prefix_lost=on_prefix_lost,
            gpu_probe=gpu_probe,
            ledger=ledger,
            engine_loader=engine_loader,
            admission_gate=admission_gate,
        )


class ResidencyCoordinator:
    """The box's sole model evictor and restorer. One instance lives on app.state: the
    router awaits `ensure_room` before every local completion, the settings screen calls
    `plan_load`/`free_room` for its stage-preview and manual load, and the chat endpoint
    (plus the code power-off and image render paths) fires `schedule_restore` when a turn
    finishes. The set to restore is remembered dynamically — the models evicted since the
    last restore (`note_evicted`)."""

    def __init__(self, gateway: LocalGateway, wiring: ResidencyWiring) -> None:
        self._gateway = gateway
        # Reads the iGPU's DEVICE memory (GTT) so a load is budgeted and watched against the
        # pool it actually allocates from, not just system RAM. None (tests, cloud-only, a box
        # with no amdgpu) keeps the prior unguarded behavior — see `_guarded_load`.
        self._gpu_probe = wiring.gpu_probe
        # Inert on a cloud-only box (no local hosting): ensure_room/restore no-op and nothing
        # is ever recorded. Mirrors settings.local_llm_enabled.
        self._enabled = wiring.enabled
        self._windows_loader = wiring.windows_loader
        # Per-model llama-server slot counts (catalog id → -np). A second slot doubles the
        # model's KV, so the eviction budget must see it — sized like windows, read live.
        self._slots_loader = wiring.slots_loader
        self._models_dir = wiring.models_dir
        # The config-default floor. The live operator override (fraction_loader) wins over it
        # per load when wired and valid; this is the fallback when there's no override, no
        # loader, or the read fails — so the budget always has a floor.
        self._free_ram_fraction = wiring.free_ram_fraction
        self._fraction_loader = wiring.fraction_loader
        self._keep_loaded_loader = wiring.keep_loaded_loader
        # When code mode holds the box, this loads the reserved coder's served name ("" when
        # code mode is off). While held, `ensure_room` refuses to load any other non-resident
        # model, so nothing evicts the coder or co-loads a second large model past physical RAM.
        self._hold_loader = wiring.hold_loader
        # The operator's end-of-turn RESTORE switch (Settings → LLM), read live so a flip
        # applies with no restart. Off means the box stops putting back what a displacement
        # took — models come back only when a turn actually needs them. It exists because a
        # restore is a model load the owner did not ask for at that moment, and while
        # diagnosing the box "nothing loads unless I say so" has to be reachable from the
        # PWA. Absent loader → on, the long-standing behavior.
        self._auto_restore_loader = wiring.auto_restore_loader
        # Cross-process serialization of the eviction decision (pg_box_lock in production).
        # None → single-process behavior: evict only, and let the client trigger the load.
        # Set → decide+evict under the lock, then load OUTSIDE it; the ledger's charge row
        # is what a concurrent process's plan sees (holding the lock across the load is the
        # self-deadlock of 2026-08-23 — charge takes the same key on its own connection).
        self._box_lock = wiring.box_lock
        # Restore's own lock. Deliberately a DIFFERENT primitive from `_box_lock`: restore must
        # skip rather than queue, so it can neither convoy behind a load nor act on a steady
        # state that another process is in the middle of changing.
        self._box_try_lock = wiring.box_try_lock
        # Served names evicted (by us or by another displacement) and awaiting restore. The
        # box's remembered steady state minus whatever currently holds the RAM. Bounded by the
        # provisioned model count; entries clear as they reload or are attempted.
        self._displaced: set[str] = set()
        # Displaced by a render the owner approved, so restored even with auto-restore off.
        self._owed: set[str] = set()
        self._owed_tries = 0
        # Strong refs to the in-flight restore so the loop doesn't GC it mid-load (asyncio
        # holds only weak refs). At most one runs at a time — a fresh schedule while one is in
        # flight is dropped (the running one already restores the whole set), which coalesces a
        # multi-image turn's repeated displacements into a single end-of-turn restore.
        self._tasks: set[asyncio.Task[None]] = set()
        # The process's reservation ledger, for the one-arithmetic eviction plan. None keeps
        # the measured+predicted fallback (DB-less CLIs, cloud-only, tests).
        self._ledger = wiring.ledger
        # Called with a served name whenever this coordinator does something that DROPS that
        # model's primed KV prefix — an eviction, or a bare reload during restore. WarmKeeper
        # registers it to clear its "already primed" memo.
        #
        # Without this the keeper only notices a lost prime when it happens to OBSERVE the
        # model missing from `running()` on a tick. An evict and its end-of-turn restore that
        # both land inside one 60s interval — an image render, a code-mode toggle — are
        # invisible to it: the memo stays set, the keeper reports settled, and the owner's next
        # jerv message pays the full cold prefill IN THE FOREGROUND. This hook is the missing
        # edge, and it is a callback rather than a direct call so residency keeps knowing
        # nothing about personas or priming.
        self._on_prefix_lost = wiring.on_prefix_lost
        self._engine_loader = wiring.engine_loader
        self._admission_gate = wiring.admission_gate

    async def _wait_admission(self) -> None:
        """Wait out a closed local-admission gate (an engine switch draining), raising
        `LocalAdmissionClosedError` if it stays closed — before any eviction or load."""
        if self._admission_gate is not None:
            await self._admission_gate()

    async def _active_engine(self) -> engines.Engine | None:
        """The active engine, or None when this coordinator is not engine-aware. A failed read
        is the standard engine: a settings hiccup must not refuse every local load."""
        if self._engine_loader is None:
            return None
        active: engines.Engine = engines.DEFAULT_ENGINE
        with contextlib.suppress(Exception):
            active = await self._engine_loader()
        return active

    async def _off_engine(self, served_model: str) -> engines.Engine | None:
        """The engine `served_model` belongs to when that is NOT the active one, else None.

        None also for a name outside the catalog (nothing to say about it)."""
        active = await self._active_engine()
        model = local_catalog.get_by_served(served_model)
        if active is None or model is None:
            return None
        own = engines.parse(model.engine)
        return own if own != active else None

    async def _for_active(self, served_model: str) -> str:
        """The model a completion for `served_model` actually needs on the active engine
        (FLASH_NEXT_ENGINE_PLAN §4c). While Flash-Next serves, a request still naming
        gpt-oss-120b must make room for Flash-Next — never evict it, which is the only model
        loaded, so the old name can be served. Unmappable names come back unchanged and are
        refused by `_refuse_off_engine`."""
        active = await self._active_engine()
        if active is None:
            return served_model
        return local_catalog.remap_for_engine(served_model, active) or served_model

    async def _refuse_off_engine(self, served_model: str) -> None:
        """Raise ResidencyError before any eviction when `served_model` belongs to the engine
        that is not running. Evicting for it would cost a resident model and then fail the load
        anyway, because the active gateway's config does not name it."""
        own = await self._off_engine(served_model)
        if own is not None:
            other: engines.Engine = next(e for e in engines.ENGINES if e != own)
            raise ResidencyError(engines.blocked_reason(own, other))

    def _prefix_lost(self, served_model: str) -> None:
        """Signal that `served_model`'s primed prefix is gone. Best-effort and synchronous —
        a listener that raises must never break an eviction."""
        if self._on_prefix_lost is None:
            return
        try:
            self._on_prefix_lost(served_model)
        except Exception:  # noqa: BLE001 — a notification hiccup is not an eviction failure
            log.warning("residency.prefix_lost_hook_failed", model=served_model, exc_info=True)

    def note_evicted(self, served_names: Iterable[str]) -> None:
        """Record models an external displacement (a code session, an image render) unloaded,
        so the next restore puts them back. Only known catalog models are tracked — an
        unrecognized served name can't be sized or reloaded, so it's ignored. Cheap and
        synchronous; a no-op on a disabled box."""
        if not self._enabled:
            return
        for name in served_names:
            if local_catalog.get_by_served(name) is not None:
                self._displaced.add(name)
                self._prefix_lost(name)

    def give_back(self, served_names: Iterable[str]) -> None:
        """Restore what a render the owner approved unloaded, whatever the auto-restore switch
        says: the owner gave those models up for one render on the promise they come back."""
        names = [n for n in served_names if local_catalog.get_by_served(n) is not None]
        self.note_evicted(names)
        self._owed.update(names)
        self._owed_tries = 0
        self.schedule_restore()

    def schedule_restore(self) -> None:
        """Fire-and-forget restore of the displaced set. Non-blocking so it overlaps the next
        turn rather than delaying the reply that just streamed. No-op when disabled, when
        nothing is displaced, or when a restore is already in flight."""
        if not self._enabled or self._tasks:
            return
        if not self._displaced:
            return
        task = asyncio.create_task(self._restore())
        self._tasks.add(task)
        task.add_done_callback(self._forget_task)

    def _forget_task(self, task: asyncio.Task[None]) -> None:
        """Drop a finished background task, and SAY SO if it failed.

        A bare `self._tasks.discard` left the exception unretrieved, so a restore that died —
        an unreachable database at the lock, a bug in the plan — surfaced only as asyncio's
        "Task exception was never retrieved" at garbage-collection time, in a log nobody
        correlates with the box quietly no longer restoring anything."""
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.warning("residency.restore_task_failed", error=repr(exc))

    async def _auto_restore(self) -> bool:
        """The live end-of-turn restore switch. Defaults to ON when no loader is wired or the
        read fails: a settings-store hiccup must not silently leave the box refusing to drift
        back to its steady state."""
        if self._auto_restore_loader is None:
            return True
        with contextlib.suppress(Exception):
            return await self._auto_restore_loader()
        return True

    async def _windows(self) -> Mapping[str, int]:
        """Live per-model context-window overrides (catalog id → tokens); empty when no loader
        is wired or the read fails, so the budget falls back to catalog defaults."""
        if self._windows_loader is None:
            return {}
        with contextlib.suppress(Exception):
            return await self._windows_loader()
        return {}

    async def _slots(self) -> Mapping[str, int]:
        """Live per-model slot counts (catalog id → -np); empty when no loader is wired or the
        read fails, so the budget falls back to a single slot (no KV multiplier)."""
        if self._slots_loader is None:
            return {}
        with contextlib.suppress(Exception):
            return await self._slots_loader()
        return {}

    async def _fraction(self) -> float:
        """The live free-RAM floor (fraction kept free): the operator's stored override when
        wired and valid, else the construction-time config default. Read per-plan so a
        settings-screen change applies to the next load without a restart; a missing loader,
        a read failure, or a junk value (not in (0, 1)) all degrade to the config default —
        the budget must never lose its floor."""
        if self._fraction_loader is None:
            return self._free_ram_fraction
        with contextlib.suppress(Exception):
            override = await self._fraction_loader()
            if override is not None and 0.0 < override < 1.0:
                return override
        return self._free_ram_fraction

    async def _pinned_served(self) -> frozenset[str]:
        """The SERVED names the operator pinned as keep-resident, translated from the catalog
        ids the settings screen stores. Read per-plan so a toggle applies to the next load.

        Any hiccup degrades to empty — a pin is a preference about which model goes first, and
        a settings read that failed must not be able to block an eviction the box needs to
        make room. The cost of degrading is that one load ranks by footprint alone, which is
        what every load did before pins existed."""
        if self._keep_loaded_loader is None:
            return frozenset()
        with contextlib.suppress(Exception):
            ids = await self._keep_loaded_loader()
            served = {m.served_model for mid in ids if (m := local_catalog.get(mid)) is not None}
            return frozenset(served)
        return frozenset()

    async def _held_names(self) -> frozenset[str]:
        """The served-model names code mode has reserved the box for, or an empty set (not
        held). Read per-load so toggling code mode applies immediately; any hiccup degrades to
        empty — a housekeeping failure must never block a legitimate load (best-effort, like the
        rest of this coordinator)."""
        if self._hold_loader is None:
            return frozenset()
        with contextlib.suppress(Exception):
            names = await self._hold_loader()
            if names:
                return frozenset(names)
        return frozenset()

    def _note_if_not_ready(self, served_model: str, at: str) -> None:
        """Narrate an admission skipped for a model that is NOT ready.

        MEASUREMENT, not a behavior change. Both places this coordinator concludes "already
        resident" read that from `/running`, and llama-swap lists a model it is STOPPING there
        (`local_gateway._parse_running_states`). So either skip can fire for a model on its way
        out — after which the completion reaches llama-swap, which relaunches it with no
        admission, no device guard and no `box_events` row. That is the shape of the incident on
        2026-08-21: a model the owner had unloaded served an hourly sweep an hour later, and no
        load was ever recorded.

        `at` distinguishes the skips because they have different reach: `fast_path` runs only
        when a box lock is wired, `plan` runs on every path, and `hold` runs only while code
        mode owns the box — a third short-circuit reading the same `/running`, and one an
        earlier version of this docstring missed by claiming there were two.

        Best-effort throughout — a gateway
        that reports no state must not turn housekeeping into a failure, and an unknown state is
        never read as ready."""
        state = ""
        with contextlib.suppress(Exception):
            state = self._gateway.state_of(served_model)
        if state and state != STATE_READY:
            log.warning("residency.short_circuit_not_ready", model=served_model, state=state, at=at)

    async def _footprint(
        self, served_model: str, windows: Mapping[str, int], slots: Mapping[str, int]
    ) -> float:
        """A resident model's unified-memory footprint (GiB) at its served window and slot
        count — measured weights + KV (a second slot doubles the KV). 0.0 for a served name
        outside the catalog: we can't size it, so it never drives (or blocks) an eviction."""
        model = local_catalog.get_by_served(served_model)
        if model is None:
            return 0.0
        window = windows.get(model.id, model.context_window)
        n_slots = model.served_slots(slots)
        disk = weights_size_gb(self._models_dir, model.id) if self._models_dir else None
        return local_catalog.footprint_gb(model, window, disk_gb=disk, slots=n_slots)

    async def _plan(self, served_model: str, *, narrate_skip: bool = False) -> EvictionPlan | None:
        """Compute what loading `served_model` would cost right now — the eviction plan —
        with no side effects. None when disabled or nothing about capacity can be read.
        Shared by plan_load (dry-run) and the two eviction paths, so the preview matches
        what the load does.

        With a ledger wired this runs `admission.admit` over the ledger's own pools and
        rows — the SAME arithmetic the charge inside the load will apply — so the evict
        verdict and the admission verdict cannot disagree. The measured+predicted planner
        below survives only as the fallback for a build with no ledger (and for a ledger
        read that fails): it reads whole-box used memory and adds a predicted footprint,
        which double-counts the box's ~10 GB of non-model overhead against the headroom and
        is why it evicted gpt-oss for a pair of models the ledger's terms had room for
        (2026-08-23)."""
        if not self._enabled:
            return None
        if self._ledger is not None:
            try:
                plan = await self._plan_ledger(served_model, narrate_skip=narrate_skip)
                if plan is not None:
                    return plan
            except Exception as exc:  # noqa: BLE001 — dry-run: degrade to the fallback, never raise
                log.warning("residency.ledger_plan_failed", model=served_model, error=repr(exc))
        return await self._plan_measured(served_model, narrate_skip=narrate_skip)

    async def _plan_ledger(self, served_model: str, *, narrate_skip: bool) -> EvictionPlan | None:
        """The one-arithmetic plan: simulate evictions until `admission.admit` says yes.

        Victims are ranked unpinned-first, then biggest-first by what the ledger actually
        holds for them (their charged declaration; a resident model with no row — a foreign
        one — falls back to the catalog prediction), and each simulated eviction removes the
        victim's rows and credits its size back to the measured term, so both estimates see
        the room the unload will really free. The operator's free-RAM headroom (Settings →
        LLM) folds in as extra host reserve — never below admission's own floor — so the
        knob keeps meaning what the screen says while the arithmetic stays the ledger's."""
        assert self._ledger is not None
        running = await self._gateway.running()
        host, device = await self._ledger.pools()
        total_gb = host.total_gb
        if total_gb is None:
            return None  # no capacity reading — can't project blindly (fallback may know more)
        rows = await self._ledger.live()
        charged_host = admission.charged_gb(rows, admission.Layer.HOST)
        fraction = await self._fraction()
        # PHYSICAL infeasibility is judged against admission's OWN reserve, before the
        # operator floor folds in below. `over_box` means "would crash the box, never load
        # it" — permanent, rendered as such on the settings screen — so it must carry the
        # same meaning the charge's INFEASIBLE does. A generous floor (the knob accepts up
        # to 0.5) must only ever make a plan `over` (evict more / let the charge decide),
        # never turn a model that physically fits into one the box claims cannot exist.
        physical_usable = total_gb - host.reserve_gb  # admission's own reserve, pre-floor
        floor_gb = max(host.reserve_gb, total_gb * fraction)
        host = dataclasses.replace(host, reserve_gb=floor_gb)
        ceiling = total_gb - floor_gb
        if served_model in running:
            if narrate_skip:
                self._note_if_not_ready(served_model, "plan")
            return EvictionPlan(
                target=served_model,
                victims=(),
                resident_gb=charged_host,
                projected_gb=charged_host,
                target_gb=0.0,  # already resident: nothing more gets allocated
                ceiling_gb=ceiling,
                total_gb=total_gb,
                fits=True,
                over=False,
                over_box=False,
                already_resident=True,
            )
        model = local_catalog.get_by_served(served_model)
        if model is None:
            # Outside the catalog it can't be declared or sized; mirror the fallback planner:
            # it never drives (or blocks) an eviction, and the charge inside the load is a
            # no-op for it too.
            return EvictionPlan(
                target=served_model,
                victims=(),
                resident_gb=charged_host,
                projected_gb=charged_host,
                target_gb=0.0,
                ceiling_gb=ceiling,
                total_gb=total_gb,
                fits=True,
                over=False,
                over_box=False,
                already_resident=False,
            )
        windows = await self._windows()
        slots = await self._slots()
        window = windows.get(model.id, model.context_window)
        n_slots = model.served_slots(slots)
        # The exact declaration `LocalGatewayClient._reservation` will charge for this load.
        host_need, device_need = local_catalog.declared_gb(model, window, slots=n_slots)
        request = admission.Reservation(
            instance_id="dry-run",
            served_model=served_model,
            phase=admission.Phase.PLANNED,
            host_gb=host_need,
            device_gb=device_need,
        )
        # Physical feasibility, on the UNFLOORED pools (admission's own reserve): the
        # same test `ledger.charge` will apply. Decided before any eviction is planned,
        # so a model no unload can ever fit refuses without costing a resident one.
        device_usable = (
            device.total_gb - device.reserve_gb
            if device.total_gb is not None and device.total_gb > 0
            else None
        )
        if host_need > physical_usable or (
            device_usable is not None and device_need > device_usable
        ):
            return EvictionPlan(
                target=served_model,
                victims=(),
                resident_gb=charged_host,
                projected_gb=charged_host + host_need,
                target_gb=host_need,
                ceiling_gb=ceiling,
                total_gb=total_gb,
                fits=False,
                over=True,
                over_box=True,
                already_resident=False,
            )
        # Eviction candidates: UNPINNED first, and biggest-first within each group by what
        # evicting them actually releases. The pin is the whole ranking change — see
        # `_pinned_served` — and it sorts ahead of the footprint rather than replacing it, so
        # an unpinned box ranks exactly as it always did.
        pinned = await self._pinned_served()
        candidates: list[tuple[int, float, float, str]] = []
        for served in running:
            if served == served_model:
                continue
            row_host = sum(r.host_gb for r in rows if r.served_model == served)
            row_device = sum(r.device_gb for r in rows if r.served_model == served)
            if row_host <= 0.0 and row_device <= 0.0:
                # Resident with no charge — a foreign model. Its unload frees measured
                # memory only, sized by the catalog prediction (0.0 for an unknown name,
                # which keeps it out of the ranking, same as the fallback planner).
                row_host = row_device = await self._footprint(served, windows, slots)
            candidates.append((1 if served in pinned else 0, -row_host, -row_device, served))
        candidates.sort()
        victims: list[str] = []
        sim_rows = list(rows)
        sim_host, sim_device = host, device
        freed_host = freed_device = 0.0
        decision = admission.admit(request, sim_rows, host=sim_host, device=sim_device)
        for _pin, neg_host, neg_device, served in candidates:
            if decision.admitted:
                break
            # A floored-reserve INFEASIBLE is NOT a physical one (that returned above): a
            # model bigger than the operator's floor evicts everything and takes the box
            # alone — the paradigm the module docstring promises — so the loop runs on.
            victims.append(served)
            sim_rows = [r for r in sim_rows if r.served_model != served]
            freed_host += -neg_host
            freed_device += -neg_device
            if host.measured_free_gb is not None:
                sim_host = dataclasses.replace(
                    host, measured_free_gb=host.measured_free_gb + freed_host
                )
            if device.measured_free_gb is not None:
                sim_device = dataclasses.replace(
                    device, measured_free_gb=device.measured_free_gb + freed_device
                )
            decision = admission.admit(request, sim_rows, host=sim_host, device=sim_device)
        return EvictionPlan(
            target=served_model,
            victims=tuple(victims),
            resident_gb=charged_host,
            projected_gb=charged_host
            - sum(r.host_gb for r in rows if r.served_model in set(victims))
            + host_need,
            target_gb=host_need,
            ceiling_gb=ceiling,
            total_gb=total_gb,
            fits=decision.admitted and not victims,
            over=not decision.admitted,
            over_box=False,  # the physical test returned above; the floor never means this
            already_resident=False,
        )

    async def _plan_measured(
        self, served_model: str, *, narrate_skip: bool = False
    ) -> EvictionPlan | None:
        """The FALLBACK plan for a build with no ledger: measured whole-box used memory plus
        a predicted footprint, against the free-RAM floor. Kept only because a DB-less
        process has no rows to admit against; wherever a ledger exists, `_plan_ledger`
        answers. Ranks victims unpinned first, then biggest-footprint: freeing the room
        costs the fewest
        evictions and spares the tiny models (evict one big model, not several small
        ones)."""
        running = await self._gateway.running()
        mem = read_memory_gb()
        if mem is None:
            return None
        total, used = mem
        ceiling = total * (1.0 - await self._fraction())  # keep used at/under this
        windows = await self._windows()
        slots = await self._slots()
        if served_model in running:
            # Only when this plan is about to SKIP a real admission. `plan_load` shares this
            # method for the settings screen's stage preview, which admits nothing and says so
            # ("No side effects") — narrating there would count an operator opening the preview
            # as a skipped admission, in the very counter the next wave reads to decide whether
            # the stale-residency read is real.
            if narrate_skip:
                self._note_if_not_ready(served_model, "plan")
            return EvictionPlan(
                target=served_model,
                victims=(),
                resident_gb=used,
                projected_gb=used,
                target_gb=0.0,  # already resident: nothing more gets allocated
                ceiling_gb=ceiling,
                total_gb=total,
                fits=True,
                over=False,
                over_box=False,
                already_resident=True,
            )
        target_gb = await self._footprint(served_model, windows, slots)
        predicted = used + target_gb
        if predicted <= ceiling:  # fits alongside what's resident — evict nothing
            return EvictionPlan(
                target=served_model,
                victims=(),
                resident_gb=used,
                projected_gb=predicted,
                target_gb=target_gb,
                ceiling_gb=ceiling,
                total_gb=total,
                fits=True,
                over=False,
                over_box=False,
                already_resident=False,
            )
        # Rank eviction candidates UNPINNED first, then biggest-footprint first within each
        # group (a generator with `await` can't be sorted directly — build the list, then
        # sort). Same ranking as the ledger planner above; the two must not disagree about
        # who leaves, or the preview shows one answer and the load does another.
        pinned = await self._pinned_served()
        ranked: list[tuple[int, float, str]] = []
        for served in running:
            if served == served_model:
                continue
            fp = await self._footprint(served, windows, slots)
            ranked.append((1 if served in pinned else 0, -fp, served))
        ranked.sort()
        victims: list[str] = []
        freed = 0.0
        for _pin, neg_fp, served in ranked:
            if predicted - freed <= ceiling:
                break
            victims.append(served)
            freed += -neg_fp
        projected = predicted - freed
        return EvictionPlan(
            target=served_model,
            victims=tuple(victims),
            resident_gb=used,
            projected_gb=projected,
            target_gb=target_gb,
            ceiling_gb=ceiling,
            total_gb=total,
            fits=False,
            over=projected > ceiling,
            # Even after evicting everything, the model won't fit in physical RAM.
            over_box=projected > total,
            already_resident=False,
        )

    async def plan_load(self, served_model: str) -> EvictionPlan | None:
        """The dry-run: what would loading `served_model` evict, and where would the box
        land? No side effects. None on a disabled box or when RAM can't be measured. The
        settings screen's stage-preview surfaces this before the operator commits the load.
        Best-effort — a gateway/meminfo hiccup surfaces as None, never a raise."""
        if not self._enabled:
            return None
        try:
            return await self._plan(served_model)
        except Exception as exc:  # noqa: BLE001 — a preview must never raise
            log.warning("residency.plan_load_failed", model=served_model, error=repr(exc))
            return None

    def _refuse_if_over_box(self, plan: EvictionPlan) -> None:
        """Raise ResidencyError when the plan can't fit the box (footprint > total RAM even
        after evicting everything). Called before any eviction, so we never destroy resident
        models to make room for a load that would only OOM-crash the box. The distinct
        exception (not swallowed like a housekeeping hiccup) is surfaced to the caller."""
        if plan.over_box:
            # `projected_gb` is the WHOLE BOX after the load, not what the target needs — it
            # is `used + target − freed`. Rendering it as "{target} needs ~137 GB" told the
            # owner a 17 GB model wanted more memory than the machine has, in text that
            # reaches both the 409 body and the chat turn. Say the three numbers separately
            # and name what is already resident, since that is the part they can act on.
            raise ResidencyError(
                f"{plan.target} needs ~{plan.target_gb:.0f} GB and {plan.resident_gb:.0f} GB "
                f"is already in use, which would put the box at ~{plan.projected_gb:.0f} GB "
                f"of {plan.total_gb:.0f} GB — refusing to load (it would run out of memory)."
            )

    async def ensure_room(self, served_model: str) -> str:
        """Admit `served_model` for a completion and return the served name ACTUALLY admitted
        — the active engine's model when the engine remaps it (FLASH_NEXT_ENGINE_PLAN §4c).
        The caller sends that name, so a request resolved before an engine switch can never
        be admitted as one model and sent as another."""
        if not self._enabled:
            return served_model
        await self._wait_admission()
        served_model = await self._for_active(served_model)
        await self._admit(served_model)
        return served_model

    async def _admit(self, served_model: str) -> None:
        """Before `served_model` loads on the completion path, evict the fewest resident
        models needed to hold the free-RAM floor after it's resident, and record each
        eviction as a TRANSIENT displacement so the end-of-turn restore can put it back. A
        no-op when already resident or it fits; a model larger than the whole floor evicts
        everything and takes the box — UNLESS it can't fit the box at all, in which case it
        raises ResidencyError instead of loading into an OOM. Probe/evict/meminfo hiccups are
        swallowed (housekeeping never fails a turn); the deliberate over-box refusal is not.

        With a `box_lock` (production), the plan and the evictions run inside a
        cross-process lock and the target's load runs AFTER it releases — the ledger's
        charge row, written before the weights move, is what stops two processes deciding
        against the same free memory. Without one, this is the original per-process
        evict-only path (the client triggers the load), so single-process/cloud/test
        callers are unchanged."""
        await self._refuse_off_engine(served_model)
        # Code-mode exclusivity: while the box is reserved for code mode, refuse to load ANY
        # model outside its reserved set (jcode's executor + planner). A model already resident
        # may keep serving (no new load, no memory pressure), but a NON-resident, non-reserved
        # model is refused — so nothing evicts code mode's models and no second large model
        # co-loads past physical RAM (the unified-memory OOM this guards). The reserved models
        # are exempt (they must be able to (re)load). Checked before the box lock so a refused
        # load never contends for it.
        held = await self._held_names()
        # A render's hold refuses every load, code mode's reserved models too: the box's room
        # is the render's until it ends.
        if held and (served_model not in held or RENDER_HOLD_NAME in held):
            with contextlib.suppress(Exception):
                if served_model in await self._gateway.running():
                    self._note_if_not_ready(served_model, "hold")
                    return  # already resident — serving it needs no load
            if RENDER_HOLD_NAME in held:
                raise ResidencyError(
                    "The language model is unloaded while a music render you approved runs. "
                    "It reloads on its own when the render ends."
                )
            raise ResidencyError(
                f"Code mode is holding the box for {sorted(held)}. Turn code mode off to run "
                "other models (chat, vision, or background research)."
            )
        if self._box_lock is None:
            await self._ensure_room_core(served_model)
            return
        # Fast path, lock-free: already resident → no evict, no load, no race to serialize.
        with contextlib.suppress(Exception):
            if served_model in await self._gateway.running():
                self._displaced.discard(served_model)
                self._note_if_not_ready(served_model, "fast_path")
                return
        # Slow path: a load is needed. THE LOCK COVERS THE DECISION AND THE EVICTIONS, NEVER
        # THE LOAD — the same rule `_restore` documents and the ledger's charge assumes. It
        # was held across the load until 2026-08-23, when the first authoritative charge on
        # this path deadlocked against it: the charge takes the SAME advisory key on a second
        # pooled connection, so the load refused itself after its eviction had already
        # unloaded the resident model — the box ended EMPTY. The co-load race the long hold
        # closed is closed by the charge row instead: it is written before any weights move.
        # The residual window is the pre-charge work between the evict and the row (shape
        # reads, a possible config regen, a stop-settle wait) — two processes planning in it
        # can both evict, but the atomic charge then refuses one with a transient "retry
        # shortly" rather than co-loading. A refused turn after an eviction is the accepted
        # cost; the pre-change behavior on this path refused BOTH loads every time.
        async with self._box_locked():
            plan = await self._ensure_room_core(served_model)
        if plan is not None and not plan.already_resident:
            await self._guarded_load(served_model, plan.target_gb)

    async def _ensure_room_core(self, served_model: str) -> EvictionPlan | None:
        """The plan+evict work, returning the plan so the caller can run the target's load
        AFTER the box lock is released (see ensure_room; without a lock the client triggers
        the load lazily and the return value is unused)."""
        try:
            plan = await self._plan(served_model, narrate_skip=True)
        except Exception as exc:  # noqa: BLE001 — housekeeping hiccup: best-effort, no-op
            log.warning("residency.ensure_room_failed", model=served_model, error=repr(exc))
            return None
        if plan is None:
            return None
        self._refuse_if_over_box(plan)  # raises before we evict anything
        # It's being loaded for active use now, so it's no longer awaiting restore.
        self._displaced.discard(served_model)
        # The eviction is narrated with WHO it was for: on the vitals surface "unloaded
        # qwen35 — to make room for gpt-oss-120b" is the line that turns two unexplained
        # GPU events into one comprehensible swap.
        with box_events.because(f"to make room for {served_model}"):
            for served in plan.victims:
                with contextlib.suppress(LocalGatewayError):
                    await self._gateway.unload(served)
                    self._displaced.add(served)  # remember it for the end-of-turn restore
                    self._prefix_lost(served)
        return plan

    async def _guarded_load(self, served_model: str, projected_gb: float) -> None:
        """Load, and log what the load ACTUALLY cost in device memory.

        The device-memory guard itself no longer lives here. It moved into
        `LocalGatewayClient.load`, which is the single chokepoint every path to committing
        GPU memory passes through — this coordinator was only one of six callers, and the
        three freezes this box took all came in through callers that never reached this
        method (the settings screen's deliberate load, the debug console's, and this
        coordinator's own end-of-turn RESTORE). Guarding the wrapper protected the one
        caller that used the wrapper; guarding the chokepoint protects all of them, and
        leaves no way to opt out.

        `projected_gb` stays a parameter because the measurement below is worth keying to the
        plan's estimate: the delta between predicted and measured is how the catalog numbers
        get corrected from data rather than from the next freeze."""
        probe = self._gpu_probe
        baseline = await probe.sample() if probe is not None else None
        # A gateway failure stays non-fatal — the completion that wanted the model fails on its
        # own, and a housekeeping restore must not take a turn down with it. But it is LOGGED,
        # and it suppresses the measurement below: `load_measured` on a load that never
        # happened reads as a successful load whose footprint came in near zero, which is
        # exactly backwards from the truth and poisons the predicted-vs-measured series the
        # catalog numbers are corrected from. (A GpuBudgetError is deliberately NOT caught here
        # — a refusal is the operator's business and propagates.)
        try:
            await self._gateway.load(served_model)
        except LocalGatewayError as exc:
            log.warning("residency.load_failed", model=served_model, error=repr(exc))
            return
        if probe is not None:
            measured = await gpu_guard.measure_footprint(probe, baseline, served_model)
            if measured is not None:
                log.info(
                    "residency.load_measured",
                    model=served_model,
                    predicted_gb=round(projected_gb, 2),
                    measured_gb=round(measured, 2),
                )

    async def admit_reservation(
        self,
        name: str,
        *,
        host_gb: float,
        device_gb: float,
        protect: Iterable[str] = (),
    ) -> str:
        """Charge a declared NON-MODEL reservation (a Coder sandbox, `coder:<sid>`), evicting
        idle models by the normal ranking to make room, and return the ledger row's id
        (PLANNED; the caller advances it to RESIDENT once its containers run).

        Unlike a model load it never evicts the active engine's model, nor any name in
        `protect` (a model a live Coder session holds): on a pooled engine that model is
        jerv's and Coder's both, and the next `ensure_room` could never reload it beside a
        reservation nothing can evict. It refuses instead, naming what it would not evict.
        It also refuses outright while code mode holds the box, and with no ledger wired —
        the reservation IS a ledger row, so without one there is nothing to admit against."""
        if not self._enabled or self._ledger is None:
            raise ResidencyError("Coder needs the on-box model ledger, which is not wired here")
        await self._wait_admission()
        held = await self._held_names()
        if RENDER_HOLD_NAME in held:
            raise ResidencyError("A music render you approved has the box; try when it ends")
        if held:
            raise ResidencyError(
                f"jcode code mode is holding the box for {sorted(held)}; turn it off to run Coder"
            )
        active = await self._active_engine()
        sole = local_catalog.sole_model(active) if active is not None else None
        protected = set(protect) | ({sole.served_model} if sole is not None else set())
        request = admission.Reservation(
            instance_id="dry-run",
            served_model=name,
            phase=admission.Phase.PLANNED,
            host_gb=host_gb,
            device_gb=device_gb,
            kind=admission.KIND_CODER,
        )
        lock = self._box_locked() if self._box_lock is not None else contextlib.nullcontext()
        async with lock:
            victims = await self._reservation_victims(request, protected)
            with box_events.because(f"to make room for {name}"):
                for served in victims:
                    with contextlib.suppress(LocalGatewayError):
                        await self._gateway.unload(served)
                        self._displaced.add(served)
                        self._prefix_lost(served)
        charge = await self._ledger.charge(
            name, host_gb=host_gb, device_gb=device_gb, kind=admission.KIND_CODER
        )
        if not charge.decision.admitted or charge.instance_id is None:
            # Shadow mode writes the row even on a refusal; a sandbox must not start on one.
            await self._ledger.discharge(charge.instance_id)
            raise ResidencyError(charge.decision.reason)
        return charge.instance_id

    async def _reservation_victims(
        self, request: admission.Reservation, protected: set[str]
    ) -> list[str]:
        """The idle models to evict so `request` admits, ranked as a model load ranks them
        (unpinned first, biggest charge first), never one in `protected`. Raises
        ResidencyError when it cannot fit even with every other model evicted."""
        assert self._ledger is not None
        running = await self._gateway.running()
        host, device = await self._ledger.pools()
        if host.total_gb is not None:
            floor = max(host.reserve_gb, host.total_gb * await self._fraction())
            host = dataclasses.replace(host, reserve_gb=floor)
        rows = await self._ledger.live()
        pinned = await self._pinned_served()
        windows = await self._windows()
        slots = await self._slots()
        candidates: list[tuple[int, float, float, str]] = []
        for served in running:
            if served in protected:
                continue
            row_host = sum(r.host_gb for r in rows if r.served_model == served)
            row_device = sum(r.device_gb for r in rows if r.served_model == served)
            if row_host <= 0.0 and row_device <= 0.0:
                row_host = row_device = await self._footprint(served, windows, slots)
            candidates.append((1 if served in pinned else 0, -row_host, -row_device, served))
        candidates.sort()
        victims: list[str] = []
        sim_rows, sim_host, sim_device = list(rows), host, device
        freed_host = freed_device = 0.0
        decision = admission.admit(request, sim_rows, host=sim_host, device=sim_device)
        for _pin, neg_host, neg_device, served in candidates:
            if decision.admitted:
                break
            victims.append(served)
            sim_rows = [r for r in sim_rows if r.served_model != served]
            freed_host += -neg_host
            freed_device += -neg_device
            if host.measured_free_gb is not None:
                sim_host = dataclasses.replace(
                    host, measured_free_gb=host.measured_free_gb + freed_host
                )
            if device.measured_free_gb is not None:
                sim_device = dataclasses.replace(
                    device, measured_free_gb=device.measured_free_gb + freed_device
                )
            decision = admission.admit(request, sim_rows, host=sim_host, device=sim_device)
        if not decision.admitted:
            beside = sorted(protected & set(running))
            where = f" beside {', '.join(beside)}" if beside else ""
            raise ResidencyError(
                f"not enough memory{where} for {request.served_model} "
                f"({request.host_gb:.2f} GB): {decision.reason}"
            )
        return victims

    @contextlib.asynccontextmanager
    async def _box_locked(self) -> AsyncIterator[None]:
        """Hold the cross-process box lock across the block, best-effort: if acquiring it
        fails (DB down / lock infra hiccup), degrade to running UNLOCKED rather than fail the
        turn — the free-RAM budget still applies, we just lose cross-process serialization
        for that one load (the OS backstop, earlyoom, covers the residual)."""
        assert self._box_lock is not None
        cm: contextlib.AbstractAsyncContextManager[None] | None = None
        try:
            cm = self._box_lock()
            await cm.__aenter__()
        except Exception as exc:  # noqa: BLE001 — lock is best-effort; proceed unlocked
            log.warning("residency.box_lock_unavailable", error=repr(exc))
            cm = None
        try:
            yield
        finally:
            if cm is not None:
                with contextlib.suppress(Exception):
                    await cm.__aexit__(None, None, None)

    async def free_room(self, served_model: str) -> None:
        """Make room for a DELIBERATE operator load (the settings screen's stage → Load):
        evict the same fewest-biggest set ensure_room would, but do NOT record the evictions
        for restore — a manual load is a change to the steady state, not a transient
        displacement to undo (else the next turn's restore would fight the operator). Raises
        ResidencyError (before evicting) when the model can't fit the box, so the caller
        refuses instead of crashing. Housekeeping hiccups are swallowed, like ensure_room.

        The code-mode hold does NOT refuse here, where `ensure_room` refuses a chat turn
        outright. That is deliberate and owner-decided (2026-08-22): the operator pressing Load
        is the box's authority, so the load proceeds even if it costs code mode its reserved
        model. What was wrong was the SILENCE — the coder vanished mid-session with a
        `model_unload` reason that read like any routine eviction, and `free_room` records no
        restore, so it did not come back either. A held victim now says so, in the vitals
        reason AND in the log, so a broken code session is traceable to the load that broke it
        instead of looking like the box misbehaving.

        Whether some intents should refuse rather than warn (an `agent` or `scheduled` demand
        clearly should) is still W1 of docs/plans/LOCAL_MODEL_ACCESS_PLAN.md; this decides only
        the operator's own two surfaces."""
        if not self._enabled:
            return
        await self._wait_admission()
        await self._refuse_off_engine(served_model)
        try:
            plan = await self._plan(served_model, narrate_skip=True)
        except Exception as exc:  # noqa: BLE001 — housekeeping hiccup: best-effort, no-op
            log.warning("residency.free_room_failed", model=served_model, error=repr(exc))
            return
        if plan is None:
            return
        self._refuse_if_over_box(plan)  # raises before we evict anything
        self._displaced.discard(served_model)
        held = await self._held_names()
        for served in plan.victims:
            reason = (
                f"to make room for {served_model}, which you loaded — this was code mode's "
                f"reserved model, so that session has lost it and it will NOT be restored"
                if served in held
                else f"to make room for {served_model}, which you loaded"
            )
            # OUTSIDE the suppress: an unload that times out may still have SUCCEEDED, and
            # leaving the victim queued would have the next schedule_restore reload it —
            # the restore fighting the operator, which is the whole reason this path records
            # nothing, and it would make the vitals reason above ("will NOT be restored") a
            # lie. Unconditional is safe: `_restore` skips members that are already resident,
            # so discarding one the unload did not actually take costs nothing.
            self._displaced.discard(served)
            with box_events.because(reason), contextlib.suppress(LocalGatewayError):
                await self._gateway.unload(served)
                self._prefix_lost(served)
                if served in held:
                    # AFTER the unload, not before: the unload's LocalGatewayError is suppressed,
                    # so warning up front would assert that code mode had lost a model that is in
                    # fact still resident — sending the owner to debug a session that is fine.
                    log.warning(
                        "residency.evicted_held_model",
                        model=served,
                        for_model=served_model,
                        held=sorted(held),
                    )

    async def _restore(self) -> None:
        """Reload the displaced set that isn't already resident, as far as the budget allows
        (opportunistic — it never evicts to squeeze a member in; on-demand loads go through
        ensure_room). A member that fits is loaded and cleared from the displaced set; one
        that doesn't fit is left for a later restore, once whatever holds the RAM is gone. A
        load against a down/cold gateway is suppressed, so the worst case is a wasted probe,
        never a failed turn."""
        if not self._enabled:
            return
        auto = await self._auto_restore()
        if not auto and not self._owed & self._displaced:
            log.info("residency.restore_disabled", displaced=sorted(self._displaced))
            return
        # While code mode holds the box, do NOT opportunistically reload displaced members — a
        # restore load bypasses ensure_room's refusal, so this is where a stray model could
        # slip in beside code mode's own. Skip; the members stay displaced and restore once the
        # hold clears (jcode OFF clears the flag before it fires its own restore, so that path
        # is unaffected).
        if await self._held_names():
            self._retry_owed()
            return
        # An engine switch draining: a restore load now would land in the engine about to stop.
        try:
            await self._wait_admission()
        except ResidencyError:
            self._rearm_restore()
            return
        # With the switch off only what a render was promised back comes back.
        targets = set(self._displaced) if auto else self._displaced & self._owed
        if not targets:
            return
        # The operator switches are read BEFORE the lock is taken, deliberately. Each is a
        # settings-store round trip that checks out its own pooled connection, and doing that
        # while holding a connection that is itself inside an open transaction is the classic
        # pool-deadlock shape against a 15-connection pool.
        fraction = await self._fraction()
        windows = await self._windows()
        slots = await self._slots()
        # THE LOCK COVERS THE DECISION, NOT THE LOADS. Non-blocking, and a refusal means SKIP —
        # another process is mid-change, so the steady state this is restoring to is already
        # stale. `_displaced` is left untouched and a retry is armed below.
        #
        # It is released before a single model is loaded, and that is the load-bearing part.
        # Holding it across the loads would put a 200 s hold on the BLOCKING `pg_box_lock` that
        # `ensure_room` takes — no `lock_timeout` anywhere — so a chat turn in the other process
        # would wait out this background restore, and every waiter would pin one of the fifteen
        # pooled connections while it did. That is not "cannot convoy": it is the convoy
        # inverted, with the interactive path on the losing side. A restore that decides under
        # the lock and loads outside it is exactly as serialized as it needs to be, because what
        # the lock is protecting is the census the decision is made from.
        if self._box_try_lock is not None:
            async with self._box_try_lock() as got:
                if not got:
                    log.info("residency.restore_skipped_box_busy", displaced=sorted(targets))
                    self._rearm_restore()
                    return
                plan = await self._restore_plan(targets, fraction, windows, slots)
        else:
            plan = await self._restore_plan(targets, fraction, windows, slots)
        await self._restore_core(plan)
        # A promised model that did not fit yet (the render's memory still settling) is tried
        # again rather than left for the next end of turn, a few times at most.
        self._owed &= self._displaced
        self._retry_owed()

    def _retry_owed(self) -> None:
        if not self._owed:
            return
        if self._owed_tries >= OWED_TRIES:
            # Spent: back under the owner's switch, like any displaced model.
            self._owed.clear()
            return
        self._owed_tries += 1
        self._rearm_restore(OWED_RETRY_S)

    def _rearm_restore(self, delay_s: float | None = None) -> None:
        """Try again after a skip. Without this a skipped restore waits for the next END OF
        TURN — `schedule_restore` fires from a finished agent turn and from code-mode power-off,
        nowhere else — so a collision on the last turn of the evening leaves the box in its
        displaced state until someone starts another conversation, possibly hours later. The
        members are still in `_displaced`; all that is missing is an occasion."""

        async def _later() -> None:
            await asyncio.sleep(RESTORE_RETRY_S if delay_s is None else delay_s)
            await self._restore()

        task = asyncio.create_task(_later())
        self._tasks.add(task)
        task.add_done_callback(self._forget_task)

    async def _restore_plan(
        self,
        targets: set[str],
        fraction: float,
        windows: Mapping[str, int],
        slots: Mapping[str, int],
    ) -> list[str]:
        """Which displaced members to bring back, in order — the part that must see a census
        nobody is changing underneath it. Returns served names, biggest footprint first."""
        running = await self._gateway.running()
        mem = read_memory_gb()
        if mem is None:
            return []  # can't budget the restore — leave cold members to load on demand
        total, used = mem
        ceiling = total * (1.0 - fraction)
        # Deterministic order when not everything fits: biggest footprint first, so we bring
        # back the model the turn was actually using before a smaller one. A bare set would
        # restore an arbitrary subset.
        scored: list[tuple[float, str]] = []
        for member in targets:
            # A member of the other engine comes back as the active engine's sole model when it
            # has one (gpt-oss displaced, Flash-Next now serving: put Flash-Next back); else it
            # cannot come back on this gateway and stays displaced until its engine is active.
            served = await self._for_active(member)
            if await self._off_engine(served) is not None:
                continue
            if served != member:
                self._displaced.discard(member)
                self._displaced.add(served)
            if any(name == served for _, name in scored):
                continue
            scored.append((-await self._footprint(served, windows, slots), served))
        scored.sort()
        plan: list[str] = []
        for neg_fp, served in scored:
            fp = -neg_fp
            if served in running:
                self._displaced.discard(served)  # already back
                continue
            if used + fp > ceiling:
                continue  # no room without evicting a resident model — leave it for later
            used += fp  # bound the pass so several missing members don't over-commit
            plan.append(served)
        return plan

    async def _restore_core(self, plan: list[str]) -> None:
        """Load what `_restore_plan` chose, WITHOUT the box lock held.

        Unlocked on purpose: see `_restore`. The window this leaves — a competitor loading
        between the census and these loads — is the same window every other load path on this
        box has, and it is what the ledger closes by charging a row rather than by holding a
        lock across three minutes of I/O."""
        for served in plan:
            with (
                contextlib.suppress(LocalGatewayError, gpu_guard.GpuBudgetError),
                # A restore is a load nobody asked for at that moment, so it is the one most
                # likely to read as the box misbehaving. Say whose it is.
                box_events.because("putting back what a displacement took"),
            ):
                # A BARE load: weights back and the inference path warm, but no persona/tools
                # prefill — so the model is resident and UNPRIMED. Say so, or the keeper's memo
                # (set before the eviction) makes it skip the re-prime the model now needs.
                await self._gateway.load(served)
                self._prefix_lost(served)
            # Attempted (loaded, or the gateway refused) → no longer pending. A transient miss
            # is re-displaced when it's next evicted, so we never spin retrying a since-removed
            # model.
            self._displaced.discard(served)
