"""A scheduled task's run and shared pads (docs/archive/SHARED_PADS_PLAN.md S4).

A Jerv task's allowances name shared pads Off / Read / Edit and may turn its own pad on. A run
turns those into what the owner's taps would have written for the run's own chat: the chat's
switch on, a grant per pad that lapses `WINDOW_S` from the start, as a cast grant does. The
task's own pad is no grant at all: the database gives it to the chat of a run of that task, for
the same half hour, while the task has it on (migration 0364). The run's turn then gets the
pass `/chat` would build, and the brief, so its tools and marks work as in a chat.

When the run ends the switch goes back off and its grants go, whatever ended it: a chat the
owner opens later holds only what he gives it. Should that never happen (the box stopped
mid-run), the grants still lapse, the task's own pad still closes at half an hour, and the
database refuses a run's chat making a pad of its own (migration 0364).
"""

from __future__ import annotations

import uuid

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.shared_pad_pass import SharedPadPass
from jbrain.agent.sharedpadtools import pads_block, record_outside
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.shared_pads import SharedPadRepo, owner_pad_context
from jbrain.tasks.allowances import WINDOW_S
from jbrain.tasks.repo import TaskInfo

log = structlog.get_logger(__name__)


class TaskPads:
    def __init__(
        self, maker: async_sessionmaker[AsyncSession], repo: SharedPadRepo | None = None
    ) -> None:
        self._maker = maker
        self._repo = repo or SharedPadRepo()

    async def open(
        self, owner_ctx: SessionContext, task: TaskInfo, chat_id: str
    ) -> tuple[SharedPadPass, str] | None:
        """The run's pass and brief, or None when its task uses no pads. A failure costs the
        run its pads, logged, never the run."""
        allow = task.allowances
        if task.agent != "jerv" or not allow.uses_pads():
            return None
        chat = uuid.UUID(chat_id)
        try:
            async with scoped_session(self._maker, owner_pad_context(owner_ctx)) as db:
                own = None
                if allow.task_pad:
                    own = (await self._repo.ensure_task_pad(db, uuid.UUID(task.id), task.name)).id
                await self._repo.set_switch(db, chat, True)
                live = {p.id for p in await self._repo.list(db)}
                for pad_id, mode in allow.shared_pads:
                    key = uuid.UUID(pad_id)
                    # A pad deleted since the owner set the task is skipped, not an error.
                    if key in live:
                        await self._repo.set_grant(db, chat, key, mode, seconds=WINDOW_S)  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001 — the run goes on without pads
            log.warning("task.shared_pads_failed", task_id=task.id, exc_info=True)
            return None

        async def persist() -> None:
            async with scoped_session(self._maker, owner_ctx) as db:
                await record_outside(db, chat)

        granted = SharedPadPass(chat, persist=persist, task_pad=own, task_run=True)
        try:
            brief = await pads_block(self._maker, owner_ctx, granted, task.timezone)
        except Exception:  # noqa: BLE001 — the tools still list the pads
            log.warning("task.shared_pads_brief_failed", task_id=task.id, exc_info=True)
            brief = ""
        return granted, brief

    async def close(self, owner_ctx: SessionContext, chat_id: str) -> None:
        try:
            async with scoped_session(self._maker, owner_pad_context(owner_ctx)) as db:
                await self._repo.set_switch(db, uuid.UUID(chat_id), False)
                await self._repo.drop_lapsing(db, uuid.UUID(chat_id))
        except Exception:  # noqa: BLE001 — its grants lapse on their own
            log.warning("task.shared_pads_close_failed", chat=chat_id, exc_info=True)
