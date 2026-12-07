"""The orphan-delete half of the Coder bookkeeping sweep (CODER_SESSIONS_PLAN §3 Memory
budget, C1 slice): at api start and every 10 minutes, a `coder:<sid>` ledger row with no
running labelled container is released, so a smoke cut short by a restart or an update
cannot leave 6.25 GB charged forever.

A SUCCESSFUL list is authoritative even when empty (exactly the state after a cut-short
smoke); a FAILED list touches nothing. Only RESIDENT rows, and PLANNED rows older than the
create timeout, are deleted; a sid with a live smoke counts as running; and each delete runs
under the sid's create lock, skipped (never waited on) while a create holds it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from jbrain.coder.registry import CoderRegistry
from jbrain.llm.admission import Phase
from jbrain.llm.ledger import ReservationLedger

log = logging.getLogger(__name__)

SWEEP_INTERVAL_S: Final = 600.0
# Longer than a create (a disk image, two containers) can take.
CREATE_TIMEOUT: Final = timedelta(minutes=15)
PREFIX: Final = "coder:"

ListCoder = Callable[[], Awaitable[dict[str, Any]]]


def running_sids(listing: dict[str, Any]) -> set[str]:
    return {
        c["sid"]
        for c in listing.get("containers", [])
        if isinstance(c, dict) and c.get("state") == "running" and isinstance(c.get("sid"), str)
    }


async def sweep_orphans(
    ledger: ReservationLedger,
    list_coder: ListCoder,
    registry: CoderRegistry,
    *,
    now: datetime | None = None,
) -> list[str]:
    """The instance ids released."""
    try:
        listing = await list_coder()
    except Exception:  # noqa: BLE001 — a failed list touches nothing
        log.warning("coder sweep: supervisor list failed; leaving reservations", exc_info=True)
        return []
    running = running_sids(listing)
    now = now or datetime.now(UTC)
    released: list[str] = []
    for row in await ledger.coder_rows():
        sid = row.served_model.removeprefix(PREFIX)
        lock = registry.sid_lock(sid)
        if lock.locked():
            continue
        async with lock:
            if sid in running or sid in registry.live_smokes:
                continue
            stale_plan = row.phase is Phase.PLANNED and now - row.phase_at > CREATE_TIMEOUT
            if row.phase is not Phase.RESIDENT and not stale_plan:
                continue
            log.warning("coder sweep: releasing %s (%s) with no running sandbox", sid, row.phase)
            await ledger.discharge(row.instance_id)
            released.append(row.instance_id)
        registry.drop_sid_lock(sid)
    return released


async def run_sweeps(
    ledger: ReservationLedger,
    list_coder: ListCoder,
    registry: CoderRegistry,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    while True:
        try:
            await sweep_orphans(ledger, list_coder, registry)
        except Exception:  # noqa: BLE001 — the next sweep retries
            log.warning("coder sweep failed", exc_info=True)
        await sleep(SWEEP_INTERVAL_S)
