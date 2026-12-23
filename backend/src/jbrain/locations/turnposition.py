"""The owner's position for an agent turn nobody typed: a reminder, a future or scheduled task,
a plan step. Such a turn has no position sent with it, so it answers from the newest fix the box
holds, from either source (the PWA's cached last fix or the phone tracker's), labelled with its
age by `current_location`. The owner's switch and the location scope hold as for a typed turn:
no scope, no position; a switch that is off or paused, its note instead.

The owner, 2026-12-23: "Set a timer for 1 minute, when it goes off tell me my position", and the
reminder's turn said no fix was known while the phone tracker had one from an hour before."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

import structlog

from jbrain.db.session import SessionContext
from jbrain.locations import NearestFix, OwnerFix
from jbrain.locations.appsource import ReadsSharing, switch_note

log = structlog.get_logger(__name__)

# Past this a fix isn't worth resurfacing as where the owner is; the same bound a typed turn's
# cached PWA fix has (`api/agent.py`).
MAX_AGE_SECONDS = 6 * 60 * 60.0
_CLOCK_SKEW = timedelta(minutes=5)


class _Fixes(Protocol):
    async def owner_fix(
        self, ctx: SessionContext, *, max_age_seconds: float
    ) -> OwnerFix | None: ...

    async def nearest_fix(
        self, ctx: SessionContext, *, subject_id: str, at: datetime, max_gap_seconds: float
    ) -> NearestFix | None: ...


class _Devices(Protocol):
    async def owner_device_subjects(self, ctx: SessionContext) -> list[str]: ...


@dataclass(frozen=True)
class TurnPosition:
    here: tuple[float, float] | None = None
    # When `here` was captured; None never happens for a self-started turn, which has no live fix.
    as_of: datetime | None = None
    # What to say instead while the switch is off or paused.
    note: str | None = None


async def newest_owner_fix(
    locations: _Fixes,
    devices: _Devices | None,
    ctx: SessionContext,
    *,
    now: datetime,
    max_age_seconds: float = MAX_AGE_SECONDS,
) -> OwnerFix | None:
    """The newest of the PWA's cached fix and each owner phone's latest tracked fix, within
    `max_age_seconds`. Full-owner reads (RLS gives a narrowed ctx nothing); best-effort, so a
    failed read of one source still leaves the other."""
    found: list[OwnerFix] = []
    try:
        cached = await locations.owner_fix(ctx, max_age_seconds=max_age_seconds)
        if cached is not None:
            found.append(cached)
    except Exception as exc:  # noqa: BLE001 - one source failing mustn't hide the other
        log.warning("location.turn_cached_fix_failed", error=repr(exc))
    try:
        subjects = await devices.owner_device_subjects(ctx) if devices is not None else []
        for sid in subjects:
            near = await locations.nearest_fix(
                ctx, subject_id=sid, at=now, max_gap_seconds=max_age_seconds
            )
            # The nearest fix may sit just after `now` when the phone's clock runs fast; that
            # is the newest one, not a reason to drop the tracker. Further ahead is no position.
            if near is not None and near.fix.captured_at <= now + _CLOCK_SKEW:
                at = min(near.fix.captured_at, now)
                found.append(OwnerFix(at, near.fix.latitude, near.fix.longitude))
    except Exception as exc:  # noqa: BLE001 - as above
        log.warning("location.turn_tracked_fix_failed", error=repr(exc))
    return max(found, key=lambda f: f.captured_at, default=None)


@dataclass
class OwnerTurnPosition:
    """Bound once at startup and handed to the background turn executors."""

    locations: _Fixes
    devices: _Devices
    sharing: ReadsSharing

    async def __call__(
        self, read_ctx: SessionContext, scopes: Sequence[str], *, now: datetime | None = None
    ) -> TurnPosition:
        # The owner's own turns only, and only those allowed to know where they are.
        if read_ctx.principal_kind != "owner" or read_ctx.principal_id is None:
            return TurnPosition()
        if "location" not in scopes:
            return TurnPosition()
        now = now or datetime.now(UTC)
        owner = SessionContext(principal_id=read_ctx.principal_id, principal_kind="owner")
        note = await switch_note(self.sharing, owner, now)
        if note is not None:
            return TurnPosition(note=note)
        fix = await newest_owner_fix(self.locations, self.devices, owner, now=now)
        if fix is None:
            return TurnPosition()
        return TurnPosition(here=(fix.latitude, fix.longitude), as_of=fix.captured_at)
