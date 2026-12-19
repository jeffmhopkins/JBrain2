"""The helpers one streaming root turn runs beside jerv (docs/plans/JERV_HELPERS_PLAN.md).

`spawn_subagent` on a streaming /chat turn starts its children here and returns at once, so
jerv keeps working in its own stream while they run; `wait_subagents` collects them. The crew
belongs to the turn: the loop that made it closes it when the turn ends, cancelling any child
still running, so a helper never outlives the turn that asked for it.

One semaphore covers every fan of the turn, so the parallel cap holds across spawn calls, not
just within one. It imports nothing from the loop or the spawn service (both use it).
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection
from dataclasses import dataclass, field
from typing import Any

WAIT_TOOL = "wait_subagents"


def _plain(results: list[Any]) -> str:
    return "Helper results:\n\n" + "\n\n".join(str(r) for r in results)


@dataclass
class _Helper:
    label: str
    task: "asyncio.Task[Any]"
    collected: bool = False


@dataclass
class HelperCrew:
    """Running and finished helpers of one root turn, keyed by their child session id."""

    helpers: dict[str, _Helper] = field(default_factory=dict)
    # Set by the first spawn of the turn, once the route (and so the parallel cap) is known.
    semaphore: asyncio.Semaphore | None = None
    # The call the loop is dispatching. A helper keeps emitting after its spawn call returned,
    # so it stamps its events with the spawn call's id rather than whichever call is running.
    call_id: str = ""
    # How the spawn service words results for the model, so the loop's own wait (an answer
    # written with helpers unread) frames them exactly as `wait_subagents` does.
    describe: Callable[[list[Any]], str] = _plain
    # Model rounds merged with the helpers' events, closed when the turn ends mid-round.
    streams: list[AsyncGenerator[Any, None]] = field(default_factory=list)

    def start(self, child_id: str, label: str, work: Awaitable[Any]) -> None:
        self.helpers[child_id] = _Helper(label, asyncio.ensure_future(work))

    def uncollected(self) -> list[str]:
        """Helpers jerv has not read yet, running or finished, in start order."""
        return [cid for cid, h in self.helpers.items() if not h.collected]

    def running(self) -> list[str]:
        return [cid for cid, h in self.helpers.items() if not h.task.done()]

    def label(self, child_id: str) -> str:
        return self.helpers[child_id].label

    async def collect(
        self, child_ids: Collection[str] | None = None, *, first: bool = False
    ) -> list[tuple[str, Any]]:
        """Wait for the named helpers (all unread ones by default) and hand back each finished,
        unread one's result once, in start order. With `first`, return as soon as one is done.
        An id this crew never started is ignored, so a model's typo cannot block the turn."""
        wanted = [
            cid
            for cid in (self.uncollected() if child_ids is None else child_ids)
            if cid in self.helpers and not self.helpers[cid].collected
        ]
        tasks = [self.helpers[cid].task for cid in wanted]
        if tasks:
            await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED if first else asyncio.ALL_COMPLETED,
            )
        out: list[tuple[str, Any]] = []
        for cid in wanted:
            h = self.helpers[cid]
            if not h.task.done():
                continue
            # Every finished helper is read once, even one that ended with no result, or it
            # would stay unread and hold every answer of the turn.
            h.collected = True
            if not h.task.cancelled() and h.task.exception() is None:
                out.append((cid, h.task.result()))
        return out

    async def aclose(self) -> None:
        """Cancel every helper still running and wait for each to settle its run row."""
        pending = [h.task for h in self.helpers.values() if not h.task.done()]
        for t in pending:
            t.cancel()
        # gather, not a suppressed await per task: a cancel aimed at the turn itself while it
        # closes must still reach the turn.
        await asyncio.gather(*pending, return_exceptions=True)
