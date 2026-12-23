"""The pairing QR on one of the house's TVs (docs/plans/ANDROID_APP_PLAN.md, "Pairing code from
Settings").

It casts through `cast.screens`, the api's one way onto a TV, but not through `cast.service`:
a notice is kept a week, frame and all, and this frame holds the enrollment code. It is drawn
in memory, handed to the TV and forgotten here; what is kept is which cast to take down. The
sidecar drops its copy on that stop.
"""

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from jbrain.cast import frame
from jbrain.cast.screens import NOT_ON_NETWORK, UP, Screens, TvOutcome

TITLE = "Pair a phone"
CLEAR_TRIES = 4
CLEAR_AGAIN_S = 5.0


class TvRefused(Exception):
    """The TV did not take the code; the words say why, for the owner."""


class PairingTv:
    """One code on one TV at a time. Showing and asking for a take-down take the lock in turn, so
    a take-down asked for while a TV is waking runs once it is up, and a code moved to another TV
    always clears the first. The clearing itself runs outside the lock, by cast id: a TV that is
    slow to let go must not hold up the next code, though that TV may refuse one meanwhile."""

    def __init__(self, screens: Screens) -> None:
        self._screens = screens
        self._lock = asyncio.Lock()
        self._up: tuple[str, str] | None = None
        # Held so a running take-down is not garbage collected.
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def tv_id(self) -> str | None:
        return self._up[0] if self._up is not None else None

    async def show(
        self, tv_id: str, payload: str, seconds: int, *, live: Callable[[], bool]
    ) -> None:
        """`live` says whether the code is still wanted, asked once it is this one's turn: a stop,
        a scan or a newer code may have come while it waited."""
        png = await asyncio.to_thread(frame.pairing, payload)
        async with self._lock:
            if not live():
                raise TvRefused("That code was stopped or used before the TV could show it.")
            # Named, so only our own last code is replaced, never a video the box is casting.
            replace: str | bool = False
            if self._up is not None and self._up[0] == tv_id:
                replace = self._up[1]
            else:
                self._clear_soon()
            out = await self._screens.frame(tv_id, "TV", png, seconds, TITLE, replace)
            if out.outcome not in UP:
                # Our last code on this TV, if there was one, died when this one was made.
                self._clear_soon()
                raise TvRefused(_why(out))
            self._up = (tv_id, out.cast_id or "")

    def take_down_soon(self) -> None:
        """In the background: the code is dead already, and a TV can take seconds to answer."""
        self._run(self._take_down())

    async def _take_down(self) -> None:
        async with self._lock:
            self._clear_soon()

    def _clear_soon(self) -> None:
        up, self._up = self._up, None
        if up is not None:
            self._run(self._clear(*up))

    async def _clear(self, tv_id: str, cast_id: str) -> None:
        # By cast id, so it never touches what is shown there next. Tried again because a TV
        # still waking has nothing up to quit yet; after that its own timer ends it.
        for attempt in range(CLEAR_TRIES):
            if attempt:
                await asyncio.sleep(CLEAR_AGAIN_S)
            if await self._screens.stop(tv_id, cast_id):
                return

    def _run(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def settled(self) -> None:
        """Wait for every take-down under way."""
        while self._tasks:
            await asyncio.gather(*self._tasks)
            # Gathering tasks already done never yields, and their discards need a turn to run.
            await asyncio.sleep(0)


def _why(out: TvOutcome) -> str:
    if out.outcome == "skipped" and out.why == NOT_ON_NETWORK:
        return "The box can't see that TV right now."
    if out.outcome == "skipped":
        why = out.why if out.why not in ("", "in use") else "something is playing"
        return f"That TV is in use: {why}."
    return "The box couldn't reach that TV."
