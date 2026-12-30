"""A card scan's thinking, streamed live to the stack's screen (REAL_STREAMING_PLAN.md S4).

The scan runs in the worker, so its steps' thinking crosses to the api the way the meal
estimate's does: through `food.live`'s NOTIFY hub, one key per step (`cards:<stack>:<step>`),
with offsets in UTF-16 units into that step's thinking. The stack row still stores the trace
once a second; that is the record a screen reads when the step is done, never the live view.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext
from jbrain.food.live import LivePublisher, units


def step_key(stack_id: str, step: int) -> str:
    return f"{prefix(stack_id)}{step}"


def prefix(stack_id: str) -> str:
    """Every step of a stack's scan, as the hub matches a subscription that ends in `:`."""
    return f"cards:{stack_id}:"


class StepFeed:
    """Each step's publisher, made when the step first thinks. `run` tells one scan of a stack
    from the next, whose steps count from zero again."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
        stack_id: str,
        run: int,
    ) -> None:
        self._maker = maker
        self._ctx = ctx
        self._stack_id = stack_id
        self._run = run
        self._steps: dict[int, tuple[LivePublisher, int]] = {}

    def push(self, step: int, text: str) -> None:
        if not text:
            return
        publisher, sent = self._steps.get(step) or (
            LivePublisher(self._maker, self._ctx, step_key(self._stack_id, step), self._run),
            0,
        )
        publisher.push(sent, text)
        self._steps[step] = (publisher, sent + units(text))

    async def flush(self, step: int, *, force: bool = False) -> None:
        held = self._steps.get(step)
        if held is not None:
            await held[0].flush(force=force)
