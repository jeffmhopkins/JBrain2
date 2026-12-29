"""The tasks scheduler tick + its background driver.

Tasks run in the web process (that's where the agent stack lives and where a
manual "Run now" already executes), so the tick is a lightweight asyncio loop
gated like the live-feed task — not the workflow worker. Each tick claims due
tasks (advancing their `next_run_at` under the lock so a re-entrant tick can't
double-fire), then runs each one via the `TaskRunner` outside the lock.

The tick resolves the owner principal (`auth.owner`) once to build the owner context the
runner needs (sessions/runs are owner-only). A fresh box with no owner is a no-op.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext
from jbrain.settings_store import SqlSettingsStore
from jbrain.tasks import device_trigger
from jbrain.tasks.place_trigger import TRIGGER as PLACE_TRIGGER
from jbrain.tasks.place_trigger import OwnerSubjects, due_crossings, why
from jbrain.tasks.repo import TaskRepo
from jbrain.tasks.runner import TaskRunner

log = structlog.get_logger()

# A minute cadence: task schedules are human-scale (a morning brief, a weekly
# review), so the tick need not be tighter than the smallest meaningful slot.
TICK_INTERVAL_SECONDS = 60.0


async def _owner_principal_id(maker: async_sessionmaker[AsyncSession]) -> str | None:
    """The owner principal the PWA's logins use, as a string (`auth.owner`). It was
    `WHERE kind='owner' LIMIT 1` — unordered, so on a box whose owner key had been rotated it
    usually returned the oldest, REVOKED row, and every headless "act as the owner" caller
    (the plan continuations, the note conversation, Minecraft_Dave's door, the desk panel)
    filed its work under a principal the PWA no longer logs in as."""
    return await owner_principal_id(maker)


async def tasks_tick(
    maker: async_sessionmaker[AsyncSession],
    repo: TaskRepo,
    runner: TaskRunner,
    *,
    settings_store: SqlSettingsStore | None = None,
    subjects: OwnerSubjects | None = None,
    now: datetime | None = None,
) -> list[str]:
    """Claim and run every task due at `now`. Returns the ids of the runs started —
    used by tests; the loop ignores it. Never raises for a single task's failure (the
    runner records it as an error run).

    Yields the box to jmolt's night: while the night hold is set, no owner task is claimed
    (a task claim advances `next_run_at`, so an un-run tick simply defers due tasks a minute
    — they fire once the hour is over). This keeps competing model loads off the box so
    jmolt has the full hour (docs/plans/JMOLT_SITTINGS_PLAN.md, night hold)."""
    now = now or datetime.now(UTC)
    owner_pid = await _owner_principal_id(maker)
    if owner_pid is None:
        return []
    owner_ctx = SessionContext(principal_id=str(owner_pid), principal_kind="owner")
    if settings_store is not None and await settings_store.night_hold_names(owner_ctx):
        return []  # jmolt's night owns the box — defer owner tasks until the hour is over.
    due = await repo.claim_due(owner_ctx, now=now)
    started: list[str] = []
    for task in due:
        task_owner = SessionContext(principal_id=task.principal_id, principal_kind="owner")
        info = await runner.run(task_owner, task, trigger="schedule")
        await repo.mark_ran(task_owner, task.id, at=now)
        started.append(info.id)
    # Arriving at or leaving a saved place (tasks/place_trigger.py): `subjects` reads the
    # owner's own devices, and without it no place task fires.
    if subjects is not None:
        for crossing in await due_crossings(repo, owner_ctx, subjects, now=now):
            task_owner = SessionContext(
                principal_id=crossing.task.principal_id, principal_kind="owner"
            )
            info = await runner.run(
                task_owner, crossing.task, trigger=PLACE_TRIGGER, why=why(crossing)
            )
            await repo.mark_ran(task_owner, crossing.task.id, at=now)
            started.append(info.id)
    # A watched home-network device going offline or coming back (tasks/device_trigger.py).
    for change in await device_trigger.due_changes(repo, owner_ctx, now=now):
        task_owner = SessionContext(principal_id=change.task.principal_id, principal_kind="owner")
        info = await runner.run(
            task_owner, change.task, trigger=device_trigger.TRIGGER, why=device_trigger.why(change)
        )
        await repo.mark_ran(task_owner, change.task.id, at=now)
        started.append(info.id)
    return started


def waker(
    wake: asyncio.Event,
) -> Callable[[SessionContext, Sequence[object]], Awaitable[None]]:
    """The LAN watch's `on_changes`: start the next tick now. Only a nudge, since the tick
    reads each change from the stored history itself."""

    async def poke(_ctx: SessionContext, _changes: Sequence[object]) -> None:
        wake.set()

    return poke


async def run_tasks_loop(
    maker: async_sessionmaker[AsyncSession],
    repo: TaskRepo,
    runner: TaskRunner,
    *,
    settings_store: SqlSettingsStore | None = None,
    subjects: OwnerSubjects | None = None,
    interval: float = TICK_INTERVAL_SECONDS,
    wake: asyncio.Event | None = None,
) -> None:
    """Drive `tasks_tick` forever on `interval`. A tick blip is logged and swallowed
    so a transient DB/LLM hiccup never kills the loop (mirrors the worker's tolerance).

    Setting `wake` starts the next tick now instead of at the end of the wait: the LAN watch
    sets it when a device changes, so its task runs within seconds. Ticks stay one at a
    time, and one set while a tick runs starts another right after."""
    while True:
        try:
            await tasks_tick(maker, repo, runner, settings_store=settings_store, subjects=subjects)
        except Exception as exc:  # noqa: BLE001 — the tick must not kill the loop
            log.warning("tasks.tick_error", error=repr(exc))
        if wake is None:
            await asyncio.sleep(interval)
            continue
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wake.wait(), timeout=interval)
        wake.clear()
