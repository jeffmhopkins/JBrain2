"""Borrow the language model's memory for one render the owner approved.

A render never evicts the LLM on its own (`render.py`). For a track too big to fit beside it,
the owner can say yes to unloading it (owner, 2026-12-14: "unload the actual main llm ... have
the okay from the user and then reload it afterwards"). This holds the box so nothing loads it
back mid-render, unloads it, and on the way out, whether the render finished, failed or was
cancelled, frees ComfyUI's model, releases the hold and asks for the reload.

The hold is a lapsing time (`settings_store.RENDER_HOLD_KEY`) and boot clears it, so a crash
mid-render can never leave the box refusing every load."""

from __future__ import annotations

import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import Protocol

import structlog

from jbrain import box_events
from jbrain.llm.local_gateway import LocalGatewayError

log = structlog.get_logger(__name__)

# Past the render's own ComfyUI wait: the unload before it and the store after.
HOLD_MARGIN_S = 600.0


class _Gateway(Protocol):
    async def running(self) -> set[str]: ...

    async def unload(self, served_model: str) -> None: ...


class _Residency(Protocol):
    def note_evicted(self, served_names: Iterable[str]) -> None: ...

    def schedule_restore(self) -> None: ...


class _Keeper(Protocol):
    def note_prefix_lost(self, served_model: str) -> None: ...


@contextlib.asynccontextmanager
async def lend_llm_memory(
    *,
    gateway: _Gateway | None,
    set_hold: Callable[[float | None], Awaitable[None]],
    free_renderer: Callable[[], Awaitable[None]],
    residency: _Residency | None,
    keeper: _Keeper | None,
    hold_s: float,
    clock: Callable[[], float] = time.time,
) -> AsyncIterator[list[str]]:
    """Hold the box, unload every resident LLM, and yield what was unloaded. The hold goes up
    BEFORE the unload, or the warm keeper could load the model straight back between the two."""
    freed: list[str] = []
    await set_hold(clock() + hold_s + HOLD_MARGIN_S)
    try:
        if gateway is not None:
            with box_events.because("a music render you approved needs the box"):
                for served in sorted(await gateway.running()):
                    try:
                        await gateway.unload(served)
                    except LocalGatewayError as exc:
                        log.warning("image_gen.lend_unload_failed", model=served, error=str(exc))
                        continue
                    freed.append(served)
        log.info("image_gen.llm_lent", freed=freed)
        yield freed
    finally:
        # Each step on its own: one failing must not keep the LLM from coming back.
        with contextlib.suppress(Exception):
            await free_renderer()
        try:
            await set_hold(None)
        except Exception:  # noqa: BLE001 — the hold lapses on its own; say so and go on
            log.warning("image_gen.lend_hold_release_failed", exc_info=True)
        if residency is not None and freed:
            residency.note_evicted(freed)
            residency.schedule_restore()
        if keeper is not None:
            for served in freed:
                keeper.note_prefix_lost(served)
        log.info("image_gen.llm_returned", freed=freed)
