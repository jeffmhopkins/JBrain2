"""The box-wide prefill meter: every ready model's busy, not-yet-answering slots."""

from __future__ import annotations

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

    async def read(self, model: str) -> list[dict[str, object]]:
        self.reads.append(model)
        if model not in self.slots:
            raise RuntimeError("not resident")
        return self.slots[model]

    def meter(self) -> PrefillMeter:
        return PrefillMeter(self.running_states, self.read, clock=lambda: self.now)

    async def tick(self, meter: PrefillMeter, seconds: float = 1.0) -> float | None:
        self.now += seconds
        return await meter.reading()


async def test_a_prefill_seen_from_zero_is_timed_from_that_read() -> None:
    box = _Box()
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 7, 0)]
    assert await box.tick(meter) is None  # nothing eaten yet: no speed, never zero
    box.slots["qwen"] = [_slot(0, 7, 2048)]
    assert await box.tick(meter) == pytest.approx(2048.0)


async def test_a_prefill_met_midway_is_timed_from_the_previous_poll() -> None:
    # An image turn can be a batch in by the first read (owner, 2026-12-15). The slot was idle
    # a poll ago, so the task began after it: timing from there can only understate.
    box = _Box()
    meter = box.meter()
    assert await box.tick(meter) is None
    box.slots["qwen"] = [_slot(0, 7, 1500)]
    assert await box.tick(meter) == pytest.approx(1500.0)


async def test_a_prefill_met_midway_with_no_earlier_poll_waits_for_a_move() -> None:
    box = _Box()
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 7, 4096)]
    assert await box.tick(meter) is None
    box.slots["qwen"] = [_slot(0, 7, 6144)]
    assert await box.tick(meter, 2.0) == pytest.approx(1024.0)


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


async def test_a_model_that_is_not_ready_is_never_read() -> None:
    # Reaching a starting model through the gateway would block on, or trigger, its load.
    box = _Box()
    box.states = {"qwen": "starting"}
    meter = box.meter()
    assert await box.tick(meter) is None
    assert box.reads == []


async def test_one_unreadable_model_is_skipped_and_a_dead_gateway_reads_none() -> None:
    box = _Box()
    box.states = {"gone": "ready", "qwen": "ready"}
    meter = box.meter()
    box.slots["qwen"] = [_slot(0, 1, 0)]
    await box.tick(meter)
    box.slots["qwen"] = [_slot(0, 1, 800)]
    assert await box.tick(meter) == pytest.approx(800.0)

    box.states = None
    assert await box.tick(meter) is None


async def test_one_read_a_second_however_many_streams_ask() -> None:
    box = _Box()
    meter = box.meter()
    box.now = 1.0
    for _ in range(4):
        await meter.reading()
    assert box.reads == ["qwen"]


async def test_a_stale_previous_poll_does_not_time_a_prefill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Nobody watching means nobody polling: a poll from a minute ago would time this prefill
    # from a minute ago.
    monkeypatch.setattr(prefill_meter, "_CONTINUOUS_S", 2.5)
    box = _Box()
    meter = box.meter()
    await box.tick(meter)
    box.slots["qwen"] = [_slot(0, 7, 4096)]
    assert await box.tick(meter, 60.0) is None
