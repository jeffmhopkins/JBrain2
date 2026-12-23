"""The motion rules engine, pure: zones at an object's feet, ignore before watch, the per-zone
rules (classes, dwell, hours, action), quiet hours, the repeat limit, the daily cap, and a
camera that is off, moving or aimed away from its watch view."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from jbrain.cameras.motion_rules import (
    REASONS,
    Box,
    Detection,
    DetectionSettings,
    Hours,
    IgnoreRule,
    Sighting,
    Situation,
    WatchRule,
    Zone,
    check_polygon,
    describe_hit,
    evaluate,
    gate,
    motion_in_view,
    point_in_polygon,
    read_rule,
    read_settings,
    track,
)

NY = ZoneInfo("America/New_York")
# 14:41 in New York.
NOW = datetime(2026, 12, 22, 19, 41, tzinfo=UTC)
ON = DetectionSettings(enabled=True)

# The bottom half is the path; the top-right corner is the street.
PATH = Zone("z-path", "Path & gate", "watch", ((0, 50), (100, 50), (100, 100), (0, 100)),
            WatchRule(classes=["person", "package"]))  # fmt: skip
LAWN = Zone("z-lawn", "Front lawn", "watch", ((0, 0), (50, 0), (50, 50), (0, 50)),
            WatchRule(classes=["animal", "person"], action="log"))  # fmt: skip
STREET = Zone("z-street", "Street", "ignore", ((60, 0), (100, 0), (100, 45), (60, 45)),
              IgnoreRule())  # fmt: skip
ZONES = (PATH, LAWN, STREET)


def _at(**kw: object) -> Situation:
    base: dict[str, object] = {
        "now": NOW,
        "tz": NY,
        "has_watch_view": True,
        "at_watch_view": True,
    }
    return Situation(**{**base, **kw})  # type: ignore[arg-type]


def _person(x: float = 40, y: float = 60, conf: float = 0.9, cls: str = "person") -> Detection:
    # A 10x20 box whose feet are at (x + 5, y + 20).
    return Detection(cls, conf, Box(x, y, 10, 20))  # type: ignore[arg-type]


def test_point_in_polygon_counts_edges_and_concave_shapes() -> None:
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert point_in_polygon(5, 5, square)
    assert point_in_polygon(10, 5, square) and point_in_polygon(0, 10, square)
    assert not point_in_polygon(11, 5, square) and not point_in_polygon(5, -1, square)
    # An L: the notch is outside.
    ell = [(0.0, 0.0), (10.0, 0.0), (10.0, 4.0), (4.0, 4.0), (4.0, 10.0), (0.0, 10.0)]
    assert point_in_polygon(2, 8, ell) and point_in_polygon(8, 2, ell)
    assert not point_in_polygon(8, 8, ell)


def test_a_box_counts_where_it_stands() -> None:
    box = Box(40, 20, 10, 20)
    assert box.foot == (45, 40) and box.center == (45, 30) and box.area_pct == 2
    # Head on the lawn, feet still on the lawn: the lawn's rule, not the path's.
    tall = Detection("person", 0.9, Box(10, 10, 10, 35))
    assert LAWN.holds(tall) and not PATH.holds(tall)
    # A box-less motion is in every watch zone and no ignore zone.
    bare = Detection("motion", 1.0)
    assert PATH.holds(bare) and not STREET.holds(bare)


def test_polygons_are_checked() -> None:
    assert check_polygon([[0, 0], [10, 0], [10, 10]]) == [(0, 0), (10, 0), (10, 10)]
    for bad, why in [
        ([[0, 0], [1, 1]], "3 to"),
        ([[0, 0], [1, 1], [2]], "is \\[x, y\\]"),
        ([[0, 0], [101, 0], [5, 5]], "0 to 100"),
        ([[0, 0], [5, 5], [10, 10]], "some area"),
    ]:
        with pytest.raises(ValueError, match=why):
            check_polygon(bad)


def test_hours_wrap_midnight_and_equal_ends_are_all_day() -> None:
    night = Hours(start="23:00", end="06:30")
    assert night.contains(datetime(2026, 1, 1, 23, 30).time())
    assert night.contains(datetime(2026, 1, 1, 6, 0).time())
    assert not night.contains(datetime(2026, 1, 1, 6, 30).time())
    assert not night.contains(datetime(2026, 1, 1, 12, 0).time())
    day = Hours(start="09:00", end="17:00")
    assert day.contains(datetime(2026, 1, 1, 9, 0).time())
    assert not day.contains(datetime(2026, 1, 1, 17, 0).time())
    assert Hours(start="08:00", end="08:00").contains(datetime(2026, 1, 1, 3, 0).time())
    with pytest.raises(ValidationError):
        Hours(start="24:00", end="01:00")
    with pytest.raises(ValidationError):
        Hours(start="7:00", end="08:00")


def test_settings_and_rules_read_defaults_for_junk() -> None:
    assert read_settings({"enabled": True, "sensitivity": 900}) == DetectionSettings()
    assert read_settings("nope") == DetectionSettings()
    assert read_settings({"enabled": True}).enabled
    assert read_rule("watch", {"classes": ["dragon"]}) == WatchRule()
    assert read_rule("ignore", None) == IgnoreRule()
    assert read_rule("ignore", {"classes": ["vehicle"]}) == IgnoreRule(classes=["vehicle"])
    with pytest.raises(ValidationError):
        DetectionSettings(unknown=1)  # type: ignore[call-arg]
    low, high = DetectionSettings(sensitivity=0), DetectionSettings(sensitivity=100)
    assert low.min_confidence > high.min_confidence
    assert low.min_area_pct > high.min_area_pct == 0


def test_the_gate_runs_before_any_picture() -> None:
    assert gate(DetectionSettings(), _at()) == "disabled"
    assert gate(ON, _at(has_watch_view=False)) == "no_watch_view"
    assert gate(ON, _at(moving=True)) == "camera_moving"
    assert gate(ON, _at(at_watch_view=False)) == "off_watch_view"
    assert gate(ON, _at()) is None
    out = evaluate([_person()], ZONES, ON, _at(at_watch_view=False))
    assert (out.outcome, out.reason) == ("dropped", "off_watch_view")


def test_no_zones_and_nothing_found_are_drops() -> None:
    assert evaluate([_person()], [STREET], ON, _at()).reason == "no_zones"
    assert evaluate([], ZONES, ON, _at()).reason == "nothing_found"


def test_a_person_on_the_path_wakes_jerv() -> None:
    out = evaluate([_person()], ZONES, ON, _at())
    assert (out.outcome, out.reason, out.zone, out.quiet) == ("wake", None, PATH, False)
    assert out.classes == ("person",) and out.detection is not None
    assert describe_hit(out.detection, out.zone) == "Person at Path & gate"
    assert describe_hit(None, None) == "Motion"


def test_ignore_is_checked_before_watch() -> None:
    # A watch zone under the street's ignore box: the ignore wins.
    under = Zone("z-under", "Under", "watch", ((50, 0), (100, 0), (100, 50), (50, 50)),
                 WatchRule(classes=["vehicle"]))  # fmt: skip
    car = _person(x=70, y=10, cls="vehicle")
    out = evaluate([car], (*ZONES, under), ON, _at())
    assert (out.outcome, out.reason, out.zone) == ("dropped", "ignore_zone", STREET)


def test_an_ignore_zone_can_drop_only_some_classes() -> None:
    cars_only = Zone("z-s", "Street", "ignore", PATH.points, IgnoreRule(classes=["vehicle"]))
    assert evaluate([_person(cls="vehicle")], (PATH, cars_only), ON, _at()).reason == (
        "ignore_zone"
    )
    assert evaluate([_person()], (PATH, cars_only), ON, _at()).outcome == "wake"


def test_the_drop_keeps_the_reason_of_what_came_closest() -> None:
    unsure = _person(conf=0.1)
    tiny = Detection("person", 0.9, Box(40, 60, 1, 1))
    off = _person(x=50, y=25)  # feet at (55, 45): no zone, not the street
    cat_on_path = _person(cls="animal")
    out = evaluate([unsure], ZONES, ON, _at())
    assert out.reason == "low_confidence"
    assert evaluate([tiny], ZONES, ON, _at()).reason == "too_small"
    assert evaluate([off], ZONES, ON, _at()).reason == "outside_zones"
    out = evaluate([unsure, off, cat_on_path], ZONES, ON, _at())
    assert (out.reason, out.zone) == ("class_not_watched", PATH)
    assert out.classes == ("animal", "person")
    assert REASONS.index("class_not_watched") > REASONS.index("outside_zones")


def test_a_zone_watches_only_in_its_hours() -> None:
    rule = WatchRule(classes=["person"], hours=Hours(start="06:00", end="09:00"))
    mornings = Zone("z-p", "Path", "watch", PATH.points, rule)
    assert evaluate([_person()], [mornings], ON, _at()).reason == "outside_hours"
    # 07:00 in New York.
    early = NOW.replace(hour=12)
    assert evaluate([_person()], [mornings], ON, _at(now=early)).outcome == "wake"


def test_dwell_counts_from_the_first_sighting() -> None:
    lingers = Zone("z-p", "Path", "watch", PATH.points,
                   WatchRule(classes=["person"], min_dwell_s=5))  # fmt: skip
    first = evaluate([_person()], [lingers], ON, _at())
    assert first.reason == "too_short"
    assert first.presence[("z-p", "person")] == Sighting(NOW, NOW)
    later = NOW + timedelta(seconds=6)
    again = evaluate([_person()], [lingers], ON, _at(now=later, presence=first.presence))
    assert again.outcome == "wake"
    assert again.presence[("z-p", "person")] == Sighting(NOW, later)
    # Gone for longer than the gap: the clock starts over.
    much_later = later + timedelta(seconds=60)
    reset = evaluate([_person()], [lingers], ON, _at(now=much_later, presence=again.presence))
    assert reset.reason == "too_short"


def test_track_forgets_what_left() -> None:
    seen = track({}, [("z", "person")], NOW)
    kept = track(seen, [], NOW + timedelta(seconds=10))
    assert kept == seen
    assert track(seen, [], NOW + timedelta(seconds=16)) == {}


def test_the_zone_action_decides_the_outcome() -> None:
    cat = _person(x=10, y=20, cls="animal")  # feet on the lawn
    assert evaluate([cat], ZONES, ON, _at()).outcome == "logged"
    tell = Zone("z-p", "Path", "watch", PATH.points, WatchRule(action="notify"))
    assert evaluate([_person()], [tell], ON, _at()).outcome == "notify"
    # Two hits at once: the strongest action wins.
    out = evaluate([cat, _person()], ZONES, ON, _at())
    assert (out.outcome, out.zone) == ("wake", PATH)


def test_overlapping_watch_zones_take_the_strongest_rule() -> None:
    log_all = Zone("z-a", "All", "watch", PATH.points, WatchRule(action="log"))
    assert evaluate([_person()], [log_all, PATH], ON, _at()).zone == PATH


def test_quiet_hours() -> None:
    quiet = Hours(start="14:00", end="15:00")
    tell = Zone("z-p", "Path", "watch", PATH.points, WatchRule(action="notify"))
    decides = ON.model_copy(update={"quiet_hours": quiet})
    out = evaluate([_person()], [tell], decides, _at())
    assert (out.outcome, out.quiet) == ("wake", True)
    log_only = decides.model_copy(update={"quiet_mode": "log_only"})
    out = evaluate([_person()], [PATH], log_only, _at())
    assert (out.outcome, out.reason, out.quiet) == ("logged", "quiet_hours", True)
    usual = decides.model_copy(update={"quiet_mode": "as_usual"})
    out = evaluate([_person()], [tell], usual, _at())
    assert (out.outcome, out.quiet) == ("notify", False)
    # A log-only zone is a log line in quiet hours too.
    assert evaluate([_person(x=10, y=20, cls="animal")], ZONES, log_only, _at()).reason is None


def test_the_same_zone_does_not_alert_again_too_soon() -> None:
    recent = {"z-path": NOW - timedelta(seconds=60)}
    out = evaluate([_person()], ZONES, ON, _at(last_alert=recent))
    assert (out.outcome, out.reason) == ("logged", "repeat")
    old = {"z-path": NOW - timedelta(seconds=301)}
    assert evaluate([_person()], ZONES, ON, _at(last_alert=old)).outcome == "wake"
    no_limit = ON.model_copy(update={"repeat_s": 0})
    assert evaluate([_person()], ZONES, no_limit, _at(last_alert=recent)).outcome == "wake"


def test_the_daily_cap_turns_wakes_into_log_lines_but_not_direct_alerts() -> None:
    capped = ON.model_copy(update={"daily_wake_cap": 3})
    out = evaluate([_person()], ZONES, capped, _at(woken_today=3))
    assert (out.outcome, out.reason) == ("logged", "daily_cap")
    assert evaluate([_person()], ZONES, capped, _at(woken_today=2)).outcome == "wake"
    tell = Zone("z-p", "Path", "watch", PATH.points, WatchRule(action="notify"))
    assert evaluate([_person()], [tell], capped, _at(woken_today=3)).outcome == "notify"


def test_a_box_less_motion_needs_a_zone_that_takes_motion() -> None:
    bare = Detection("motion", 1.0)
    assert evaluate([bare], ZONES, ON, _at()).reason == "class_not_watched"
    anything = Zone("z-m", "Yard", "watch", PATH.points, WatchRule(classes=["motion"]))
    assert evaluate([bare], [anything, STREET], ON, _at()).outcome == "wake"


def test_motion_masks_drop_regions_before_the_detector() -> None:
    in_street = Box(70, 10, 10, 10)
    on_path = Box(40, 60, 10, 10)
    assert not motion_in_view([in_street], ZONES)
    assert motion_in_view([in_street, on_path], ZONES)
    # An ignore zone for some classes only can't mask raw motion.
    cars_only = Zone("z-s", "Street", "ignore", STREET.points, IgnoreRule(classes=["vehicle"]))
    assert motion_in_view([in_street], [PATH, cars_only])


def test_the_mask_places_a_region_where_it_stands() -> None:
    # Its middle is on the street, its feet on the path below it: the ignore check after the
    # detector would keep it, so the mask before it must too.
    straddles = Box(70, 30, 10, 20)
    assert motion_in_view([straddles], ZONES)
    assert evaluate([Detection("person", 0.9, straddles)], ZONES, ON, _at()).outcome == "wake"


def test_a_zone_held_back_does_not_swallow_another_zones_alert() -> None:
    tell = Zone("z-door", "Door", "watch", PATH.points, WatchRule(action="notify"))
    recent = {"z-path": NOW - timedelta(seconds=60)}
    out = evaluate([_person()], [PATH, tell], ON, _at(last_alert=recent))
    assert (out.outcome, out.zone) == ("notify", tell)
    # Across detections too: the person's zone is capped, the package's is not.
    capped = ON.model_copy(update={"daily_wake_cap": 0})
    parcels = Zone("z-step", "Step", "watch", LAWN.points,
                   WatchRule(classes=["package"], action="notify"))  # fmt: skip
    box = _person(x=10, y=20, cls="package")
    out = evaluate([_person(), box], [PATH, parcels], capped, _at())
    assert (out.outcome, out.zone, out.classes[0]) == ("notify", parcels, "package")
    # Nothing survives: the strongest of the held-back hits says why.
    both = {"z-path": NOW - timedelta(seconds=60), "z-door": NOW - timedelta(seconds=60)}
    out = evaluate([_person()], [PATH, tell], ON, _at(last_alert=both))
    assert (out.outcome, out.reason, out.zone) == ("logged", "repeat", PATH)


def test_the_verdict_names_its_own_hits_class_first() -> None:
    cat = _person(x=10, y=20, cls="animal")
    out = evaluate([cat, _person()], ZONES, ON, _at())
    assert out.outcome == "wake" and out.classes == ("person", "animal")
    assert out.detection is not None and out.detection.cls == "person"


# --- what the microphone hears (DOOR_TALK_PLAN.md A2) ----------------------------------

DOOR = Zone("z-door", "Front door", "watch", ((0, 50), (50, 50), (50, 100), (0, 100)),
            WatchRule(classes=["person", "knock", "doorbell"], min_dwell_s=5))  # fmt: skip
EVERYWHERE = Zone("z-all", "All", "ignore", ((0, 0), (100, 0), (100, 100), (0, 100)),
                  IgnoreRule())  # fmt: skip


def test_a_sound_matches_only_a_zone_that_names_it() -> None:
    knock = Detection("knock", 0.25)
    out = evaluate([knock], (PATH, DOOR), ON, _at())
    assert (out.outcome, out.zone, out.classes) == ("wake", DOOR, ("knock",))
    assert describe_hit(out.detection, out.zone) == "Knock at Front door"
    # Speech, which no zone names: nothing to alert on, even with a box-less match open.
    out = evaluate([Detection("speech", 0.9)], (PATH, DOOR), ON, _at())
    assert (out.outcome, out.reason) == ("dropped", "class_not_watched")


def test_no_ignore_zone_masks_a_sound() -> None:
    out = evaluate([Detection("doorbell", 0.3)], (DOOR, EVERYWHERE), ON, _at())
    assert (out.outcome, out.zone) == ("wake", DOOR)


def test_a_sound_needs_no_dwell_and_no_picture_confidence() -> None:
    # The door wants a person to stay 5 s; a knock is heard once. Its score (0.2) is far
    # under the picture's floor (0.55 at the default sensitivity), and still counts.
    assert ON.min_confidence > 0.2
    out = evaluate([Detection("knock", 0.2)], (DOOR,), ON, _at())
    assert out.outcome == "wake"
    person = evaluate([_person(x=10, y=60)], (DOOR,), ON, _at())
    assert (person.outcome, person.reason) == ("dropped", "too_short")


def test_a_sound_is_dropped_when_the_camera_looks_elsewhere() -> None:
    out = evaluate([Detection("knock", 0.9)], (DOOR,), ON, _at(at_watch_view=False))
    assert (out.outcome, out.reason) == ("dropped", "off_watch_view")


def test_a_zone_can_name_every_class() -> None:
    every = ["person", "vehicle", "animal", "package", "motion", "knock", "doorbell", "speech"]
    assert WatchRule(classes=every).classes == every  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        WatchRule(classes=["clap"])  # type: ignore[list-item]
    assert DetectionSettings().listen is False
