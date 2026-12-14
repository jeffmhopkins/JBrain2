"""The Music launcher's background renders (music/jobs.py): a job records its steps and its
end, fails in the words the one-shot route would use, says when it was stopped, is forgotten
an hour after it ends, and a full queue is refused rather than grown."""

import asyncio

import pytest
from fastapi import HTTPException

from jbrain.api import music_render
from jbrain.image_gen.comfyui import ImageGenError, OnProgress
from jbrain.image_gen.render import NoRoomError
from jbrain.music.jobs import JobLimitError, RenderJobs


def _classify(exc: BaseException) -> tuple[int, str]:
    return 503, f"classified: {exc}"


async def _settle(job_task: asyncio.Task[None] | None) -> None:
    assert job_task is not None
    with pytest.raises(asyncio.CancelledError):
        await job_task


async def test_a_job_records_its_steps_and_its_result() -> None:
    gate = asyncio.Event()

    async def run(progress: OnProgress) -> str:
        progress(3, 8, None)
        await gate.wait()
        return "track"

    jobs: RenderJobs[str] = RenderJobs(_classify)
    job = jobs.start(run)
    await asyncio.sleep(0)
    assert (job.state, job.step, job.total) == ("running", 3, 8)
    gate.set()
    assert job.task is not None
    await job.task
    assert (job.state, job.result, jobs.get(job.id)) == ("done", "track", job)


async def test_a_failure_is_classified() -> None:
    async def run(_progress: OnProgress) -> str:
        raise NoRoomError("no room")

    jobs: RenderJobs[str] = RenderJobs(_classify)
    job = jobs.start(run)
    assert job.task is not None
    await job.task
    assert (job.state, job.status, job.detail) == ("failed", 503, "classified: no room")


async def test_a_crash_outside_the_render_still_ends_the_job() -> None:
    """A store or database error is not a render error: `classify` lets it through, and the
    job must still end rather than read "running" until it is pruned."""

    async def run(_progress: OnProgress) -> str:
        raise RuntimeError("blob store down")

    def strict(exc: BaseException) -> tuple[int, str]:
        raise exc

    jobs: RenderJobs[str] = RenderJobs(strict, max_jobs=1)
    job = jobs.start(run)
    assert job.task is not None
    await job.task
    assert (job.state, job.status) == ("failed", 500)
    jobs.start(run)  # the crashed job no longer holds the only place


async def test_a_cancelled_job_reads_as_stopped() -> None:
    async def run(_progress: OnProgress) -> str:
        await asyncio.Event().wait()
        return "never"

    jobs: RenderJobs[str] = RenderJobs(_classify)
    job = jobs.start(run)
    await asyncio.sleep(0)
    assert job.task is not None
    job.task.cancel()
    await _settle(job.task)
    assert (job.state, job.status) == ("failed", 409)


async def test_a_finished_job_is_forgotten_after_the_keep_time() -> None:
    now = [0.0]

    async def run(_progress: OnProgress) -> str:
        return "t"

    jobs: RenderJobs[str] = RenderJobs(_classify, keep_s=60.0, clock=lambda: now[0])
    job = jobs.start(run)
    assert job.task is not None
    await job.task
    now[0] = 59.0
    assert jobs.get(job.id) is job
    now[0] = 61.0
    assert jobs.get(job.id) is None


async def test_a_full_queue_is_refused() -> None:
    gate = asyncio.Event()

    async def run(_progress: OnProgress) -> str:
        await gate.wait()
        return "t"

    jobs: RenderJobs[str] = RenderJobs(_classify, max_jobs=1)
    first = jobs.start(run)
    with pytest.raises(JobLimitError):
        jobs.start(run)
    gate.set()
    assert first.task is not None
    await first.task


def test_classify_maps_each_render_error_and_lets_a_bug_through() -> None:
    assert music_render.classify(NoRoomError("n"))[0] == 503
    assert music_render.classify(ImageGenError("x")) == (502, "the music model did not respond")
    with pytest.raises(RuntimeError):
        music_render.classify(RuntimeError("bug"))


async def test_the_start_route_says_so_when_the_queue_is_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from typing import Any

    class _Full:
        def start(self, _run: object) -> None:
            raise JobLimitError("too many renders are already waiting")

    request: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(music_jobs=_Full())))
    body = music_render.GenerateMusicRequest(prompt="x")
    with pytest.raises(HTTPException) as exc:
        await music_render.start_music_job(body, object(), request)  # type: ignore[arg-type]
    assert exc.value.status_code == 429
