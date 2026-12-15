"""The box's prefill speed right now, read off every resident model's `/slots`.

The top bar's prefill trace used to ride the per-call watch (`llm.prefill.watch`), which only
sees what one code path chooses to narrate: a streamed router turn that has been silent for
`_FIRST_DELAY_S`, and a load's warm-up. The owner read an uploaded image and saw nothing
(2026-12-15), and asked for EVERYTHING that gets prefilled, wherever it is routed. So this
reads the engine itself instead, at the bottom of the stack: every busy slot of every ready
model that has not decoded a token yet is prefilling, whichever process sent it — a chat turn,
the worker's background job, a probe, a coder call, a non-streamed completion.

The speed is per slot (`PrefillRate`, timed between the moments its exact counter moved) and
summed across slots, since two prefills at once is how fast the box is reading. A slot is
tracked by its `id_task`, so a new request in the same slot is timed afresh.

Timing a prefill this reader did not see start: if the counter is still 0 it starts now. If it
has already moved and the slot was read a poll ago (and was not on this task then), the task
started after that read, so the previous poll is its origin — which can only UNDERSTATE the
speed, never inflate it. With no earlier poll at all, the read is a baseline and a rate waits
for the counter to move once.

Shared and single-flight like the load probe (`api.ops._LoadProbe`): every open vitals stream
asks once a second, and the gateway is read at most once a second however many are watching.
Best-effort: a model that cannot be read is skipped, and a meter that cannot read anything
reports no speed rather than raising into the stream that carries it."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping

import structlog

from jbrain.llm.local_gateway import STATE_READY
from jbrain.llm.prefill import PrefillRate, SlotsReader, is_prefilling

log = structlog.get_logger()

# Reads llama-swap's `/running` as name -> state, or None when the read failed
# (`LocalGatewayClient.running_states`).
StatesReader = Callable[[], Awaitable[Mapping[str, str] | None]]

# How long one reading is shared. Under the 1 s frame period so every tick gets a fresh one,
# over the jitter between streams so four of them landing together cost one read.
_TTL_S = 0.8
# The whole read's budget. It sits on the vitals frame path, whose steady 1 Hz cadence is the
# meter's liveness signal; a slow gateway costs the prefill trace a second, never the frame.
_BUDGET_S = 0.8
# How recent the previous poll must be to bound when an unseen prefill began. Nobody watching
# means nobody polling, and a poll from a minute ago would time a prefill from a minute ago.
_CONTINUOUS_S = 2.5


class PrefillMeter:
    def __init__(
        self,
        states: StatesReader,
        read: SlotsReader,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._states = states
        self._read = read
        self._clock = clock
        self._lock = asyncio.Lock()
        self._read_at: float | None = None
        self._value: float | None = None
        # (model, slot id) -> (id_task, its rate)
        self._tracks: dict[tuple[str, object], tuple[object, PrefillRate]] = {}
        self._last_poll: float | None = None

    async def reading(self) -> float | None:
        """Tokens/sec the box is prefilling at, summed over its slots, or None."""
        if self._fresh():
            return self._value
        async with self._lock:
            if self._fresh():
                return self._value
            try:
                async with asyncio.timeout(_BUDGET_S):
                    self._value = await self._sample()
            except Exception:  # noqa: BLE001 — an instrument may never fail the stream
                log.info("llm.prefill_meter_unavailable", exc_info=True)
                self._value = None
                # A broken read breaks continuity too: the next poll cannot vouch that a
                # slot it sees mid-prefill started after this one.
                self._last_poll = None
                self._tracks.clear()
            self._read_at = self._clock()
            return self._value

    def _fresh(self) -> bool:
        return self._read_at is not None and self._clock() - self._read_at < _TTL_S

    async def _sample(self) -> float | None:
        states = await self._states()
        if states is None:
            raise RuntimeError("gateway /running unreadable")
        now = self._clock()
        total = 0.0
        seen: set[tuple[str, object]] = set()
        # Only READY models: reaching a starting one through the gateway would block on (or
        # trigger) its load, which this read must never do.
        for model in sorted(name for name, state in states.items() if state in ("", STATE_READY)):
            try:
                slots = await self._read(model)
            except Exception:  # noqa: BLE001 — one model unreadable is not the whole box
                log.info("llm.prefill_meter_slots_failed", model=model, exc_info=True)
                continue
            for slot in slots:
                rate = self._observe(model, slot, now)
                if rate is not None:
                    total += rate
                if is_prefilling(slot):
                    seen.add((model, slot.get("id")))
        for key in set(self._tracks) - seen:
            del self._tracks[key]
        self._last_poll = now
        return total if total > 0 else None

    def _observe(self, model: str, slot: dict[str, object], now: float) -> float | None:
        if not is_prefilling(slot):
            return None
        processed = slot.get("n_prompt_tokens_processed")
        if not isinstance(processed, int):
            return None
        key = (model, slot.get("id"))
        task = slot.get("id_task")
        track = self._tracks.get(key)
        if track is None or track[0] != task:
            if processed == 0:
                rate = PrefillRate(now)
            elif self._last_poll is not None and now - self._last_poll <= _CONTINUOUS_S:
                rate = PrefillRate(self._last_poll)
            else:
                rate = PrefillRate(now, processed)
            track = (task, rate)
            self._tracks[key] = track
        return track[1].observe(processed, now)
