"""The Coder bookkeeping sweep (CODER_SESSIONS_PLAN §3 Bookkeeping), at api start and every
10 minutes, in the api process (the worker cannot reach the supervisor through an update).

**Ledger orphans (C1).** A `coder:<sid>` ledger row with no running labelled container is
released, so a smoke cut short by a restart or an update cannot leave 6.25 GB charged forever.

A SUCCESSFUL list is authoritative even when empty (exactly the state after a cut-short
smoke); a FAILED list touches nothing. Only RESIDENT rows, and PLANNED rows older than the
create timeout, are deleted; a sid with a live smoke counts as running; and each delete runs
under the sid's create lock, skipped (never waited on) while a create holds it.

**Sessions (C2).** Push the owner's limits (the supervisor keeps them in memory); then, from
one list: a running row whose sandbox exited or vanished is `lost`; a running row idle past
`coder_idle_stop_h` (owner activity only) or older than `coder_max_lifetime_h`, or whose
containers carry a build label the current images do not, is stopped; containers and networks
are removed only for stopped, lost or deleting rows; a disk only for a `deleting` row; a
session container whose sid has no row at all is stopped and removed, never its disk. At most
5 removals a sweep. A failed list, or an empty one while rows say running, touches nothing.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from jbrain.coder import sessions as coder_sessions
from jbrain.coder import supervisor as coder_sup
from jbrain.coder.registry import CoderRegistry
from jbrain.llm.admission import Phase
from jbrain.llm.ledger import ReservationLedger

log = logging.getLogger(__name__)

SWEEP_INTERVAL_S: Final = 600.0
# Longer than a create (a disk image, two containers) can take.
CREATE_TIMEOUT: Final = timedelta(minutes=15)
PREFIX: Final = "coder:"

MAX_REMOVALS: Final = 5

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


def _session_containers(listing: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        c
        for c in listing.get("containers", [])
        if isinstance(c, dict) and c.get("kind") == "session" and isinstance(c.get("sid"), str)
    ]


async def sweep_sessions(
    deps: coder_sessions.CoderDeps, *, now: datetime | None = None
) -> dict[str, list[str]]:
    """What it did, by kind of action (sids)."""
    done: dict[str, list[str]] = {
        "lost": [],
        "stopped": [],
        "removed": [],
        "deleted": [],
        "orphans": [],
    }
    try:
        await coder_sessions.push_limits(deps)
    except Exception:  # noqa: BLE001 — creates refuse until it lands; the sweep goes on
        log.warning("coder sweep: pushing limits failed", exc_info=True)
    try:
        listing = await coder_sup.list_coder(deps.supervisor, deps.token)
    except Exception:  # noqa: BLE001 — a failed list touches nothing
        log.warning("coder sweep: supervisor list failed; touching nothing", exc_info=True)
        return done
    rows = await deps.repo.sweep_rows()
    containers = _session_containers(listing)
    if not listing.get("containers") and any(r.state == "running" for r in rows):
        log.warning("coder sweep: empty list while rows say running; touching nothing")
        return done
    present = {c["sid"] for c in containers}
    running = {
        c["sid"] for c in containers if c.get("role") == "sandbox" and c.get("state") == "running"
    }
    limits = await deps.limits()
    now = now or datetime.now(UTC)
    budget = MAX_REMOVALS
    for row in rows:
        lock = deps.registry.sid_lock(row.sid)
        if lock.locked():
            continue
        ctx = coder_sessions.owner_ctx(row.owner_id)
        async with lock:
            if row.state == "running" and row.sid not in running:
                await deps.repo.revoke(ctx, row.sid, state="lost", reason="the sandbox exited")
                deps.registry.forget(row.sid)
                done["lost"].append(row.sid)
            elif row.state == "running" and budget > 0:
                reason = await _stop_reason(deps, row, limits, now)
                if reason is not None:
                    await coder_sessions.stop(deps, ctx, row.sid, reason=reason)
                    budget -= 1
                    done["stopped"].append(row.sid)
            elif row.state == "creating":
                if row.sid not in present and now - row.created_at > CREATE_TIMEOUT:
                    await deps.repo.revoke(ctx, row.sid, state="lost", reason="create timed out")
                    done["lost"].append(row.sid)
            elif row.state in ("stopped", "lost") and row.sid in present and budget > 0:
                budget -= 1
                try:
                    await coder_sup.stop_session(deps.supervisor, deps.token, row.sid)
                except coder_sup.CoderSupervisorError:
                    log.warning("coder sweep: removing %s failed", row.sid, exc_info=True)
                else:
                    done["removed"].append(row.sid)
            elif row.state == "deleting" and budget > 0:
                budget -= 1
                if await coder_sessions.finish_delete(deps, ctx, row.sid):
                    done["deleted"].append(row.sid)
        deps.registry.drop_sid_lock(row.sid)
    known = {row.sid for row in rows}
    for sid in sorted(present - known):
        if budget <= 0:
            break
        budget -= 1
        log.warning("coder sweep: stopping %s, which has no session row (its disk stays)", sid)
        try:
            await coder_sup.stop_session(deps.supervisor, deps.token, sid)
        except coder_sup.CoderSupervisorError:
            log.warning("coder sweep: stopping orphan %s failed", sid, exc_info=True)
        else:
            done["orphans"].append(sid)
    return done


async def _stop_reason(
    deps: coder_sessions.CoderDeps,
    row: coder_sessions.SweepRow,
    limits: Any,
    now: datetime,
) -> str | None:
    if now - row.last_owner_activity_at > timedelta(hours=limits.idle_stop_h):
        return "idle"
    if row.started_at is not None and now - row.started_at > timedelta(hours=limits.max_lifetime_h):
        return "lifetime"
    try:
        status = await coder_sup.session_status(deps.supervisor, deps.token, row.sid)
    except coder_sup.CoderSupervisorError:
        return None
    # An update rebuilt the images: a gateway security fix must reach live sessions.
    return "update" if status.get("build_label_current") is False else None


async def run_sweeps(
    ledger: ReservationLedger,
    list_coder: ListCoder,
    registry: CoderRegistry,
    *,
    sessions: Callable[[], Awaitable[Any]] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    while True:
        try:
            if sessions is not None:
                await sessions()
        except Exception:  # noqa: BLE001 — the next sweep retries
            log.warning("coder session sweep failed", exc_info=True)
        try:
            await sweep_orphans(ledger, list_coder, registry)
        except Exception:  # noqa: BLE001 — the next sweep retries
            log.warning("coder sweep failed", exc_info=True)
        await sleep(SWEEP_INTERVAL_S)
