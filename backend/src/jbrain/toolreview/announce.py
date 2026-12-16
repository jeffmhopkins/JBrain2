"""Announcing a delivered weekly report on the owner's devices.

The report is written by the worker, but the owner's notification feed is an in-process bus in
the web process, so this small loop there notices a delivered report nobody has announced and
raises the notification, once per delivery.
"""

from __future__ import annotations

import asyncio
from typing import Final

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext
from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.toolreview.repo import Report, ToolReviewRepo

log = structlog.get_logger()

INTERVAL_SECONDS: Final = 120.0


def notification(report: Report) -> Notification:
    stats = report.stats
    return Notification(
        kind="task_run",
        title="Tool-use review ready",
        body=f"{stats.get('findings', 0)} mistakes in {stats.get('calls', 0)} tool calls across "
        f"{stats.get('conversations', 0)} conversations.",
        ref=report.session_id or "",
    )


async def announce_once(
    maker: async_sessionmaker[AsyncSession], repo: ToolReviewRepo, bus: NotifyBus | None
) -> int:
    """Announce every delivered, unannounced report; how many were announced."""
    pid = await owner_principal_id(maker)
    if pid is None:
        return 0
    ctx = SessionContext(principal_id=str(pid), principal_kind="owner")
    reports = await repo.unannounced(ctx)
    for report in reports:
        notify_owner(bus, notification(report))
        await repo.mark_announced(ctx, report)
    return len(reports)


async def run_announce_loop(
    maker: async_sessionmaker[AsyncSession],
    repo: ToolReviewRepo,
    bus: NotifyBus | None,
    interval: float = INTERVAL_SECONDS,
) -> None:
    while True:
        try:
            await announce_once(maker, repo, bus)
        except Exception as exc:  # noqa: BLE001 — a blip waits for the next pass
            log.warning("tool_review.announce_error", error=repr(exc))
        await asyncio.sleep(interval)
