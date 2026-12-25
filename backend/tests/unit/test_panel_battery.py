"""The battery's pure halves: what counts as a reading, and the plot's grid."""

from jbrain.api.endpoint import TelemetryIn, _battery_of
from jbrain.jpanel.battery import MAX_BUCKETS, MAX_SECONDS, MIN_STEP_SECONDS, plan_grid


def _t(**kw: object) -> TelemetryIn:
    return TelemetryIn.model_validate({"version": "0.4.28", "uptime_ms": 1, **kw})


def test_only_a_level_in_range_is_a_reading() -> None:
    assert _t(batt_pct=55, batt_chg=True).battery() == (55, True)
    assert _t(batt_pct=0).battery() == (0, False)
    # -1 is "cannot measure", None is old firmware; neither is an empty battery.
    assert _t(batt_pct=-1).battery() is None
    assert _t().battery() is None
    # Out of range is dropped, not refused: a 422 would be a failed report.
    assert _t(batt_pct=140).battery() is None


def test_the_fleet_view_lifts_only_a_real_level() -> None:
    assert _battery_of({"batt_pct": 40, "batt_chg": False}) == {
        "battery_pct": 40,
        "battery_charging": False,
    }
    assert _battery_of({"batt_pct": -1}) == {}
    assert _battery_of({"batt_pct": True}) == {}
    assert _battery_of({}) == {}


def test_the_grid_ends_on_the_bucket_holding_now() -> None:
    start, step, n = plan_grid(1_000_000.0, 86_400, 48)
    assert (step, n) == (1800, 48)
    assert start % step == 0
    assert start + (n - 1) * step <= 1_000_000 < start + n * step


def test_the_grid_is_clamped() -> None:
    _, step, n = plan_grid(5e9, 10**9, 10**6)
    assert n <= MAX_BUCKETS and step * n >= MAX_SECONDS
    _, step, _ = plan_grid(5e9, 1, 1)
    assert step == MIN_STEP_SECONDS
