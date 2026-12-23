"""What one turn may do with shared pads (docs/archive/SHARED_PADS_PLAN.md S2).

`/chat` makes a pass for a root Jerv chat whose owner switched shared pads on, and a scheduled
task's run for its own chat when the task uses pads (`agent/task_pads.py`); every other loop
leaves `ToolContext.shared_pads` at None, and a `shared:` name refuses there. The pass also
carries whether this chat has read outside text, set from the chat at the turn's start and by
the loop as each result comes in, so a write later in the same turn is marked. The database is
still the firewall: the pass only decides what the tools offer and what they mark. Imports
nothing from the loop, which uses it.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import structlog

log = structlog.get_logger(__name__)


@dataclass
class SharedPadPass:
    chat: uuid.UUID
    # The chat has read outside text: at the turn's start (`agent_sessions.outside_text_at`) or
    # since, by a result the loop counted (`outside_text.reads_outside`) or a marked pad span.
    outside: bool = False
    # Records the flag on the chat, once. None in a test, which keeps the flag in memory only.
    persist: Callable[[], Awaitable[None]] | None = None
    # The version of each pad this turn last read whole or wrote, by pad id: a whole-text write
    # (a tidy or a merge) lands only over the version Jerv saw.
    seen: dict[uuid.UUID, int] = field(default_factory=dict)
    # A task run's own pad, which its tools call `shared:task`; None everywhere else.
    task_pad: uuid.UUID | None = None
    # A task's run, whose chat makes no pads of its own (migration 0364 refuses it too).
    task_run: bool = False
    _persisted: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        # A chat that starts marked already has the flag recorded.
        self._persisted = self.outside

    async def recorded(self) -> bool:
        """Whether the chat's flag is on the chat itself, trying once more if it is not yet."""
        if self.outside and not self._persisted:
            await self.mark()
        return self._persisted or not self.outside

    async def mark(self) -> None:
        self.outside = True
        if self._persisted or self.persist is None:
            return
        try:
            await self.persist()
        except Exception:  # noqa: BLE001 — the turn's record sets it too; a write must not end the turn
            log.warning("shared_pads.outside_persist_failed", exc_info=True)
            return
        self._persisted = True
