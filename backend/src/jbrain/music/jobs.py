"""Background music renders the Music launcher polls instead of holding a request open.

A 3 min XL track renders for longer than the tunnel's ~100 s edge timeout, so the old
single request came back a 502 while the box was still rendering (2026-12-14). A job runs
the same render on the event loop and records its step and its end, and the screen asks
after it every couple of seconds; nothing about the render itself changes.

Jobs live in this process only. A restart forgets them, which loses nothing that was saved:
a finished track is already a library row, and a render in flight dies with ComfyUI's caller
either way. Finished jobs are kept long enough for the screen to collect them, then dropped.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar
from uuid import uuid4

import structlog

from jbrain.image_gen.comfyui import OnProgress

log = structlog.get_logger()

T = TypeVar("T")

# Long enough for a phone that slept mid-render to wake and collect the result.
KEEP_FINISHED_S = 3600.0
# The renders run one at a time behind the render lock, so a handful is already a queue.
MAX_JOBS = 32


@dataclass
class Job(Generic[T]):
    id: str
    state: str = "running"  # running | done | failed
    step: int = 0
    total: int = 0
    # A failed job's HTTP status and owner-facing words, as the one-shot route would answer.
    status: int = 0
    detail: str = ""
    result: T | None = None
    finished_at: float | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)


class JobLimitError(Exception):
    """Too many renders are already waiting; the caller says so rather than queue more."""


class RenderJobs(Generic[T]):
    """The in-process job table. `classify` turns a render's exception into (status, detail),
    the same mapping the synchronous route applies, so a job fails in the same words."""

    def __init__(
        self,
        classify: Callable[[BaseException], tuple[int, str]],
        *,
        keep_s: float = KEEP_FINISHED_S,
        max_jobs: int = MAX_JOBS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._classify = classify
        self._keep_s = keep_s
        self._max_jobs = max_jobs
        self._clock = clock
        self._jobs: dict[str, Job[T]] = {}

    def start(self, run: Callable[[OnProgress], Awaitable[T]]) -> Job[T]:
        self._prune()
        if sum(1 for j in self._jobs.values() if j.finished_at is None) >= self._max_jobs:
            raise JobLimitError("too many renders are already waiting; try again shortly")
        job: Job[T] = Job(id=uuid4().hex)
        self._jobs[job.id] = job
        job.task = asyncio.create_task(self._drive(job, run))
        return job

    def get(self, job_id: str) -> Job[T] | None:
        self._prune()
        return self._jobs.get(job_id)

    async def _drive(self, job: Job[T], run: Callable[[OnProgress], Awaitable[T]]) -> None:
        def progress(step: int, total: int, _preview: bytes | None) -> None:
            job.step, job.total = step, total

        try:
            job.result = await run(progress)
            job.state = "done"
        except asyncio.CancelledError:
            job.state, job.status, job.detail = "failed", 409, "the render was stopped"
            raise
        except Exception as exc:
            try:
                job.status, job.detail = self._classify(exc)
            except Exception:
                # Not a render error (the store, the database, a bug): still an end, or the
                # screen would poll a job that reads "running" until it is pruned.
                job.status, job.detail = 500, "the render failed on the box"
                log.exception("music.job_crashed", job=job.id)
            job.state = "failed"
            log.info("music.job_failed", job=job.id, status=job.status, error=str(exc))
        finally:
            job.finished_at = self._clock()

    def _prune(self) -> None:
        now = self._clock()
        stale = [
            jid
            for jid, j in self._jobs.items()
            if j.finished_at is not None and now - j.finished_at > self._keep_s
        ]
        for jid in stale:
            del self._jobs[jid]
