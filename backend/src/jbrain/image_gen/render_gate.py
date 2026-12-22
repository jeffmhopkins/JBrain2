"""The render core's one-at-a-time gate: which waiting render goes next.

ComfyUI runs one prompt at a time and two renders admitted against the same free memory would
each think they had all of it, so every render, image or track, from any chat or builder, holds
this gate for its whole admission, render and settle. A plain FIFO lock did that, but it let an
image, a song and another image take turns, and each turn freed the other's weights, restarted
ComfyUI to give the memory back and read 10-16 GB in again (owner, 2026-12-22: parallel agents
"blast each other's" models). So on release the gate prefers a waiter that wants the weights
already warm, and a waiter it passes over is passed at most `max_passes` times, so a lone job
for the other model waits for a short run of same-model jobs, never for a stream of them.

The gate hands itself straight to the chosen waiter rather than freeing and letting the woken
one race to re-acquire: between those two moments a plain lock read free while a whole render
was already queued (the "woken waiter" case `ImageRenderService._locked` used to probe for).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
from collections.abc import AsyncIterator, Callable, Hashable
from dataclasses import dataclass, field

# A waiter that wants other weights is passed over at most this many times: enough to batch a
# builder's run of pictures behind the one warm, short enough that a song is not starved.
MAX_PASSES = 2

# (renders ahead of this one, what holds the gate now): told to a waiter each time its place
# or the holder changes, so its card can say what it waits behind.
OnQueue = Callable[[int, str], None]


class GateBusyError(Exception):
    """The gate was held (or had a waiter) past what the caller was willing to wait."""


@dataclass(eq=False)
class _Ticket:
    key: Hashable | None
    label: str
    on_queue: OnQueue | None
    granted: asyncio.Future[None] = field(repr=False)
    passed: int = 0
    told: tuple[int, str] | None = None
    # The waiter's own context: a later place is told from whichever task released or left,
    # and a listener that reports to the waiter's card must reach that card, not theirs.
    context: contextvars.Context = field(default_factory=contextvars.copy_context, repr=False)


class RenderGate:
    def __init__(
        self,
        prefer: Callable[[], Hashable | None] = lambda: None,
        *,
        max_passes: int = MAX_PASSES,
    ) -> None:
        # The weights warm now, read at each hand-over (after the holder's settle, so it is what
        # the next render would find loaded).
        self._prefer = prefer
        self._max_passes = max_passes
        self._held: _Ticket | None = None
        self._waiters: list[_Ticket] = []

    def locked(self) -> bool:
        return self._held is not None

    def busy(self) -> bool:
        """Held, or promised to a waiter: either way an acquire now would queue."""
        return self._held is not None or bool(self._waiters)

    def holder(self) -> str:
        """The label of what holds the gate, or "" when free."""
        return self._held.label if self._held is not None else ""

    def waiting(self) -> int:
        return len(self._waiters)

    async def acquire(
        self,
        key: Hashable | None = None,
        *,
        label: str = "",
        wait_s: float | None = None,
        on_queue: OnQueue | None = None,
    ) -> None:
        """Take the gate. `key` names the weights this holder will need (None for a holder that
        loads nothing, such as a free); `wait_s` bounds the wait (GateBusyError past it, at once
        when 0 and anything holds or waits)."""
        loop = asyncio.get_running_loop()
        ticket = _Ticket(key=key, label=label, on_queue=on_queue, granted=loop.create_future())
        if self._held is None and not self._waiters:
            self._held = ticket
            return
        if wait_s is not None and wait_s <= 0:
            raise GateBusyError
        self._waiters.append(ticket)
        self._tell(ticket)
        try:
            if wait_s is None:
                await ticket.granted
            else:
                await asyncio.wait({ticket.granted}, timeout=wait_s)
        except BaseException:
            self._abandon(ticket)
            raise
        if not ticket.granted.done():
            self._abandon(ticket)
            raise GateBusyError

    def release(self) -> None:
        if self._held is None:
            raise RuntimeError("release of a render gate that is not held")
        self._held = None
        # A waiter cancelled this tick has a cancelled future but has not yet run to leave
        # the line: it can take nothing.
        self._waiters = [t for t in self._waiters if not t.granted.done()]
        if not self._waiters:
            return
        nxt = self._pick()
        self._waiters.remove(nxt)
        self._held = nxt
        nxt.granted.set_result(None)
        for ticket in self._waiters:
            self._tell(ticket)

    @contextlib.asynccontextmanager
    async def hold(
        self,
        key: Hashable | None = None,
        *,
        label: str = "",
        wait_s: float | None = None,
        on_queue: OnQueue | None = None,
    ) -> AsyncIterator[None]:
        await self.acquire(key, label=label, wait_s=wait_s, on_queue=on_queue)
        try:
            yield
        finally:
            self.release()

    def _pick(self) -> _Ticket:
        warm = self._prefer()
        if warm is not None:
            for i, ticket in enumerate(self._waiters):
                if ticket.key is None:
                    # A free (the owner's Settings action, the idle unload, a lend back to the
                    # language model) is never passed: a render ahead of it would only load
                    # the weights it is waiting to free.
                    break
                if any(t.passed >= self._max_passes for t in self._waiters[:i]):
                    break
                if ticket.key == warm:
                    for skipped in self._waiters[:i]:
                        skipped.passed += 1
                    return ticket
        return self._waiters[0]

    def _abandon(self, ticket: _Ticket) -> None:
        if ticket in self._waiters:
            self._waiters.remove(ticket)
            ticket.granted.cancel()
            for other in self._waiters:
                self._tell(other)
        elif self._held is ticket:
            # Granted in the same tick the caller was cancelled or timed out: hand it on, or the
            # gate stays held by a render that never ran.
            self.release()

    def _tell(self, ticket: _Ticket) -> None:
        if ticket.on_queue is None:
            return
        place = (self._waiters.index(ticket) + 1, self.holder())
        if place == ticket.told:
            return
        ticket.told = place
        with contextlib.suppress(Exception):
            ticket.context.run(ticket.on_queue, *place)
