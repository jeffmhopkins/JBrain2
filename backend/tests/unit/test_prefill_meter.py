"""The box-wide prefill meter: every ready model's busy, not-yet-answering slots."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

import pytest

from jbrain.llm import prefill_meter
from jbrain.llm.prefill_meter import PrefillMeter


def _slot(slot_id: int, task: int, processed: int, *, decoded: int = 0) -> dict[str, object]:
    return {
        "id": slot_id,
        "id_task": task,
        "is_processing": True,
        "n_prompt_tokens_processed": processed,
        "next_token": [{"n_decoded": decoded}],
    }


class _Box:
    """A gateway whose `/running` and `/slots` answers the test sets, on a clock it drives."""

    def __init__(self) -> None:
        self.now = 0.0
        self.states: dict[str, str] | None = {"qwen": "ready"}
        self.slots: dict[str, list[dict[str, object]]] = {"qwen": []}
        self.reads: list[str] = []

    async def running_states(self) -> dict[str, str] | None:
        return self.states

    async def read(self, model: str, states: Mapping[str, str]) -> list[dict[str, object]]:
        assert states.get(model) == "ready"
        self.reads.append(model)
        if model not in self.slots:
            raise RuntimeError("not resident")
        return self.slots[model]

    def meter(self) -> PrefillMeter:
        return PrefillMeter(self.running_states, self.read, clock=lambda: self.now)

    async def tick(self, meter: PrefillMeter, seconds: float = 1.0) -> float | None:
        self.now += seconds
        return await meter.read_slots_once()


async def test_a_prefill_seen_from_zero_is_timed_from_that_read() -> None:
    box = _Box()
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 7, 0)]
    assert await box.tick(meter) is None  # nothing eaten yet: no speed, never zero
    box.slots["qwen"] = [_slot(0, 7, 2048)]
    assert await box.tick(meter) == pytest.approx(2048.0)


async def test_a_prefill_met_midway_is_timed_from_the_models_previous_read() -> None:
    # An image turn can be a batch in by the first read (owner, 2026-12-15). The slot was idle
    # a read ago, so the task began after it: timing from there can only understate.
    box = _Box()
    meter = box.meter()
    assert await box.tick(meter) is None
    box.slots["qwen"] = [_slot(0, 7, 1500)]
    assert await box.tick(meter) == pytest.approx(1500.0)


async def test_a_prefill_met_midway_with_no_earlier_read_waits_for_a_move() -> None:
    box = _Box()
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 7, 4096)]
    assert await box.tick(meter) is None
    box.slots["qwen"] = [_slot(0, 7, 6144)]
    assert await box.tick(meter, 2.0) == pytest.approx(1024.0)


async def test_a_failed_read_breaks_that_models_continuity() -> None:
    # A read that failed saw nothing, so it cannot vouch that a prefill began after it —
    # timing from it would overstate.
    box = _Box()
    meter = box.meter()
    await box.tick(meter)
    del box.slots["qwen"]
    await box.tick(meter)
    box.slots["qwen"] = [_slot(0, 7, 4096)]
    assert await box.tick(meter) is None


async def test_answering_slots_do_not_count_and_prefilling_ones_add_up() -> None:
    # Two prefills at once is how fast the box is reading; a slot already decoding is not.
    box = _Box()
    box.states = {"qwen": "ready", "oss": "ready"}
    box.slots = {"qwen": [], "oss": []}
    meter = box.meter()
    await box.tick(meter)
    box.slots = {
        "qwen": [_slot(0, 1, 1000), _slot(1, 2, 9000, decoded=40)],
        "oss": [_slot(3, 5, 500)],
    }
    assert await box.tick(meter) == pytest.approx(1500.0)


async def test_a_new_task_in_the_same_slot_is_timed_afresh() -> None:
    box = _Box()
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 1, 0)]
    await box.tick(meter)
    box.slots["qwen"] = [_slot(0, 1, 4000)]
    assert await box.tick(meter) == pytest.approx(4000.0)
    box.slots["qwen"] = [_slot(0, 2, 100)]
    assert await box.tick(meter) == pytest.approx(100.0)


async def test_only_ready_models_are_read() -> None:
    # Reaching a starting or stopping model through the gateway would block on, or relaunch,
    # its process outside the residency budget.
    box = _Box()
    box.states = {"qwen": "starting", "oss": "stopping", "old": ""}
    meter = box.meter()
    assert await box.tick(meter) is None
    assert box.reads == []


async def test_a_dead_gateway_reads_none() -> None:
    box = _Box()
    box.states = None
    meter = box.meter()
    assert await box.tick(meter) is None


async def test_a_stale_previous_read_does_not_time_a_prefill() -> None:
    box = _Box()
    meter = box.meter()
    await box.tick(meter)
    box.slots["qwen"] = [_slot(0, 7, 4096)]
    assert await box.tick(meter, 60.0) is None


async def test_the_frame_never_waits_and_the_sampler_stops_when_nobody_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(prefill_meter, "_PERIOD_S", 0.001)
    box = _Box()
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 7, 0)]

    assert meter.reading() is None  # starts the sampler; nothing measured yet
    await asyncio.sleep(0.01)
    box.slots["qwen"] = [_slot(0, 7, 3000)]
    box.now = 1.0
    await asyncio.sleep(0.01)
    assert meter.reading() == pytest.approx(3000.0)

    # Nobody has asked for longer than the idle window: the sampler winds down and forgets.
    box.now = 100.0
    await asyncio.sleep(0.01)
    assert meter._task is not None and meter._task.done()
    assert meter._value is None
    await meter.aclose()


async def test_a_reading_from_a_stuck_sampler_is_no_reading() -> None:
    box = _Box()
    meter = box.meter()
    meter._value, meter._value_at = 900.0, 0.0
    box.now = 60.0
    assert meter.reading() is None
    await meter.aclose()


async def test_the_sampler_backs_off_while_the_engine_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Asked every second for the life of the process, the sampler must not knock on (and
    log against) a gateway that is gone every second: after a few misses it slows down,
    and one good read restores the pace."""
    slept: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(prefill_meter.asyncio, "sleep", fake_sleep)
    box = _Box()
    box.states = None
    meter = box.meter()
    meter.reading()
    while len(slept) < 5:
        await real_sleep(0)
    assert slept[:5] == [1.0, 1.0, 30.0, 30.0, 30.0]

    box.states = {"qwen": "ready"}
    seen = len(slept)
    while len(slept) < seen + 2:
        await real_sleep(0)
    assert slept[-1] == 1.0
    await meter.aclose()


async def test_writing_slots_are_timed_off_the_engines_count_per_model() -> None:
    # A long answer on a model with nothing else finished in the window drew no decode line
    # (owner, 2026-12-17): the engine's own count says it is writing whoever narrates it.
    box = _Box()
    box.states = {"qwen": "ready", "oss": "ready"}
    box.slots = {"qwen": [_slot(0, 1, 9000, decoded=100)], "oss": [_slot(3, 5, 0, decoded=10)]}
    meter = box.meter()
    await box.tick(meter)
    assert meter.decode_now() is None  # met mid-answer: the first read is only a baseline
    box.slots = {
        "qwen": [_slot(0, 1, 9000, decoded=120), _slot(1, 2, 0, decoded=5)],
        "oss": [_slot(3, 5, 0, decoded=50)],
    }
    assert await box.tick(meter) is None  # writing is not reading
    # Kept apart, so the graph follows one model; the new stream has only a baseline yet.
    assert meter.decode_now() == {"qwen": pytest.approx(20.0), "oss": pytest.approx(40.0)}
    box.slots = {
        "qwen": [_slot(0, 1, 9000, decoded=140), _slot(1, 2, 0, decoded=45)],
        "oss": [],
    }
    await box.tick(meter)
    # Summed: three helpers on one model drew one helper's speed (owner, 2026-12-20).
    assert meter.decode_now() == {"qwen": pytest.approx(60.0)}  # 20 + 40


async def test_the_box_wide_output_sums_every_writing_slot_of_every_model() -> None:
    # Two helpers on one model read as one helper's speed in the top bar (owner, 2026-12-19):
    # the box is writing at both streams' speed together, plus anything on another model.
    box = _Box()
    box.states = {"qwen": "ready", "oss": "ready"}
    box.slots = {
        "qwen": [_slot(0, 1, 0, decoded=10), _slot(1, 2, 0, decoded=10)],
        "oss": [_slot(3, 5, 0, decoded=10)],
    }
    meter = box.meter()
    await box.tick(meter)
    assert meter.output_now() is None  # baselines only: nothing has been timed yet
    box.slots = {
        "qwen": [_slot(0, 1, 0, decoded=30), _slot(1, 2, 0, decoded=50)],
        "oss": [_slot(3, 5, 0, decoded=15)],
    }
    await box.tick(meter)
    assert meter.output_now() == pytest.approx(20.0 + 40.0 + 5.0)


async def test_a_new_answer_in_the_same_slot_is_timed_afresh_and_an_idle_one_drops_out() -> None:
    box = _Box()
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 1, 0, decoded=10)]
    await box.tick(meter)
    box.slots["qwen"] = [_slot(0, 1, 0, decoded=40)]
    await box.tick(meter)
    assert meter.decode_now() == {"qwen": pytest.approx(30.0)}
    box.slots["qwen"] = [_slot(0, 2, 0, decoded=500)]
    await box.tick(meter)
    assert meter.decode_now() is None
    box.slots["qwen"] = [{**_slot(0, 2, 0, decoded=520), "is_processing": False}]
    await box.tick(meter)
    assert meter.decode_now() is None


async def test_the_decode_reading_goes_stale_with_the_sampler() -> None:
    box = _Box()
    meter = box.meter()
    assert meter.decode_reading() is None
    meter._decode = {"qwen": 25.0}  # noqa: SLF001 - a sampler that has since stopped
    meter._value_at = box.now  # noqa: SLF001
    assert meter.decode_reading() == {"qwen": 25.0}
    box.now += 60.0
    assert meter.decode_reading() is None


async def test_the_output_reading_goes_stale_with_the_sampler() -> None:
    box = _Box()
    meter = box.meter()
    assert meter.output_reading() is None
    meter._output = 65.0  # noqa: SLF001 - a sampler that has since stopped
    meter._value_at = box.now  # noqa: SLF001
    assert meter.output_reading() == 65.0
    box.now += 60.0
    assert meter.output_reading() is None
