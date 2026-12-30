"""A card scan's thinking, streamed live to the stack's screen (REAL_STREAMING_PLAN.md S4).

The scan runs in the worker, so its steps' thinking crosses to the api the way the meal
estimate's does: through the live hub (`live_hub.py`), one key per step of one scan
(`cards:<stack>:<scan>:<step>`, so a rescan's replay never carries the last scan's steps, whose
indices it reuses), with offsets in UTF-16 units into that step's thinking. The stack row
still stores the trace once a second; that is the record a screen reads when the step is done,
never the live view.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext
from jbrain.live_hub import LivePublisher, units


def step_key(stack_id: str, scan_id: str, step: int) -> str:
    return f"{prefix(stack_id, scan_id)}{step}"


def prefix(stack_id: str, scan_id: str) -> str:
    """Every step of one scan of a stack, as the hub matches a subscription that ends in `:`."""
    return f"cards:{stack_id}:{scan_id}:"


def step_of(key: str) -> int | None:
    """The step a key names, or None for one that names none: the channel is the database's,
    so a key under a stack's prefix is checked rather than trusted."""
    tail = key.rsplit(":", 1)[-1]
    return int(tail) if tail.isascii() and tail.isdigit() and len(tail) <= 6 else None


class StepFeed:
    """Each step's publisher, made when the step first thinks. `run` tells one scan of a stack
    from the next, whose steps count from zero again."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
        stack_id: str,
        scan_id: str,
        run: int,
    ) -> None:
        self._maker = maker
        self._ctx = ctx
        self._stack_id = stack_id
        self._scan_id = scan_id
        self._run = run
        self._steps: dict[int, tuple[LivePublisher, int]] = {}

    def push(self, step: int, text: str) -> None:
        if not text:
            return
        publisher, sent = self._steps.get(step) or (
            LivePublisher(
                self._maker, self._ctx, step_key(self._stack_id, self._scan_id, step), self._run
            ),
            0,
        )
        publisher.push(sent, text)
        self._steps[step] = (publisher, sent + units(text))

    async def flush(self, step: int, *, force: bool = False) -> None:
        held = self._steps.get(step)
        if held is not None:
            await held[0].flush(force=force)
