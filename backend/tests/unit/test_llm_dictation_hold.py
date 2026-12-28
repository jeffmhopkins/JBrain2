"""The dictation hold: background model work waits while the owner dictates; owner-facing
work never does, and nothing waits past the cap or a lapsed row."""

from __future__ import annotations

import asyncio

import pytest

from jbrain import model_calls
from jbrain.llm import dictation_hold
from jbrain.llm.dictation_hold import DictationHold


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, s: float) -> None:
        self.now += s


def _hold(
    row: list[object], clock: Clock, saved: list[dict[str, object]] | None = None
) -> DictationHold:
    async def load() -> object:
        return row[0]

    async def save(r: dict[str, object]) -> None:
        assert saved is not None
        saved.append(r)
        row[0] = r

    return DictationHold(
        load, save if saved is not None else None, clock=clock, wall=clock, sleep=clock.sleep
    )


async def test_background_work_waits_out_a_dictation() -> None:
    clock = Clock()
    row: list[object] = [{"until": clock.now + 3}]
    hold = _hold(row, clock)
    assert await hold.wait() is True
    assert clock.now >= 1003


async def test_owner_facing_work_never_waits() -> None:
    clock = Clock()
    hold = _hold([{"until": clock.now + 60}], clock)
    with model_calls.about(activity=model_calls.CHAT):
        assert await hold.wait() is False
    with model_calls.about(activity=model_calls.ASSISTANT):
        assert await hold.wait() is False
    assert clock.now == 1000


async def test_a_job_waits_in_the_worker_but_not_in_the_api() -> None:
    clock = Clock()
    api = _hold([{"until": clock.now + 60}], clock)
    with model_calls.about(activity=model_calls.JOBS, ref="task:rule"):
        # A request the owner waits on (a task's rule read), named as a job.
        assert await api.wait() is False
    with model_calls.about(activity=model_calls.JOBS):
        model_calls.mark_via(model_calls.DEBUG_TOKEN)
        assert await api.wait() is True


async def test_a_job_waits_but_never_past_the_cap() -> None:
    clock = Clock()

    async def load() -> object:
        return {"until": clock.now + 10_000}

    hold = DictationHold(load, jobs=True, clock=clock, wall=clock, sleep=clock.sleep)
    with model_calls.about(activity=model_calls.JOBS):
        assert await hold.wait() is True
    assert clock.now - 1000 == pytest.approx(dictation_hold.MAX_WAIT_S, abs=1)


@pytest.mark.parametrize("row", [None, {"until": 999.0}, {"until": "x"}, "junk"])
async def test_no_row_a_lapsed_one_or_a_malformed_one_holds_nothing(row: object) -> None:
    clock = Clock()
    assert await _hold([row], clock).wait() is False


async def test_a_load_that_fails_holds_nothing() -> None:
    clock = Clock()

    async def load() -> object:
        raise RuntimeError("db down")

    assert await DictationHold(load, clock=clock, wall=clock, sleep=clock.sleep).wait() is False


async def test_marking_writes_a_deadline_at_most_every_few_seconds() -> None:
    clock = Clock()
    saved: list[dict[str, object]] = []
    hold = _hold([None], clock, saved)
    hold.mark()
    hold.mark()
    await asyncio.sleep(0)
    assert saved == [{"until": 1000 + dictation_hold.HOLD_S}]
    clock.now += dictation_hold.WRITE_EVERY_S
    hold.mark()
    await asyncio.sleep(0)
    assert len(saved) == 2
    # This process holds at once, without waiting on its write to be read back.
    assert await hold.wait() is True


async def test_the_gate_says_whether_either_waited() -> None:
    clock = Clock()

    async def drained() -> bool:
        return False

    open_hold = _hold([None], clock)
    assert await dictation_hold.gate(drained, open_hold)() is False

    async def switched() -> bool:
        return True

    assert await dictation_hold.gate(switched, open_hold)() is True
