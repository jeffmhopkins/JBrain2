"""The owner's position for a turn nobody typed (locations/turnposition.py): the newest fix of
either source, with its age, and nothing past the switch, the scope or the owner gate."""

from datetime import UTC, datetime, timedelta

import pytest

from jbrain.db.session import SessionContext
from jbrain.locations import FixPoint, NearestFix, OwnerFix
from jbrain.locations.appsource import Sharing
from jbrain.locations.turnposition import OwnerTurnPosition, newest_owner_fix
from tests.unit.fakes import FakeAppSource

NOW = datetime(2026, 12, 23, 17, 0, tzinfo=UTC)
OWNER = SessionContext(principal_id="o", principal_kind="owner")
NARROW = SessionContext(
    principal_id="o", principal_kind="owner", domain_scopes=("location",), owner_scoped=True
)


def _point(at: datetime, lat: float = 35.2271, lon: float = -80.8431) -> FixPoint:
    return FixPoint(captured_at=at, latitude=lat, longitude=lon, accuracy_m=10.0, battery_pct=None)


class _Fixes:
    def __init__(
        self,
        cached: OwnerFix | None = None,
        tracked: dict[str, NearestFix] | None = None,
        broken_cache: bool = False,
    ) -> None:
        self.cached, self.tracked, self.broken_cache = cached, tracked or {}, broken_cache
        self.ctxs: list[SessionContext] = []

    async def owner_fix(self, ctx: SessionContext, *, max_age_seconds: float) -> OwnerFix | None:
        self.ctxs.append(ctx)
        if self.broken_cache:
            raise RuntimeError("db down")
        return self.cached

    async def nearest_fix(
        self, ctx: SessionContext, *, subject_id: str, at: datetime, max_gap_seconds: float
    ) -> NearestFix | None:
        self.ctxs.append(ctx)
        return self.tracked.get(subject_id)


class _Devices:
    def __init__(self, subjects: list[str]) -> None:
        self.subjects = subjects

    async def owner_device_subjects(self, ctx: SessionContext) -> list[str]:
        return self.subjects


@pytest.mark.asyncio
async def test_the_trackers_newer_fix_beats_the_cached_one() -> None:
    old = OwnerFix(NOW - timedelta(hours=3), 1.0, 2.0)
    tracked = {"phone": NearestFix(_point(NOW - timedelta(minutes=71)), 71 * 60.0)}
    fix = await newest_owner_fix(_Fixes(old, tracked), _Devices(["phone"]), OWNER, now=NOW)
    assert fix == OwnerFix(NOW - timedelta(minutes=71), 35.2271, -80.8431)


@pytest.mark.asyncio
async def test_a_newer_cached_fix_beats_the_tracker() -> None:
    cached = OwnerFix(NOW - timedelta(minutes=2), 1.0, 2.0)
    tracked = {"phone": NearestFix(_point(NOW - timedelta(minutes=71)), 71 * 60.0)}
    assert (
        await newest_owner_fix(_Fixes(cached, tracked), _Devices(["phone"]), OWNER, now=NOW)
        == cached
    )


@pytest.mark.asyncio
async def test_a_fix_stamped_well_after_now_is_not_taken() -> None:
    # nearest_fix looks either side of `now`; far ahead is a broken clock, not a position.
    tracked = {"phone": NearestFix(_point(NOW + timedelta(minutes=20)), 1200.0)}
    assert (
        await newest_owner_fix(_Fixes(None, tracked), _Devices(["phone"]), OWNER, now=NOW) is None
    )


@pytest.mark.asyncio
async def test_a_phone_clock_a_little_fast_still_counts_as_now() -> None:
    tracked = {"phone": NearestFix(_point(NOW + timedelta(seconds=20)), 20.0)}
    fix = await newest_owner_fix(_Fixes(None, tracked), _Devices(["phone"]), OWNER, now=NOW)
    assert fix is not None and fix.captured_at == NOW


@pytest.mark.asyncio
async def test_a_broken_cache_still_leaves_the_tracker() -> None:
    tracked = {"phone": NearestFix(_point(NOW - timedelta(minutes=9)), 540.0)}
    fix = await newest_owner_fix(
        _Fixes(None, tracked, broken_cache=True), _Devices(["phone"]), OWNER, now=NOW
    )
    assert fix is not None and fix.captured_at == NOW - timedelta(minutes=9)
    assert await newest_owner_fix(_Fixes(None, tracked), None, OWNER, now=NOW) is None


@pytest.mark.asyncio
async def test_a_turn_with_location_reads_under_the_full_owner_and_labels_the_age() -> None:
    fixes = _Fixes(None, {"phone": NearestFix(_point(NOW - timedelta(minutes=71)), 4260.0)})
    pos = await OwnerTurnPosition(fixes, _Devices(["phone"]), FakeAppSource())(
        NARROW, ("location",), now=NOW
    )
    assert pos.here == (35.2271, -80.8431) and pos.as_of == NOW - timedelta(minutes=71)
    assert pos.note is None
    # The location rows sit behind the full-owner RLS policy, never the turn's narrowed ctx.
    assert fixes.ctxs and all(c.owner_scoped is False and c.principal_id == "o" for c in fixes.ctxs)


@pytest.mark.asyncio
async def test_no_location_scope_no_position() -> None:
    fixes = _Fixes(OwnerFix(NOW, 1.0, 2.0))
    pos = await OwnerTurnPosition(fixes, _Devices([]), FakeAppSource())(
        NARROW, ("health",), now=NOW
    )
    assert pos.here is None and pos.note is None and fixes.ctxs == []


@pytest.mark.asyncio
async def test_a_non_owner_turn_gets_nothing() -> None:
    fixes = _Fixes(OwnerFix(NOW, 1.0, 2.0))
    guest = SessionContext(principal_id="g", principal_kind="guest")
    pos = await OwnerTurnPosition(fixes, _Devices([]), FakeAppSource())(
        guest, ("location",), now=NOW
    )
    assert pos.here is None and fixes.ctxs == []


@pytest.mark.asyncio
async def test_the_switch_off_says_so_and_reads_no_fix() -> None:
    fixes = _Fixes(OwnerFix(NOW, 1.0, 2.0))
    off = FakeAppSource(state=Sharing("off", None, NOW))
    pos = await OwnerTurnPosition(fixes, _Devices([]), off)(NARROW, ("location",), now=NOW)
    assert pos.here is None and pos.note is not None and fixes.ctxs == []
