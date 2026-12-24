"""The background narration registry (jbrain.agent.narrationjobs): how a job ends, what it hands
over and when, and what the chat's `wait` hears. The speaking itself is test_videoassettools.py's.
"""

from __future__ import annotations

import asyncio
import uuid

from jbrain.agent.loop import ToolOutput
from jbrain.agent.narrationjobs import NarrationJob, NarrationJobs, where

CHAT = uuid.UUID("11111111-1111-4111-8111-111111111111")
OTHER = uuid.UUID("22222222-2222-4222-8222-222222222222")


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


async def test_a_job_counts_its_lines_and_hands_its_summary_over_once() -> None:
    clock = _Clock()
    jobs = NarrationJobs(clock=clock)
    go = asyncio.Event()

    async def run(job: NarrationJob) -> ToolOutput:
        job.spoken += 1
        await go.wait()
        job.spoken += 1
        return ToolOutput("saved", result_brief="2 lines")

    job = jobs.start(CHAT, run, lines=2, predicted_s=95)
    await asyncio.sleep(0)
    clock.now += 65
    assert jobs.speaking(CHAT) is job and jobs.speaking(OTHER) is None
    assert where(job, jobs.seconds(job)) == (
        "The narration of 2 lines is still being spoken: 1 of 2 done after 1m 05s"
        " (about 1m 35s of speech in all)."
    )
    assert jobs.take_finished(CHAT) is None
    assert jobs.pending_for(OTHER) == []
    go.set()
    (pending,) = jobs.pending_for(CHAT)
    await asyncio.wait_for(pending.ended.wait(), timeout=5)
    assert job.state == "done" and "spoken and saved" in pending.outcome()
    taken = jobs.take_finished(CHAT)
    assert taken is not None and taken is job
    assert taken.result == "saved"
    assert jobs.take_finished(CHAT) is None


async def test_a_sentence_is_a_failure_and_a_crash_is_a_generic_one() -> None:
    jobs = NarrationJobs()

    async def refused(_job: NarrationJob) -> str:
        return "The speech service failed."

    async def crashed(_job: NarrationJob) -> ToolOutput:
        raise RuntimeError("bug")

    first = jobs.start(CHAT, refused, lines=3, predicted_s=70)
    second = jobs.start(OTHER, crashed, lines=3, predicted_s=70)
    await asyncio.wait_for(first.ended.wait(), timeout=5)
    await asyncio.wait_for(second.ended.wait(), timeout=5)
    assert first.state == "failed" and first.result == "The speech service failed."
    assert second.state == "failed" and "error on the box" in str(second.result)


async def test_a_finished_job_is_forgotten_after_its_keep_and_close_stops_the_rest() -> None:
    clock = _Clock()
    jobs = NarrationJobs(keep_s=60, clock=clock)

    async def quick(_job: NarrationJob) -> ToolOutput:
        return ToolOutput("saved")

    async def forever(_job: NarrationJob) -> ToolOutput:
        await asyncio.Event().wait()
        raise AssertionError

    done = jobs.start(CHAT, quick, lines=1, predicted_s=61)
    await asyncio.wait_for(done.ended.wait(), timeout=5)
    clock.now += 61
    assert jobs.take_finished(CHAT) is None
    slow = jobs.start(OTHER, forever, lines=1, predicted_s=61)
    await asyncio.sleep(0)
    await jobs.close()
    assert slow.state == "stopped" and slow.ended.is_set()
    assert await jobs.stop(OTHER) is None
