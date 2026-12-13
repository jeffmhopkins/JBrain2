"""Space combat as the Core Rulebook writes it (p154-163), from the 2026-12-12 audit: pursuit
nets the two ships' Thrust, Repair System is an Engineer check that gains DM+1 a round and
gives back a critical's effects for 1D hours, sustained damage every 10% rounded up, the
dogfight DM-6 for big ships at Close, criticals re-rolled for what a ship lacks, jamming for a
nearby ally, double and triple turrets, the Tactics check's INT, duties and surprise. Every
ship, weapon and name is invented."""

from __future__ import annotations

import random
from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import ship as sh
from jbrain.rpg.traveller import space as sp
from jbrain.rpg.traveller import space_play as sx
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_rpg_traveller_play import traveller
from tests.unit.test_traveller_space_missiles import armed, got, start
from tests.unit.test_traveller_space_play import LASER, MISSILE, corsair, crew_table

SAND = {"name": "Sandcaster", "damage": "Special", "range": "special"}


def ours(t: TravellerTable) -> dict[str, Any]:
    return t.state["space"]["ships"][0]


def last_check(t: TravellerTable) -> dict[str, Any]:
    return next(e for e in reversed(t.transcript) if e.get("t") == "roll")


def sources(entry: dict[str, Any]) -> dict[str, int]:
    return {d["source"]: d["value"] for d in entry["dms"]}


# ---------- F1: pursuit nets the two ships' Thrust (p156) ----------


def chase(first: str) -> list[str]:
    t = crew_table()
    t.state["ship"]["thrust"] = 4
    sx.start(t, [corsair(range="medium", thrust=2)], "A runner.", stations={"s1": "pilot"})
    seen = []
    for _ in range(3):
        moves = {
            "ship": lambda: sx.manoeuvre(t, "ship", 4, "close", "After it.", target="corsair"),
            "corsair": lambda: sx.manoeuvre(t, "corsair", 2, "open", "Away."),
        }
        moves[first]()
        moves["corsair" if first == "ship" else "ship"]()
        c = sx._ship(t, "corsair")
        seen.append(f"{c['band']} {c['progress']} {c['heading']}")
        sx.next_round(t)
    return seen


def test_a_faster_pursuer_gains_the_difference_whoever_moves_first() -> None:
    # Net 2 a round toward Medium's 5: still Medium after two rounds, Short after the third.
    want = ["medium 2 closer", "medium 4 closer", "short 1 closer"]
    assert chase("ship") == want
    assert chase("corsair") == want


def test_a_pursuer_later_in_the_order_holds_a_ship_breaking_away() -> None:
    t = crew_table()
    sx.start(t, [corsair(range="distant")], "It runs.", stations={"s1": "pilot"})
    c = sx._ship(t, "corsair")
    c.update(progress=48, heading="further")
    assert "breaks away" in sx.manoeuvre(t, "corsair", 3, "open", "Run.")
    with pytest.raises(TableError, match="out of the fight"):
        sx.manoeuvre(t, "corsair", 1, "open", "Again.")
    said = sx.manoeuvre(t, "ship", 2, "close", "Stay on it.", target="corsair")
    assert "still in the fight" in said and "out" not in c
    assert (c["band"], c["progress"], c["heading"]) == ("distant", 49, "further")


def test_a_salvo_still_flies_at_a_ship_held_as_it_breaks_away() -> None:
    t = armed()
    start(t, range="distant")
    sx.attack(t, "ship", "missile", "corsair", "Launch.", gunner="s2")
    c = sx._ship(t, "corsair")
    c.update(progress=48, heading="further")
    assert "breaks away" in sx.manoeuvre(t, "corsair", 3, "open", "Run.")
    assert [v["id"] for v in t.state["space"]["salvos"]] == ["m1"]
    assert "still in the fight" in sx.manoeuvre(
        t, "ship", 2, "close", "Stay on it.", target="corsair"
    )
    assert [v["id"] for v in t.state["space"]["salvos"]] == ["m1"]


def test_a_salvo_at_a_ship_that_got_away_goes_inert_at_the_round_s_end() -> None:
    t = armed()
    start(t, range="distant")
    sx.attack(t, "ship", "missile", "corsair", "Launch.", gunner="s2")
    sx._ship(t, "corsair").update(progress=48, heading="further")
    sx.manoeuvre(t, "corsair", 3, "open", "Run.")
    sx.next_round(t)
    assert t.state["space"]["salvos"] == []


# ---------- F2, F3: Repair System (p161) ----------


def engineer_table() -> TravellerTable:
    t = crew_table()
    t.state["seats"][2]["sheet"] = traveller(
        "Tolle",
        {"STR": 7, "DEX": 8, "END": 8, "INT": 6, "EDU": 12, "SOC": 5},
        {"base": {}, "specialities": {"engineer": {"power": 2, "m-drive": 1}}},
    )
    return t


def test_repair_is_an_engineer_check_on_int_or_edu() -> None:
    t = engineer_table()
    sx.start(t, [corsair()], "Hit.", stations={"s1": "pilot", "s2": "engineer"})
    ours(t)["crits"] = {"sensors": 1}
    sx.action(t, "ship", "repair", "Tolle rewires the array.", location="sensors")
    entry = last_check(t)
    assert entry["skill"] == "Engineer (power)" and entry["characteristic"] == "EDU"
    assert sources(entry)["Severity 1"] == -1


def test_the_referee_s_engineer_number_and_an_old_mechanic_one() -> None:
    t = crew_table()
    sx.start(t, [corsair(engineer=4)], "Hit.")
    them = sx._ship(t, "corsair")
    assert them["crew"]["engineer"] == 4 and sx._crew_dm(them, "engineer") == 4
    them["crew"] = {"pilot": 1, "gunner": 2, "sensors": 0, "mechanic": 3}
    assert sx._crew_dm(them, "engineer") == 3
    t.state["space"] = None
    sx.start(t, [corsair(mechanic=2)], "Hit.")
    assert sx._ship(t, "corsair")["crew"]["engineer"] == 2


def test_each_round_on_the_same_critical_adds_dm_1_until_it_is_hit_again() -> None:
    t = crew_table()
    sx.start(t, [corsair(engineer=-3)], "Hit.")
    them = sx._ship(t, "corsair")
    them["crits"] = {"m-drive": 4}
    # 2D - 3 - 4 can't reach 8: every try fails, and each earns the next DM+1.
    sx.action(t, "corsair", "repair", "Patch.", location="m-drive")
    assert "rounds already worked" not in sources(last_check(t))
    with pytest.raises(TableError, match="already been worked on"):
        sx.action(t, "corsair", "repair", "Again.", location="m-drive")
    sx.next_round(t)
    sx.action(t, "corsair", "repair", "Patch.", location="m-drive")
    assert sources(last_check(t))["rounds already worked"] == 1
    sx.next_round(t)
    sx.action(t, "corsair", "repair", "Patch.", location="m-drive")
    assert sources(last_check(t))["rounds already worked"] == 2
    sx._critical_at(t, them, "m-drive", 1)
    sx.next_round(t)
    sx.action(t, "corsair", "repair", "Start over.", location="m-drive")
    assert "rounds already worked" not in sources(last_check(t))


def test_a_refused_repair_call_earns_nothing() -> None:
    t = crew_table()
    sx.start(t, [corsair()], "Hit.", stations={"s1": "pilot", "s2": "engineer"})
    ours(t)["crits"] = {"sensors": 1}
    t.state["seats"][2]["sheet"]["lifepath"]["chars"]["lost"] = {"STR": 7}
    with pytest.raises(TableError, match="out of the action"):
        sx.action(t, "ship", "repair", "x", location="sensors", seat="s2")
    assert not ours(t).get("repair_work")


# ---------- F4, F5: what a jury-rig gives back, and for how long (p161) ----------


def test_a_jury_rig_gives_back_lost_thrust_and_a_disabled_weapon() -> None:
    t = armed(weapons=[LASER, MISSILE])
    t.state["ship"]["thrust"] = 3
    start(t)
    ship = ours(t)
    sx._critical_at(t, ship, "power plant", 1)
    sx._critical_at(t, ship, "m-drive", 2)
    assert sx.thrust_now(ship) == 1 and ship["thrust_from"] == {"power plant": 1, "m-drive": 1}
    sx._repaired(t, ship, "m-drive")
    assert sx.thrust_now(ship) == 2
    ship["weapons"][0]["state"] = "disabled"
    ship["weapons"][1]["state"] = "destroyed"
    ship["crits"]["weapon"] = 3
    sx._repaired(t, ship, "weapon")
    assert sx.gun_state(ship, ship["weapons"][0]) == ""
    assert sx.gun_state(ship, ship["weapons"][1]) == "destroyed"
    sx.attack(t, "ship", "pulse laser", "corsair", "Back in it.", gunner="s2")
    with pytest.raises(TableError, match="destroyed"):
        sx.attack(t, "ship", "missile rack", "corsair", "x", gunner="s2")


def test_hull_damage_and_what_was_destroyed_can_t_be_jury_rigged() -> None:
    t = crew_table()
    sx.start(t, [corsair()], "Hit.", stations={"s1": "pilot", "s2": "engineer"})
    for loc, sev in (("hull", 1), ("armour", 1), ("cargo", 2), ("j-drive", 3), ("fuel", 4)):
        ours(t)["crits"] = {loc: sev}
        with pytest.raises(TableError, match="can't\\s+mend"):
            sx.action(t, "ship", "repair", "x", location=loc)
    assert sp.repairable("j-drive", 2) and sp.repairable("weapon", 6)


def test_a_jury_rig_lasts_1d_hours_of_rounds() -> None:
    t = crew_table()
    sx.start(t, [corsair()], "Hit.")
    ship = ours(t)
    ship["crits"] = {"sensors": 2}
    sx._repaired(t, ship, "sensors")
    hours = changes_of(t, "repair")[-1]["hours"]
    assert ship["repaired_until"]["sensors"] == 1 + hours * 10
    ship["repaired_until"]["sensors"] = 2
    sx.next_round(t)
    assert ship["repaired"] == ["sensors"]
    said = sx.next_round(t)
    assert "gives out" in said and ship["repaired"] == []


def test_a_jury_rigged_jump_drive_jumps_out() -> None:
    t = crew_table()
    sx.start(t, [corsair()], "Hit.")
    sheet = t.state["ship"]
    sheet["crits"] = {"j-drive": 2}
    ours(t)["crits"] = {"j-drive": 2}
    assert sx.jump_drive_severity(sheet, t.state["space"]) == 2
    ours(t)["repaired"] = ["j-drive"]
    assert sx.jump_drive_severity(sheet, t.state["space"]) == 0
    assert sx.jump_drive_severity(sheet) == 2


def test_a_jury_rig_in_a_later_fight_gives_back_thrust_lost_before_it() -> None:
    t = armed(weapons=[LASER])
    t.state["ship"]["thrust"] = 3
    start(t)
    sx._critical_at(t, ours(t), "m-drive", 2)
    sx.end(t, "It breaks off.")
    assert t.state["ship"]["damage"]["thrust_from"] == {"m-drive": 1}
    start(t)
    assert sx.thrust_now(ours(t)) == 2
    sx._repaired(t, ours(t), "m-drive")
    assert sx.thrust_now(ours(t)) == 3


def test_a_jury_rig_gives_back_thrust_poor_maintenance_took() -> None:
    t = armed(weapons=[LASER])
    sheet = t.state["ship"]
    sheet["thrust"] = 3
    for seed in range(20):
        for key in ("crits", "damage"):
            sheet.pop(key, None)
        sh.poor_maintenance(sheet, "Drive Damaged", random.Random(seed))
        if "m-drive" in sheet.get("crits", {}):
            break
    assert sheet["damage"] == {"thrust_lost": 1, "thrust_from": {"m-drive": 1}}
    start(t)
    sx._repaired(t, ours(t), "m-drive")
    assert sx.thrust_now(ours(t)) == 3


def test_poor_maintenance_s_power_plant_lands_as_a_plant_critical() -> None:
    t = armed(weapons=[LASER])
    sheet = t.state["ship"]
    sheet.update(power=100, tons=200)
    sh.poor_maintenance(sheet, "Power Plant", random.Random(1))
    assert sheet["crits"] == {"power plant": 1} and sheet["damage"]["power_cut"] == 25
    start(t)
    budget = sx.power_of(ours(t))
    assert budget is not None and budget["have"] == 75
    sx._repaired(t, ours(t), "power plant")
    budget = sx.power_of(ours(t))
    assert budget is not None and budget["have"] == 100
    sx.end(t, "Clear.")
    sh.change(sheet, repair="power plant")
    assert "crits" not in sheet or not sheet["crits"]
    assert "power_cut" not in (sheet.get("damage") or {})


def test_a_repair_gives_back_only_the_thrust_its_location_took() -> None:
    sheet: dict[str, Any] = {
        "name": "K",
        "thrust": 3,
        "crits": {"m-drive": 2, "power plant": 1},
        "damage": {"thrust_lost": 2, "thrust_from": {"m-drive": 1, "power plant": 1}},
    }
    sh.change(sheet, repair="m-drive")
    assert sheet["damage"] == {"thrust_lost": 1, "thrust_from": {"power plant": 1}}


def test_a_jury_rigged_jump_drive_outlasts_the_fight_for_its_hours() -> None:
    t = crew_table()
    sx.start(t, [corsair()], "Hit.")
    sheet = t.state["ship"]
    ours(t)["crits"] = {"j-drive": 2}
    sx._repaired(t, ours(t), "j-drive")
    hours = changes_of(t, "repair")[-1]["hours"]
    said = sx.end(t, "It breaks off.")
    assert "jury-rigged j-drive holds" in said
    now = int(t.state["time"].get("seconds", 0))
    assert sheet["jury_rigged"] == {"j-drive": now + hours * 3600}
    assert sx.jump_drive_severity(sheet, None, now) == 0
    assert sx.jump_drive_severity(sheet, None, now + hours * 3600) == 2
    sx.start(t, [corsair()], "Again.")
    assert ours(t)["repaired"] == ["j-drive"]
    sx.end(t, "x")
    sh.change(sheet, repair="j-drive")
    assert "jury_rigged" not in sheet


def changes_of(t: TravellerTable, event: str) -> list[dict[str, Any]]:
    return [
        e["detail"]
        for e in t.transcript
        if e.get("t") == "change" and e.get("kind") == "space" and e["detail"]["event"] == event
    ]


# ---------- F7: jumping out mid-fight (p160) ----------


def test_plotting_a_jump_mid_fight_takes_dm_2() -> None:
    t = crew_table()
    t.state["ship"]["jump"] = 2
    sx.start(t, [corsair()], "Hit.")
    t.plot_jump("s1", "Further Reach", 1, "Out of here.")
    assert sources(last_check(t))["jumping in combat"] == -2


# ---------- F8: big ships at Close (p162) ----------


def test_a_big_ship_at_close_takes_dm_6_with_no_dogfight_called() -> None:
    t = crew_table()
    sx.start(t, [corsair(range="close")], "Knife range.", stations={"s1": "pilot", "s2": "gunner"})
    sx.attack(t, "ship", "pulse laser", "corsair", "Fire.", gunner="s2")
    assert sources(last_check(t))["too big to dogfight"] == -6
    t = crew_table()
    sx.start(t, [corsair(range="short")], "Further.", stations={"s1": "pilot", "s2": "gunner"})
    sx.attack(t, "ship", "pulse laser", "corsair", "Fire.", gunner="s2")
    assert "too big to dogfight" not in sources(last_check(t))


# ---------- F10: sustained damage every 10% rounded up (p158) ----------


def test_sustained_damage_steps_round_up() -> None:
    assert sp.sustained(45, 45, 36) == 1
    assert sp.sustained(45, 45, 35) == 2
    assert sp.sustained(80, 80, 72) == 1 and sp.sustained(80, 80, 73) == 0


# ---------- F13: a location the ship lacks is rolled again (p158) ----------


def test_a_critical_rerolls_a_location_the_ship_lacks(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed(weapons=[])
    t.state["ship"].update(jump=0, cargo=0)
    start(t)
    rolls = iter(["j-drive", "cargo", "weapon", "sensors"])
    monkeypatch.setattr(sp, "location", lambda faces: next(rolls))
    sx._critical(t, ours(t), 1)
    assert ours(t)["crits"] == {"sensors": 1}


# ---------- F14: jamming a salvo at a nearby ally (p161-162) ----------


def two_ships(wing: str) -> TravellerTable:
    t = armed(weapons=[LASER, MISSILE])
    sx.start(
        t,
        [corsair(range="adjacent"), corsair(name="Wing", range=wing)],
        "Two of them.",
        stations={"s1": "pilot", "s2": "gunner"},
    )
    sx.attack(t, "ship", "missile rack", "wing", "Launch.", gunner="s2")
    return t


def test_jamming_covers_a_ship_of_the_same_side_within_close() -> None:
    t = two_ships("adjacent")
    assert "jamming" in sx.action(t, "corsair", "jam_missiles", "Cover it.", target="m1").lower()
    t = two_ships("close")
    with pytest.raises(TableError, match="within Close range"):
        sx.action(t, "corsair", "jam_missiles", "Too far.", target="m1")


# ---------- F6: double and triple turrets (p158, p160) ----------


def test_a_turret_s_count_and_its_linked_bonuses() -> None:
    triple = sp.weapon({**LASER, "count": 3})
    assert triple["count"] == 3 and sp.linked_damage(triple) == 4
    assert sp.point_defence_dm(triple) == sp.DM("3 linked lasers", 2)
    assert sp.weapon_power(triple) == 13 and sp.weapon_power(sp.weapon(LASER)) == 5
    assert sp.linked_damage(sp.weapon({**MISSILE, "count": 2})) == 0
    assert "count" not in sp.weapon({**LASER, "count": 1})
    with pytest.raises(RuleError, match="1 to 3"):
        sp.weapon({**LASER, "count": 4})
    with pytest.raises(RuleError, match="turret"):
        sp.weapon({**LASER, "count": 2, "mount": "fixed"})
    hit = sp.hit("2D", [3, 3], got(1), 2, linked=4)
    assert hit.points == 6 + 1 + 4 - 2 and hit.raw == 11


def test_a_triple_laser_hits_harder_and_a_triple_rack_launches_three() -> None:
    t = armed(weapons=[{**LASER, "count": 3}, {**MISSILE, "count": 3}])
    start(t)
    sx.attack(t, "ship", "pulse laser", "corsair", "All three.", gunner="s2")
    if last_check(t)["outcome"] == "success":
        hit = changes_of(t, "hit")[-1]
        assert hit["points"] == max(0, sum(hit["dice"]) + last_check(t)["effect"] + 4 - 1)
    sx.attack(t, "ship", "missile rack", "corsair", "Launch.", gunner="s2")
    assert t.state["space"]["salvos"][0]["missiles"] == 3
    assert ours(t)["weapons"][1]["ammo"] == 9


def test_linked_sandcasters_add_armor() -> None:
    t = armed(weapons=[LASER, {**SAND, "count": 2}])
    start(t)
    assert sx._sand_up(t, ours(t), got(2), against="", keep=False, linked=1) >= 1 + 2 + 1


def test_a_pack_s_mounts_in_words_read_against_its_weapons() -> None:
    catalog = {
        "ray": {"name": "Ray Gun", "category": "spacecraft", "damage": "3D", "range": "short"},
        "dart": {"name": "Dart Rack", "category": "spacecraft", "damage": "2D", "range": "special"},
        "knife": {"name": "Ray Gun", "category": "melee", "damage": "1D", "range": "melee"},
    }
    got_ = sp.pack_weapons(
        [
            "Two Triple Turrets (Ray Guns)",
            "Double Turret (Dart Racks)",
            "Fixed Mount (Ray Gun)",
            "Fixed Mount",
            "Triple Turrets x 2 (no weapons fitted)",
        ],
        catalog,
    )
    assert [(w["name"], w.get("count", 1), w["mount"]) for w in got_] == [
        ("Triple Ray Gun 1", 3, "turret"),
        ("Triple Ray Gun 2", 3, "turret"),
        ("Double Dart Rack", 2, "turret"),
        ("Ray Gun", 1, "fixed"),
    ]
    assert got_[0]["damage"] == "3D" and got_[2]["range"] == "any"
    with pytest.raises(RuleError, match="no ship weapon"):
        sp.pack_weapons(["Single Turret (Plasma Lance)"], catalog)
    with pytest.raises(RuleError, match="not a mount"):
        sp.pack_weapons(["a laser somewhere"], catalog)
    craft = {"name": "Hauler", "weapons": ["Double Turret (Ray Guns)"]}
    assert sh.spec({"name": "K"}, craft, catalog)["weapons"][0]["count"] == 2
    assert "weapons" not in sh.spec({"name": "K"}, craft)


# ---------- F11: the Tactics (naval) check (p155) ----------


def test_the_captain_s_tactics_check_adds_int_and_the_referee_s_commander_rolls() -> None:
    t = crew_table()
    sx.start(t, [corsair(tactics=2)], "Hit.", stations={"s1": "captain", "s2": "pilot"})
    rolls = [e for e in t.transcript if e.get("skill") == "Tactics (naval)"]
    assert any(d["source"].startswith("INT") for d in rolls[0]["dms"])
    theirs = [e for e in t.transcript if e.get("who") == "Corsair" and e.get("roll") == "check"]
    assert sources(theirs[0])["Corsair's crew"] == 2


# ---------- F12: duties, reassignment and surprise (p154-155, p161) ----------


def test_a_traveller_acts_only_from_their_own_station() -> None:
    t = crew_table()
    sx.start(t, [corsair()], "Hit.", stations={"s1": "pilot", "s2": "gunner"})
    ours(t)["crits"] = {"sensors": 1}
    with pytest.raises(TableError, match="is at gunner, not engineer"):
        sx.action(t, "ship", "repair", "x", location="sensors", seat="s2")
    t.state["space"] = None
    with pytest.raises(TableError, match="only one pilot"):
        sx.start(t, [corsair()], "x", stations={"s1": "pilot", "s2": "pilot"})


def test_reassignment_takes_the_round_and_holds_from_the_next() -> None:
    t = crew_table()
    sx.start(t, [corsair()], "Hit.", stations={"s1": "pilot", "s2": "gunner"})
    with pytest.raises(TableError, match="only one"):
        sx.action(t, "ship", "reassign", "x", seat="s2", target="pilot")
    said = sx.action(t, "ship", "reassign", "Tolle runs aft.", seat="s2", target="engineer")
    assert "next round" in said
    with pytest.raises(TableError, match="does nothing else"):
        sx.attack(t, "ship", "pulse laser", "corsair", "x", gunner="s2")
    assert "Tolle is now at engineer" in sx.next_round(t)
    assert t.state["space"]["stations"]["s2"] == {"station": "engineer"}
    with pytest.raises(TableError, match="crew's own ship"):
        sx.action(t, "corsair", "reassign", "x", seat="s2", target="pilot")


def test_a_surprised_ship_does_nothing_in_round_1() -> None:
    t = crew_table()
    sx.start(t, [corsair(surprised=True)], "Ambush.", stations={"s1": "pilot", "s2": "gunner"})
    for act in (
        lambda: sx.attack(t, "corsair", "pulse laser", "ship", "x"),
        lambda: sx.manoeuvre(t, "corsair", 1, "evade", "x"),
        lambda: sx.action(t, "corsair", "sensor_lock", "x", target="ship"),
    ):
        with pytest.raises(TableError, match="surprise"):
            act()
    assert "surprised" in sx.space_text(t.state, gm=True)
    sx.next_round(t)
    sx.manoeuvre(t, "corsair", 1, "evade", "Now it moves.")
    t2 = crew_table()
    sx.start(t2, [corsair()], "Caught.", our_ship={"surprised": True})
    with pytest.raises(TableError, match="surprise"):
        sx.manoeuvre(t2, "ship", 1, "evade", "x")
