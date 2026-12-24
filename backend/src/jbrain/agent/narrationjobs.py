"""Long narrations, spoken beside jerv's turn instead of inside its `video_assets` call.

Speech runs on the box's CPU (Kokoro in `tts-stt`), not the GPU, and a full news script of 40
lines held the turn for minutes on one "Speaking 40 narration line(s)" step, with the owner's
notes unread behind it (owner, 2026-12-24). So past `videoassettools.BACKGROUND_SPEECH_S` of
predicted speech the lines are spoken here and the tool returns at once. The chat's `wait`
ends when they land, and the next `video_assets` call hands jerv the saved manifest, so the
turn picks the work up again the way it does after a video render.

One narration per chat at a time: a second call would gather from a manifest the first is
still about to replace. Jobs live in this process only, like music renders: a restart drops
one in flight, and a finished one is already its manifest row.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import structlog

from jbrain.agent.clock import Pending
from jbrain.agent.loop import ToolOutput

log = structlog.get_logger()

# An hour: a turn that ended before its narration did still finds the result on its next call.
KEEP_FINISHED_S = 3600.0
_STOPPED = "The narration was stopped before it finished."
_FAILED = "The narration could not be spoken because of an error on the box."


@dataclass
class NarrationJob:
    id: uuid.UUID
    chat: uuid.UUID
    lines: int
    predicted_s: float
    started_at: float
    spoken: int = 0
    state: str = "speaking"  # speaking | done | failed | stopped
    # What the tool would have answered had it waited: the summary, or the failure's sentence.
    result: ToolOutput | str = ""
    reported: bool = False
    finished_at: float | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    task: asyncio.Task[None] | None = field(default=None, repr=False)


# Speaks the lines, counting each into the job, and saves the manifest. It returns the summary
# (a ToolOutput), or a bare sentence when the speech could not be had.
Run = Callable[[NarrationJob], Awaitable[ToolOutput | str]]


class NarrationJobs:
    def __init__(
        self, *, keep_s: float = KEEP_FINISHED_S, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._keep_s = keep_s
        self._clock = clock
        self._jobs: dict[uuid.UUID, NarrationJob] = {}

    def start(self, chat: uuid.UUID, run: Run, *, lines: int, predicted_s: float) -> NarrationJob:
        self._prune()
        job = NarrationJob(
            id=uuid.uuid4(),
            chat=chat,
            lines=lines,
            predicted_s=predicted_s,
            started_at=self._clock(),
        )
        self._jobs[job.id] = job
        job.task = asyncio.create_task(self._drive(job, run))
        return job

    def speaking(self, chat: uuid.UUID) -> NarrationJob | None:
        return next(
            (j for j in self._jobs.values() if j.chat == chat and j.state == "speaking"), None
        )

    def take_finished(self, chat: uuid.UUID) -> NarrationJob | None:
        """The chat's narration that ended and has not been handed to jerv yet, now handed."""
        self._prune()
        for job in self._jobs.values():
            if job.chat == chat and job.finished_at is not None and not job.reported:
                job.reported = True
                return job
        return None

    def pending_for(self, chat: uuid.UUID) -> list[Pending]:
        """The chat's narration still speaking, for its `wait` to end on when it lands."""
        return [
            Pending(ended=j.ended, outcome=lambda j=j: _outcome(j))
            for j in self._jobs.values()
            if j.chat == chat and j.state == "speaking"
        ]

    def seconds(self, job: NarrationJob) -> int:
        return max(0, round(self._clock() - job.started_at))

    async def stop(self, chat: uuid.UUID) -> NarrationJob | None:
        """End the chat's narration: the job, then "stopped", or "done" when its lines were
        already spoken and the save it had begun went through. None when nothing was speaking."""
        job = self.speaking(chat)
        if job is None or job.task is None:
            return None
        job.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await job.task
        if job.finished_at is None:
            # Cancelled before its first step ran, so `_drive` never got to say so.
            job.state, job.result = "stopped", _STOPPED
            job.finished_at = self._clock()
            job.ended.set()
        # Stopped on jerv's own ask: there is nothing to hand it later.
        job.reported = True
        return job

    async def close(self) -> None:
        tasks = [j.task for j in self._jobs.values() if j.task is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(BaseException):
                await task

    async def _drive(self, job: NarrationJob, run: Run) -> None:
        try:
            job.result = await run(job)
            job.state = "done" if isinstance(job.result, ToolOutput) else "failed"
        except asyncio.CancelledError:
            job.state, job.result = "stopped", _STOPPED
        except Exception:  # noqa: BLE001 - a job that dies must not read as still speaking
            log.exception("narration.background_failed", chat=str(job.chat))
            job.state, job.result = "failed", _FAILED
        finally:
            job.finished_at = self._clock()
            job.ended.set()
        log.info(
            "narration.background_ended",
            chat=str(job.chat),
            lines=job.lines,
            state=job.state,
            elapsed_s=job.finished_at - job.started_at,
        )

    def _prune(self) -> None:
        now = self._clock()
        for key, job in list(self._jobs.items()):
            if job.finished_at is not None and now - job.finished_at > self._keep_s:
                del self._jobs[key]


def where(job: NarrationJob, seconds: int) -> str:
    """A narration still speaking, in words, for the tool's answer while it runs."""
    return (
        f"The narration of {job.lines} lines is still being spoken: {job.spoken} of"
        f" {job.lines} done after {_span(seconds)} (about {_span(round(job.predicted_s))} of"
        " speech in all)."
    )


def _span(seconds: int) -> str:
    minutes, secs = divmod(seconds, 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def _outcome(job: NarrationJob) -> str:
    if job.state == "done":
        return (
            f"the narration of {job.lines} lines you started is spoken and saved; call"
            " video_assets with nothing to get the manifest and each line's length."
        )
    return f"the narration you started did not finish: {job.result}"
