"""Borrow the language model's memory for a render the owner approved.

A render never evicts the LLM on its own (`render.py`). For a track or an HD picture too big
to fit beside it, the owner can say yes to unloading it (owner, 2026-12-14: "unload the actual
main llm ... have the okay from the user and then reload it afterwards"). The lender holds the
box so nothing loads it back mid-render, unloads it, and once the last lent render ends, however
it ended, frees ComfyUI's model, releases the hold and has residency put the models back, even
with the auto-restore switch off.

The hold is a short lapsing time (`settings_store.RENDER_HOLD_KEY`) that a heartbeat pushes on
while any lent render runs, so it never lapses under a render that queued behind another, and
a crash leaves at most a few minutes of hold, which boot clears anyway. Lends in one process
are counted: the hold comes down only when the last one ends."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import Any, Protocol, cast

import structlog

from jbrain import box_events
from jbrain.llm.local_gateway import LocalGatewayError
from jbrain.queue import SYSTEM_CTX

log = structlog.get_logger(__name__)

# Set for the code a lend wraps, so a render can tell it is lent itself rather than queued
# beside another render's lend: that lend's end gives the model back under it.
_LENT_HERE: contextvars.ContextVar[bool] = contextvars.ContextVar("llm_lent_here", default=False)


def lent_here() -> bool:
    """Whether the calling code runs inside a lend whose unload has finished."""
    return _LENT_HERE.get()


# How far ahead each heartbeat sets the hold, and how often it beats.
HOLD_SPAN_S = 300.0
HOLD_BEAT_S = 60.0


class _Gateway(Protocol):
    async def running(self) -> set[str]: ...

    async def unload(self, served_model: str) -> None: ...


class _Residency(Protocol):
    def give_back(self, served_names: Iterable[str]) -> None: ...


class _Keeper(Protocol):
    def note_prefix_lost(self, served_model: str) -> None: ...


class LlmLender:
    """One per API process (music jobs and image renders run there), shared by both launchers so
    their lends count together. The callables are read per lend, so the
    app's late-wired services are found when the first lend happens."""

    def __init__(
        self,
        *,
        gateway: Callable[[], _Gateway | None],
        set_hold: Callable[[float | None], Awaitable[None]],
        free_renderer: Callable[[], Awaitable[None]],
        residency: Callable[[], _Residency | None],
        keeper: Callable[[], _Keeper | None],
        clock: Callable[[], float] = time.time,
        beat_s: float = HOLD_BEAT_S,
    ) -> None:
        self._gateway = gateway
        self._set_hold = set_hold
        self._free_renderer = free_renderer
        self._residency = residency
        self._keeper = keeper
        self._clock = clock
        self._beat_s = beat_s
        self._active = 0
        self._freed: set[str] = set()
        self._beat: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def active(self) -> int:
        return self._active

    @contextlib.asynccontextmanager
    async def lend(self) -> AsyncIterator[list[str]]:
        """Hold the box, unload every resident LLM, and yield what this lend unloaded. The hold
        goes up BEFORE the unload, or the warm keeper could load the model straight back."""
        self._active += 1
        freed: list[str] = []
        try:
            await self._set_hold(self._clock() + HOLD_SPAN_S)
            if self._beat is None or self._beat.done():
                self._beat = asyncio.create_task(self._heartbeat())
            freed = await self._unload_all()
            log.info("image_gen.llm_lent", freed=freed, lends=self._active)
            token = _LENT_HERE.set(True)
            try:
                yield freed
            finally:
                _LENT_HERE.reset(token)
        finally:
            # Shielded: a cancel landing here must not skip the give-back. The task is kept so
            # it runs to the end even when this await is cut short.
            task = asyncio.create_task(self._end_one())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            await asyncio.shield(task)

    async def _unload_all(self) -> list[str]:
        gateway = self._gateway()
        if gateway is None:
            return []
        before = set(await gateway.running())
        # Claimed before the first unload: a cancel mid-way, or an unload that timed out with
        # the model still stopping, must still give it back. Restoring a model that never left
        # costs nothing; the restore skips what is resident.
        self._freed.update(before)
        with box_events.because("a render you approved needs the box"):
            for served in sorted(before):
                try:
                    await gateway.unload(served)
                except LocalGatewayError as exc:
                    # A timed-out unload can still have succeeded: the census below decides.
                    log.warning("image_gen.lend_unload_failed", model=served, error=str(exc))
        try:
            after = set(await gateway.running())
        except Exception:  # noqa: BLE001 — no census: count what the box had as given up
            after = set()
        return sorted(before - after)

    async def _heartbeat(self) -> None:
        while self._active > 0:
            await asyncio.sleep(self._beat_s)
            if self._active > 0:
                with contextlib.suppress(Exception):
                    await self._set_hold(self._clock() + HOLD_SPAN_S)

    async def _end_one(self) -> None:
        self._active -= 1
        if self._active > 0:
            return  # another lent render still needs the box; the last one gives it back
        # Each step on its own: one failing must not keep the LLM from coming back.
        with contextlib.suppress(Exception):
            await self._free_renderer()
        if self._active > 0:
            return  # a new lend began while ComfyUI freed; it now owns the hold and the debt
        beat, self._beat = self._beat, None
        if beat is not None:
            beat.cancel()
            # Awaited, so a beat mid-write can't land after the release below.
            with contextlib.suppress(asyncio.CancelledError):
                await beat
        try:
            await self._set_hold(None)
        except Exception:  # noqa: BLE001 — the hold lapses within HOLD_SPAN_S; restore retries
            log.warning("image_gen.lend_hold_release_failed", exc_info=True)
        if self._active > 0:
            # A lend began during the release: put its hold back and leave the debt to it.
            with contextlib.suppress(Exception):
                await self._set_hold(self._clock() + HOLD_SPAN_S)
            if self._beat is None or self._beat.done():
                self._beat = asyncio.create_task(self._heartbeat())
            return
        freed, self._freed = sorted(self._freed), set()
        residency = self._residency()
        if residency is not None and freed:
            residency.give_back(freed)
        keeper = self._keeper()
        if keeper is not None:
            for served in freed:
                keeper.note_prefix_lost(served)
        log.info("image_gen.llm_returned", freed=freed)


def app_lender(state: Any) -> LlmLender:
    """The API process's one lender, made on first use from `app.state`: the services it reaches
    are read per lend, so late-wired ones are found."""
    lender = getattr(state, "llm_lender", None)
    if lender is None:
        store = state.settings_store

        async def set_hold(until: float | None) -> None:
            await store.set_render_hold(SYSTEM_CTX, until)

        lender = LlmLender(
            gateway=lambda: getattr(state, "local_gateway", None),
            set_hold=set_hold,
            free_renderer=lambda: state.image_render.free_now(),
            residency=lambda: getattr(state, "residency", None),
            keeper=lambda: getattr(state, "warm_keeper", None),
        )
        state.llm_lender = lender
    return cast(LlmLender, lender)
