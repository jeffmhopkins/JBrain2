"""Background model work waits while the owner dictates.

Speech recognition shares the box with the local models. The owner, 2026-12-28, saw live
words fall a sentence behind while a batch of 64 model jobs ran ("sometimes I talk for a whole
sentence before it actually transcribes it"): each live call took twice as long, and a phrase
fell far enough behind that the box set its live words aside. So while a listening is live, a
NEW local call made for background work (a worker job, a debug batch, anything no
owner-facing surface named) waits before it starts. The owner's chats, Dave,
games and Clean up name themselves and never wait, and a call already running is let finish.

One settings row both processes read, as `drain.AdmissionGate` is: the api marks it as audio
arrives, and the worker's jobs see it within `TTL_S`. The row is a wall-clock deadline, so a
listening that ends without a word (the phone lost its road) holds nothing for long, and a
call never waits more than `MAX_WAIT_S`, however long the owner talks.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable

from jbrain import model_calls

# How long the hold outlasts the last audio: a pause between two phrases is not the end.
HOLD_S = 20.0
# How often the api rewrites the row while audio keeps coming.
WRITE_EVERY_S = 5.0
# How long a read of the row is trusted.
TTL_S = 1.0
POLL_S = 0.5
# The longest a background call waits: a job is late, never stuck behind a long dictation.
MAX_WAIT_S = 90.0


def background(about: model_calls.About, *, jobs: bool) -> bool:
    """A call no owner-facing surface named, one the debug console set going, or, where
    [jobs] (the worker), a job's. The api's own JOBS-named calls are requests the owner waits
    on (a task's rule read, a song named), so they don't wait there."""
    if about.activity == "" or about.via == model_calls.DEBUG_TOKEN:
        return True
    return jobs and about.activity == model_calls.JOBS


def until_from(value: object) -> float:
    """The hold's deadline (epoch seconds) a stored row gives, 0 for none or a malformed one."""
    if not isinstance(value, dict):
        return 0.0
    until = value.get("until")
    return float(until) if isinstance(until, int | float) else 0.0


class DictationHold:
    """One per process: the api marks it, the router of each process waits on it."""

    def __init__(
        self,
        load: Callable[[], Awaitable[object]],
        save: Callable[[dict[str, object]], Awaitable[None]] | None = None,
        *,
        jobs: bool = False,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._load = load
        self._save = save
        self._jobs = jobs
        self._clock = clock
        self._wall = wall
        self._sleep = sleep
        self._until = 0.0
        self._read_at: float | None = None
        self._written_at = -WRITE_EVERY_S
        self._writes: set[asyncio.Task[None]] = set()

    def mark(self) -> None:
        """Audio is arriving: hold background work until `HOLD_S` after it stops. Never waits,
        so the phrase it is called from is not slowed by the write."""
        now = self._clock()
        if self._save is None or now - self._written_at < WRITE_EVERY_S:
            return
        self._written_at = now
        until = self._wall() + HOLD_S
        # Held here at once, so this process doesn't wait on its own write to see it.
        self._until = max(self._until, until)
        task = asyncio.ensure_future(self._write({"until": until}))
        self._writes.add(task)
        task.add_done_callback(self._writes.discard)

    async def _write(self, row: dict[str, object]) -> None:
        assert self._save is not None
        with contextlib.suppress(Exception):
            await self._save(row)

    async def _held(self) -> bool:
        now = self._clock()
        if self._read_at is None or now - self._read_at >= TTL_S:
            self._read_at = now
            row: object = None
            with contextlib.suppress(Exception):
                row = await self._load()
            self._until = max(until_from(row), self._until if self._save else 0.0)
        return self._until > self._wall()

    async def wait(self) -> bool:
        """True once a background call waited out a dictation; False when it needn't wait."""
        if not background(model_calls.current(), jobs=self._jobs) or not await self._held():
            return False
        deadline = self._clock() + MAX_WAIT_S
        while self._clock() < deadline:
            await self._sleep(POLL_S)
            if not await self._held():
                break
        return True


def gate(
    admission: Callable[[], Awaitable[bool]], hold: DictationHold
) -> Callable[[], Awaitable[bool]]:
    """The router's local gate: the engine switch's drain, then the dictation hold. True when
    either waited, so the router resolves the call again."""

    async def wait() -> bool:
        drained = await admission()
        held = await hold.wait()
        return drained or held

    return wait
