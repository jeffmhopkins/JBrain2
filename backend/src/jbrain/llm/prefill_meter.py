"""The box's prefill speed right now, read off every resident model's `/slots`.

The top bar's prefill trace used to ride the per-call watch (`llm.prefill.watch`), which only
sees what one code path chooses to narrate: a streamed router turn that has been silent for
`_FIRST_DELAY_S`, and a load's warm-up. The owner read an uploaded image and saw nothing
(2026-12-15; the box's record had the 4 s read at NULL), and asked for EVERYTHING that gets
prefilled, wherever it is routed. So this reads the engine itself, at the bottom of the stack:
every busy slot of every ready model that has not decoded a token yet is prefilling, whichever
process sent it — a chat turn, the worker's background job, a probe, a coder call, a
non-streamed completion.

The speed is per slot (`PrefillRate`, timed between the moments its exact counter moved) and
summed across slots, since two prefills at once is how fast the box is reading. A slot is
tracked by its `id_task`, so a new request in the same slot is timed afresh.

Timing a prefill this reader did not see start: if the counter is still 0 it starts now. If it
has already moved and the same model's slots were read successfully a moment ago without this
task prefilling, the task started after that read, so that read is its origin — which can only
UNDERSTATE the speed. Otherwise the read is a baseline and a rate waits for the counter to
move once. Continuity is per model: a model whose read failed, or that was not ready, has no
earlier read to vouch for it.

SAMPLED IN THE BACKGROUND, never on the frame path. llama-server answers `/slots` between
batches, so during a big model's prefill a read can take a whole batch (~2.4 s on the 120B) —
exactly when there is something to show. The vitals frame takes the latest reading without
waiting; the sampler runs while anyone keeps asking and stops a few seconds after they stop.
The vitals ring asks every second for the life of the process, so the prefill has a
one-second history like the GPU load; while the engine cannot be reached at all the sampler
backs off to a read every half minute rather than knocking (and logging) every second.
Models are read concurrently, so one slow model cannot hold the others back. Each slot's
reading is timed at the moment its reply landed, which is right after the batch it reports
finished.

The same read gives the DECODE speed (`decode_reading`), for the same reason: the vitals
graph's decode line came only from the calls' own rows, through each call's narration and a
model with a finished call in the window, so a long chat answer on a model with nothing else
finished in the last 15 minutes drew no decode line while the top bar showed it writing
(owner, 2026-12-17). A busy slot that has decoded a token is writing; its `n_decoded` is the
engine's exact count, timed between the reads it moved, as prefill is. The reading is kept
PER MODEL, since the graph follows one model and a small model's background job averaged in
would read as the chat speeding up; within a model it is the mean over its streams, not the
sum, which for one call is the speed its own row reports. The top bar asks the other question,
how fast the WHOLE box is writing (owner, 2026-12-19: two research helpers on one model read as
one helper's speed), so `output_reading` is the sum over every writing slot of every model.

Best-effort: a model that cannot be read is skipped, and a meter that cannot read anything
reports no speed rather than raising into the stream that carries it."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Mapping

import structlog

from jbrain.llm.local_gateway import STATE_READY
from jbrain.llm.prefill import PrefillRate, decoded_tokens, is_prefilling

log = structlog.get_logger()

# Reads llama-swap's `/running` as name -> state, or None when the read failed
# (`LocalGatewayClient.running_states`).
StatesReader = Callable[[], Awaitable[Mapping[str, str] | None]]
# Reads one model's `/slots`, refusing any model the given snapshot does not call ready
# (`LocalGatewayClient.slots_if_ready`).
ReadySlotsReader = Callable[[str, Mapping[str, str]], Awaitable[list[dict[str, object]]]]

# Pace of the sampler between reads. A read that takes longer (a batch in flight) sets the
# pace itself.
_PERIOD_S = 1.0
# One model's `/slots` read. Over a 120B batch (~2.4 s), with room; the per-call watch's
# `_READ_TIMEOUT_S` is the same reasoning.
_READ_TIMEOUT_S = 5.0
# The sampler stops when no one has asked for this long. The vitals ring asks every second for
# the life of the process (`vitals_ring.sample_loop`), so on a box with the ring it keeps the
# prefill's one-second history whether or not a screen is open; the PWA's stream asks too.
_IDLE_S = 5.0
# Consecutive passes that could not reach the engine before the sampler slows to `_BACKOFF_S`
# between reads: a gateway restarting or absent would otherwise be asked, and logged, every
# second for as long as it is gone. One good read restores the pace.
_BACKOFF_AFTER = 3
_BACKOFF_S = 30.0
# A reading older than this is no reading: the sampler died or is stuck, and an old number
# would claim the box is still reading.
_STALE_S = _READ_TIMEOUT_S + 2 * _PERIOD_S
# How recent a model's previous successful read must be to bound when an unseen prefill
# began. Over one slow read plus the period, so a busy 120B keeps its continuity.
_CONTINUOUS_S = _READ_TIMEOUT_S + _PERIOD_S


class PrefillMeter:
    def __init__(
        self,
        states: StatesReader,
        read: ReadySlotsReader,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._states = states
        self._read = read
        self._clock = clock
        self._value: float | None = None
        self._decode: dict[str, float] | None = None
        self._output: float | None = None
        self._value_at: float | None = None
        self._asked_at = 0.0
        self._task: asyncio.Task[None] | None = None
        # (model, slot id) -> (id_task, its rate)
        self._tracks: dict[tuple[str, object], tuple[object, PrefillRate]] = {}
        # (model, slot id) -> (id_task, its decode rate)
        self._writing: dict[tuple[str, object], tuple[object, PrefillRate]] = {}
        # The decode speeds of the latest pass, per model, one per writing slot that has one.
        self._streams: dict[str, list[float]] = {}
        # model -> when its slots were last read successfully
        self._last_read: dict[str, float] = {}
        # Passes in a row that could not read `/running` at all.
        self._misses = 0

    def reading(self) -> float | None:
        """Tokens/sec the box is prefilling at, summed over its slots, or None. Never waits:
        it hands back the sampler's latest and keeps the sampler running."""
        now = self._clock()
        self._asked_at = now
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
        if self._value_at is None or now - self._value_at > _STALE_S:
            return None
        return self._value

    def decode_reading(self) -> dict[str, float] | None:
        """Tokens/sec each model is writing at, the mean over its writing slots, or None. Asked
        beside `reading`, which keeps the sampler running, so it never starts one itself."""
        if self._value_at is None or self._clock() - self._value_at > _STALE_S:
            return None
        return self._decode

    def output_reading(self) -> float | None:
        """Tokens/sec the whole box is writing at, summed over every writing slot of every
        model, or None. Asked beside `reading`, like `decode_reading`."""
        if self._value_at is None or self._clock() - self._value_at > _STALE_S:
            return None
        return self._output

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        while self._clock() - self._asked_at <= _IDLE_S:
            try:
                self._value = await self.read_slots_once()
                self._decode = self.decode_now()
                self._output = self.output_now()
            except Exception:  # noqa: BLE001 — an instrument may never fail the stream
                log.info("llm.prefill_meter_unavailable", exc_info=True)
                self._value = None
                self._decode = None
                self._output = None
            self._value_at = self._clock()
            await asyncio.sleep(_BACKOFF_S if self._misses >= _BACKOFF_AFTER else _PERIOD_S)
        # Nobody watching: what continuity there was is gone by the time anyone asks again.
        self._tracks.clear()
        self._writing.clear()
        self._last_read.clear()
        self._value = None
        self._decode = None
        self._output = None
        self._value_at = None

    async def read_slots_once(self) -> float | None:
        """One pass over every ready model. Public so a test can drive it step by step. Returns
        the prefill speed; the same pass's decode speed is `decode_now` after it."""
        self._streams = {}
        states = await self._states()
        if states is None:
            self._misses += 1
            self._tracks.clear()
            self._writing.clear()
            self._last_read.clear()
            return None
        self._misses = 0
        ready = sorted(name for name, state in states.items() if state == STATE_READY)
        results = await asyncio.gather(
            *(self._read_model(model, states) for model in ready), return_exceptions=True
        )
        total = 0.0
        for model, result in zip(ready, results, strict=True):
            if isinstance(result, BaseException):
                log.info("llm.prefill_meter_slots_failed", model=model, error=repr(result))
                self._forget(model)
                continue
            slots, at = result
            total += self._observe_model(model, slots, at)
            self._last_read[model] = at
        for model in set(self._last_read) - set(ready):
            self._forget(model)
        return total if total > 0 else None

    def decode_now(self) -> dict[str, float] | None:
        """The latest pass's decode speed per model: the mean over its slots that had one."""
        speeds = {model: sum(v) / len(v) for model, v in self._streams.items() if v}
        return speeds or None

    def output_now(self) -> float | None:
        """The latest pass's box-wide decode speed: every writing slot's, summed."""
        total = sum(sum(v) for v in self._streams.values())
        return total if total > 0 else None

    async def _read_model(
        self, model: str, states: Mapping[str, str]
    ) -> tuple[list[dict[str, object]], float]:
        async with asyncio.timeout(_READ_TIMEOUT_S):
            slots = await self._read(model, states)
        return slots, self._clock()

    def _forget(self, model: str) -> None:
        self._last_read.pop(model, None)
        for tracks in (self._tracks, self._writing):
            for key in [key for key in tracks if key[0] == model]:
                del tracks[key]

    def _observe_model(self, model: str, slots: list[dict[str, object]], at: float) -> float:
        previous = self._last_read.get(model)
        continuous = previous is not None and at - previous <= _CONTINUOUS_S
        total = 0.0
        seen: set[tuple[str, object]] = set()
        writing: set[tuple[str, object]] = set()
        for slot in slots:
            decoded = decoded_tokens(slot)
            if decoded is not None:
                key = (model, slot.get("id"))
                writing.add(key)
                self._observe_decode(key, slot.get("id_task"), decoded, at)
                continue
            if not is_prefilling(slot):
                continue
            processed = slot.get("n_prompt_tokens_processed")
            if not isinstance(processed, int):
                continue
            key = (model, slot.get("id"))
            seen.add(key)
            task = slot.get("id_task")
            track = self._tracks.get(key)
            if track is None or track[0] != task:
                if processed == 0:
                    rate = PrefillRate(at)
                elif continuous and previous is not None:
                    rate = PrefillRate(previous)
                else:
                    rate = PrefillRate(at, processed)
                track = (task, rate)
                self._tracks[key] = track
            reading = track[1].observe(processed, at)
            if reading is not None:
                total += reading
        for key in [key for key in self._tracks if key[0] == model and key not in seen]:
            del self._tracks[key]
        for key in [key for key in self._writing if key[0] == model and key not in writing]:
            del self._writing[key]
        return total

    def _observe_decode(
        self, key: tuple[str, object], task: object, decoded: int, at: float
    ) -> None:
        """Time one writing slot. Met already writing, its first read is only a baseline: when
        its first word came is unknown, and a guess would draw a burst at the start."""
        track = self._writing.get(key)
        if track is None or track[0] != task:
            track = (task, PrefillRate(at, decoded))
            self._writing[key] = track
        reading = track[1].observe(decoded, at)
        if reading is not None:
            self._streams.setdefault(key[0], []).append(reading)
