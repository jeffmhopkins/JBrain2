"""Space combat's rules (traveller/space.py): bands, Thrust, initiative, damage and criticals.
Every ship and weapon here is invented."""

from __future__ import annotations

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import space as sp
from jbrain.rpg.traveller.checks import check

# ---------- range ----------


@pytest.mark.parametrize(
    ("text", "want"),
    [("Short", sp.Band.SHORT), ("very_long", sp.Band.VERY_LONG), ("Very-Long", sp.Band.VERY_LONG)],
)
def test_a_band_is_read_in_any_spelling(text: str, want: sp.Band) -> None:
    assert sp.band(text) is want


def test_an_unknown_band_is_refused() -> None:
    with pytest.raises(RuleError, match="range band"):
        sp.band("knife fight")


def test_the_range_dms_follow_the_book() -> None:
    assert sp.range_dm(sp.Band.SHORT) == sp.DM("short range", 1)
    assert sp.range_dm(sp.Band.MEDIUM) is None
    assert sp.range_dm(sp.Band.DISTANT) == sp.DM("distant range", -6)


def test_a_weapon_reaches_its_own_band_and_nearer() -> None:
    assert sp.in_reach("short", sp.Band.ADJACENT)
    assert sp.in_reach("short", sp.Band.SHORT)
    assert not sp.in_reach("short", sp.Band.MEDIUM)
    assert sp.in_reach("any", sp.Band.DISTANT)
    assert sp.weapon_range("Special") == "any"


def test_thrust_short_of_a_band_is_kept_as_progress() -> None:
    got = sp.move(sp.Band.MEDIUM, 0, 3, closer=True)
    assert got == sp.Moved(sp.Band.MEDIUM, 3, 0)
    got = sp.move(sp.Band.MEDIUM, 3, 3, closer=True)
    assert got == sp.Moved(sp.Band.SHORT, 1, 1)


def test_cheap_bands_are_crossed_several_at_once() -> None:
    got = sp.move(sp.Band.SHORT, 0, 4, closer=True)
    # Short costs 2 to leave, Close 1, Adjacent is as near as it gets.
    assert got == sp.Moved(sp.Band.ADJACENT, 0, 2)


def test_opening_past_distant_escapes() -> None:
    got = sp.move(sp.Band.DISTANT, 45, 6, closer=False)
    assert got.escaped and got.crossed == 1


def test_negative_thrust_is_refused() -> None:
    with pytest.raises(RuleError):
        sp.move(sp.Band.SHORT, 0, -1, closer=True)
    with pytest.raises(RuleError):
        sp.move(sp.Band.SHORT, 1.5, 1, closer=True)  # type: ignore[arg-type]


# ---------- stations and initiative ----------


def test_stations_and_their_aliases() -> None:
    assert sp.station("Sensor Operator") is sp.Station.SENSORS
    with pytest.raises(RuleError):
        sp.station("cook")


@pytest.mark.parametrize(
    ("tons", "skill"),
    [(20, "pilot (small craft)"), (200, "pilot (spacecraft)"), (None, "pilot (spacecraft)"),
     (8000, "pilot (capital ships)")],
)  # fmt: skip
def test_the_pilot_speciality_follows_the_hull(tons: int | None, skill: str) -> None:
    assert sp.pilot_skill(tons) == skill


def test_sensor_grades() -> None:
    assert sp.sensors_dm(None) == -4
    assert sp.sensors_dm("Military Grade") == 0
    with pytest.raises(RuleError):
        sp.sensors_dm("psychic")


def test_initiative_is_2d_plus_pilot_thrust_and_tactics() -> None:
    got = sp.initiative([3, 4], 2, 1, tactics_effect=2)
    assert got.total == 12
    assert [x.source for x in got.dms] == ["Pilot", "Thrust", "Tactics (naval)"]


def test_evasion_is_the_pilot_s_skill_and_nothing_unskilled() -> None:
    assert sp.evade_dm(2) == sp.DM("target evading", -2)
    assert sp.evade_dm(-3) is None


# ---------- damage ----------


def test_a_hit_is_dice_plus_effect_less_armour() -> None:
    attack = check([5, 5], [], 8)  # Effect +2
    got = sp.hit("2D", [3, 4], attack, 4)
    assert got.points == 5 and got.raw == 9 and not got.critical


def test_effect_six_with_damage_is_critical() -> None:
    attack = check([6, 6], [sp.DM("x", 2)], 8)  # Effect +6
    assert sp.hit("1D", [1], attack, 0).critical
    assert not sp.hit("1D", [1], attack, 20).critical


def test_a_miss_deals_nothing() -> None:
    with pytest.raises(RuleError):
        sp.hit("2D", [3, 3], check([1, 1], [], 8), 0)


def test_negative_armour_is_refused() -> None:
    with pytest.raises(RuleError):
        sp.hit("2D", [3, 3], check([6, 6], [], 8), -1)


@pytest.mark.parametrize(("points", "sev"), [(1, 1), (10, 1), (11, 2), (35, 4), (200, 6)])
def test_severity_is_damage_over_ten(points: int, sev: int) -> None:
    assert sp.severity(points) == sev


def test_each_tenth_of_the_hull_lost_counts() -> None:
    assert sp.sustained(80, 80, 72) == 1
    assert sp.sustained(80, 80, 60) == 2
    assert sp.sustained(80, 75, 73) == 0
    assert sp.sustained(0, 0, 0) == 0
    assert sp.sustained(40, 50, 30) == 2


# ---------- criticals ----------


def test_a_location_is_read_in_any_spelling() -> None:
    assert sp.location_named("M Drive") == "m-drive"
    assert sp.location_named("Power_Plant") == "power plant"
    assert sp.location_named("galley") is None


def test_the_location_table() -> None:
    assert sp.location([1, 1]) == "sensors"
    assert sp.location([3, 4]) == "hull"
    assert sp.location([6, 6]) == "computer"
    with pytest.raises(RuleError):
        sp.location([3])


def test_a_new_critical_lands_at_its_severity_with_that_row_only() -> None:
    got = sp.critical({}, "m-drive", 3)
    assert got.severity == 3
    assert [s.severity for s in got.steps] == [3]
    assert got.steps[0].thrust == -1


def test_a_saved_severity_that_is_not_one_reads_as_none_or_is_capped() -> None:
    assert sp.critical({"armour": "x"}, "armour", 1).severity == 1
    assert sp.critical({"armour": -2}, "armour", 1).severity == 1
    assert sp.critical({"armour": 9}, "armour", 1).overflow
    assert sp.pilot_dm({"m-drive": True}) is None
    assert sp.sensor_reach({"sensors": "3"}) is sp.Band.DISTANT


def test_a_lesser_critical_raises_the_severity_by_one() -> None:
    got = sp.critical({"armour": 3}, "armour", 1)
    assert got.severity == 4 and [s.armour_dice for s in got.steps] == ["1D"]


def test_past_six_the_hull_takes_it() -> None:
    got = sp.critical({"sensors": 6}, "sensors", 2)
    assert got.overflow and not got.steps


def test_a_critical_s_bad_location_or_severity_is_refused() -> None:
    with pytest.raises(RuleError):
        sp.critical({}, "galley", 1)
    with pytest.raises(RuleError):
        sp.critical({}, "hull", 0)


def test_each_location_s_one_off_effects() -> None:
    def at(loc: str, sev: int) -> sp.Step:
        return sp.critical({loc: sev - 1}, loc, 1).steps[0]

    assert at("hull", 4).hull_dice == "4D"
    assert at("armour", 1).armour_lost == 1
    assert at("armour", 5).hull_critical
    assert at("power plant", 2).thrust == -1
    assert at("power plant", 4).thrust == sp.THRUST_ZERO
    assert at("power plant", 6).hull_critical == "1D"
    assert at("fuel", 6).hull_critical == "1D"
    assert at("armour", 5).hull_critical == "1"
    assert at("m-drive", 5).thrust == sp.THRUST_ZERO
    assert at("weapon", 1).weapon == "bane"
    assert at("weapon", 2).weapon == "disabled"
    assert at("weapon", 4).weapon == "destroyed" and at("weapon", 4).hull_critical
    assert at("fuel", 3).fuel == "tenths"
    assert at("fuel", 4).fuel == "all"
    assert at("fuel", 1).fuel == ""
    assert (at("crew", 1).crew_hit, at("crew", 1).crew_dice) == ("one", "1D")
    assert (at("crew", 5).crew_hit, at("crew", 5).crew_dice) == ("all", "3D")
    assert at("crew", 2).crew_dice == ""
    assert at("computer", 1).text.startswith("DM-2")


def test_lasting_effects_read_the_severity_now_unless_jury_rigged() -> None:
    crits = {"m-drive": 3, "sensors": 3}
    assert sp.pilot_dm(crits) == sp.DM("damaged M-drive", -3)
    assert sp.pilot_dm(crits, ["m-drive"]) is None
    assert sp.pilot_dm({"m-drive": 6}) == sp.DM("damaged M-drive", -4)
    assert sp.sensor_dm(crits) == sp.DM("damaged sensors", -2)
    assert sp.sensor_dm(crits, ["sensors"]) is None
    assert sp.sensor_reach(crits) is sp.Band.SHORT
    assert sp.sensor_reach({}) is sp.Band.DISTANT
    assert sp.sensor_reach({"sensors": 6}) is None
    assert sp.repair_dm(2) == sp.DM("Severity 2", -2)


# ---------- weapons ----------


def test_a_weapon_is_read_with_its_mount_and_gunner_skill() -> None:
    got = sp.weapon({"name": " Twin  laser ", "damage": "2d", "range": "Short"})
    assert got == {"name": "Twin laser", "damage": "2D", "range": "short", "mount": "turret"}
    assert sp.gunner_skill("turret") == "gunner (turret)"
    assert sp.gunner_skill("bay") == "gunner (capital)"


@pytest.mark.parametrize(
    "raw",
    [
        "laser",
        {"damage": "2D", "range": "short"},
        {"name": "x", "damage": "lots", "range": "short"},
        {"name": "x", "damage": "2DD", "range": "short"},
        {"name": "x", "damage": "2D", "range": "orbit"},
        {"name": "x", "damage": "2D", "range": "short", "mount": "sling"},
    ],
)
def test_a_bad_weapon_is_refused(raw: object) -> None:
    with pytest.raises(RuleError):
        sp.weapon(raw)


def test_a_weapon_list_is_bounded() -> None:
    one = {"name": "x", "damage": "1D", "range": "short"}
    assert len(sp.weapons([one, one])) == 2
    with pytest.raises(RuleError):
        sp.weapons([one] * 13)
    with pytest.raises(RuleError):
        sp.weapons(one)


def test_a_laser_s_own_dm_and_a_weapon_s_given_one() -> None:
    assert sp.weapon_dm({"name": "Beam Laser"}) == sp.DM("Beam Laser", 4)
    assert sp.weapon_dm({"name": "Triple pulse laser turret"}) == sp.DM(
        "Triple pulse laser turret", 2
    )
    assert sp.weapon_dm({"name": "Missile rack"}) is None
    got = sp.weapon({"name": "Odd gun", "damage": "2D", "range": "long", "dm": -1})
    assert got["dm"] == -1 and sp.weapon_dm(got) == sp.DM("Odd gun", -1)
    with pytest.raises(RuleError):
        sp.weapon({"name": "x", "damage": "2D", "range": "long", "dm": 9})


def test_a_grade_as_a_spacecraft_entry_writes_it() -> None:
    assert sp.grade_name("Civilian Grade (DM-2)") == "civilian"
    assert sp.sensors_dm("Military Grade (DM+0)") == 0
