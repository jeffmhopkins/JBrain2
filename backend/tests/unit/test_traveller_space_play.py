"""A space fight at the table (traveller/space_play.py): stations, initiative, maneuver,
attacks with every DM, hull damage, criticals, sensor locks, jury-rigs, rounds and the ship
sheet carried after. Every ship, weapon and name is invented."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import referee as ref
from jbrain.rpg.traveller import ship as sh
from jbrain.rpg.traveller import space as sp
from jbrain.rpg.traveller import space_play as sx
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_rpg_traveller_play import table, traveller

LASER = {"name": "Pulse laser", "damage": "2D", "range": "short"}
MISSILE = {"name": "Missile rack", "damage": "4D", "range": "any"}


def crew_table(s1: str = "persona", s2: str = "persona", seed: int = 3) -> TravellerTable:
    t = table(s1, s2, seed)
    t.rules = None
    t.state["seats"][1]["sheet"] = traveller(
        "Ines",
        skills={"base": {}, "specialities": {"pilot": {"spacecraft": 2}, "tactics": {"naval": 1}}},
    )
    t.state["seats"][2]["sheet"] = traveller(
        "Tolle",
        skills={"base": {"mechanic": 1}, "specialities": {"gunner": {"turret": 2}}},
    )
    t.state["ship"] = sh.new_ship(
        sh.spec(
            {
                "name": "Kettle",
                "tons": 200,
                "thrust": 2,
                "hull": 80,
                "fuel": 40,
                "armour": 2,
                "sensors": "civilian",
                "weapons": [LASER],
            }
        )
    )
    return t


def corsair(**more: Any) -> dict[str, Any]:
    return {
        "name": "Corsair",
        "range": "short",
        "hull": 40,
        "thrust": 3,
        "armour": 1,
        "weapons": [LASER, MISSILE],
        "pilot": 1,
        "gunner": 2,
        **more,
    }


def fight(t: TravellerTable, **kw: Any) -> str:
    return sx.start(t, [corsair()], "A corsair drops out of the sun.", **kw)


def changes(t: TravellerTable, event: str) -> list[dict[str, Any]]:
    return [
        e["detail"]
        for e in t.transcript
        if e.get("t") == "change" and e.get("kind") == "space" and e["detail"]["event"] == event
    ]


# ---------- starting ----------


def test_a_fight_rolls_each_ship_s_initiative_and_posts_the_crew() -> None:
    t = crew_table()
    said = fight(t)
    assert "round 1" in said
    space = t.state["space"]
    assert [s["id"] for s in space["ships"]] == ["ship", "corsair"]
    assert space["stations"]["s1"] == {"station": "pilot"}
    assert space["stations"]["s2"] == {"station": "gunner", "weapon": 0}
    inits = [e for e in t.transcript if e.get("roll") == "initiative"]
    assert [e["who"] for e in inits] == ["Kettle", "Corsair"]
    ours = inits[0]
    assert {d["source"]: d["value"] for d in ours["dms"]} == {"Pilot": 2, "Thrust": 2}
    assert ours["effect"] == ours["total"]
    assert sorted(space["order"]) == ["corsair", "ship"]


def test_a_captain_adds_tactics_to_initiative() -> None:
    t = crew_table()
    fight(t, stations={"s1": "captain", "s2": "gunner: pulse"})
    tactics = [e for e in t.transcript if e.get("skill") == "Tactics (naval)"]
    assert len(tactics) == 1
    first = next(e for e in t.transcript if e.get("roll") == "initiative")
    sources = [d["source"] for d in first["dms"]]
    # No pilot at the helm: the ship flies at DM-3.
    assert ("Tactics (naval)" in sources) == (tactics[0]["effect"] != 0)
    assert {d["source"]: d["value"] for d in first["dms"]}["Pilot"] == -3


@pytest.mark.parametrize(
    ("ships", "kw", "match"),
    [
        ([], {}, "ships the crew faces"),
        ([corsair()] * 9, {}, "At most"),
        (["x"], {}, "Each ship"),
        ([{"name": "", "hull": 1, "range": "short"}], {}, "needs a name"),
        ([corsair(hull=0)], {}, "hull"),
        ([corsair(range="orbit")], {}, "range band"),
        ([corsair(weapons=[{"name": "x"}])], {}, "damage"),
        ([corsair(sensors="psychic")], {}, "Sensors"),
        ([corsair(pilot=9)], {}, "pilot"),
        ([corsair()], {"stations": {"s9": "pilot"}}, "not a crew seat"),
        ([corsair()], {"stations": {"s1": "cook"}}, "station"),
        ([corsair()], {"stations": {"s1": "gunner: railgun"}}, "no weapon"),
    ],
)
def test_a_bad_fight_is_refused(ships: list[Any], kw: dict[str, Any], match: str) -> None:
    t = crew_table()
    with pytest.raises(TableError, match=match):
        sx.start(t, ships, "why", **kw)
    assert not t.state.get("space")


def test_no_why_two_fights_or_no_ship_are_refused() -> None:
    t = crew_table()
    with pytest.raises(TableError, match="Say what"):
        sx.start(t, [corsair()], " ")
    fight(t)
    with pytest.raises(TableError, match="already on"):
        fight(t)
    bare = table()
    bare.state["ship"] = {"name": ""}
    with pytest.raises(TableError, match="no ship"):
        fight(bare)


def test_a_ship_sheet_without_combat_numbers_takes_them_once() -> None:
    t = table()
    t.rules = None
    t.state["ship"] = sh.new_ship(sh.spec({"name": "Kettle"}))
    with pytest.raises(TableError, match="no hull"):
        fight(t)
    fight(
        t,
        our_ship={
            "hull": 60,
            "thrust": 1,
            "armour": 3,
            "sensors": "Military",
            "weapons": [MISSILE],
        },
    )
    sheet = t.state["ship"]
    assert sheet["hull"] == 60 and sheet["hull_now"] == 60 and sheet["sensors"] == "military"
    assert sheet["weapons"][0]["range"] == "any"


def test_nobody_at_a_station_when_all_are_down() -> None:
    t = crew_table()
    for s in t.crew():
        s["sheet"]["lifepath"]["chars"]["lost"] = {"STR": 7, "DEX": 10, "END": 8}
    fight(t)
    assert t.state["space"]["stations"] == {}


def test_spare_crew_take_captain_then_engineer() -> None:
    t = crew_table()
    t.state["ship"]["weapons"] = []
    t.state["seats"][3] = {
        "seat": "s3",
        "kind": "persona",
        "persona": "x",
        "character_id": 3,
        "sheet": traveller("Odo"),
    }
    t.state["seats"][4] = {
        "seat": "s4",
        "kind": "persona",
        "persona": "y",
        "character_id": 4,
        "sheet": traveller("Bram"),
    }
    fight(t)
    got = sorted(p["station"] for p in t.state["space"]["stations"].values())
    assert got == ["captain", "engineer", "pilot", "sensors"]


# ---------- maneuver ----------


def test_closing_spends_thrust_and_carries_progress() -> None:
    t = crew_table()
    fight(t)
    corsair_ship = sx._ship(t, "corsair")
    corsair_ship["band"] = "medium"
    said = sx.manoeuvre(t, "ship", 2, "close", "Ines burns toward them.")
    assert "3 more Thrust" in said
    assert corsair_ship["progress"] == 2
    with pytest.raises(TableError, match="only 0 Thrust"):
        sx.manoeuvre(t, "ship", 1, "close", "more")
    sx.manoeuvre(t, "corsair", 3, "close", "It closes.")
    assert corsair_ship["band"] == "short" and corsair_ship["progress"] == 0
    # Turning back loses what was spent toward the other way.
    sx.next_round(t)
    sx.manoeuvre(t, "ship", 1, "open", "Ines pulls away.")
    assert corsair_ship["progress"] == 1 and corsair_ship["heading"] == "further"


def test_opening_past_distant_breaks_away() -> None:
    t = crew_table()
    fight(t)
    c = sx._ship(t, "corsair")
    c.update(band="distant", progress=48, heading="further")
    said = sx.manoeuvre(t, "corsair", 3, "open", "It runs.")
    assert "breaks away" in said and c["out"] == "escaped"
    with pytest.raises(TableError, match="out of the fight"):
        sx.manoeuvre(t, "corsair", 1, "open", "again")


def test_manoeuvre_refuses_nonsense() -> None:
    t = crew_table()
    fight(t)
    with pytest.raises(TableError, match="whole number"):
        sx.manoeuvre(t, "ship", 0, "close", "x")
    with pytest.raises(TableError, match="direction"):
        sx.manoeuvre(t, "ship", 1, "sideways", "x")
    with pytest.raises(TableError, match="no ship"):
        sx.manoeuvre(t, "ghost", 1, "close", "x")
    with pytest.raises(TableError, match="another ship"):
        sx.manoeuvre(t, "ship", 1, "close", "x", target="ship")
    t.state["space"]["ships"].append({**sx._ship(t, "corsair"), "id": "second"})
    with pytest.raises(TableError, match="which ship"):
        sx.manoeuvre(t, "ship", 1, "close", "x")
    sx.manoeuvre(t, "ship", 1, "close", "x", target="second")


def test_no_fight_no_manoeuvre() -> None:
    with pytest.raises(TableError, match="no space fight"):
        sx.manoeuvre(crew_table(), "ship", 1, "close", "x")


# ---------- attacks ----------


def test_a_crew_gunner_fires_with_range_lock_and_evasion_dms() -> None:
    t = crew_table(seed=11)
    fight(t)
    them = sx._ship(t, "corsair")
    t.state["space"]["ships"][0]["locks"] = ["corsair"]
    them["evade"] = 2
    said = sx.attack(t, "ship", "pulse laser", "corsair", "Tolle fires.")
    shot = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert shot["seat"] == "s2" and shot["target_name"] == "Corsair"
    dms = {d["source"]: d["value"] for d in shot["dms"]}
    assert dms["short range"] == 1 and dms["Pulse laser"] == 2 and shot["boon"]
    assert dms["target evading"] == -1 and dms["Gunner (turret) 2"] == 2
    assert them["evade"] == 1
    assert said.startswith(shot["outcome"].split()[0].capitalize()) or "Tolle" in said
    them.pop("out", None)
    with pytest.raises(TableError, match="already fired"):
        sx.attack(t, "ship", "pulse laser", "corsair", "again")


def test_a_hit_takes_hull_and_logs_it() -> None:
    for seed in range(40):
        t = crew_table(seed=seed)
        fight(t)
        said = sx.attack(t, "corsair", "pulse laser", "ship", "It fires.")
        if "hits" in said:
            break
    else:
        raise AssertionError("no hit in 40 seeds")
    hit = changes(t, "hit")[0]
    assert hit["armour"] == 2
    ours = t.state["space"]["ships"][0]
    assert ours["hull_now"] == 80 - hit["points"] or ours.get("crits")
    assert t.state["ship"]["hull_now"] == ours["hull_now"]


def test_a_crew_check_waits_on_the_owner_then_lands() -> None:
    t = crew_table(s2="owner")
    fight(t)
    said = sx.attack(t, "ship", 0, "corsair", "Tolle fires.")
    assert "Wait for the roll" in said
    pending = t.pending
    assert pending is not None and pending["space"]["kind"] == "attack"
    t._resolve_check(pending, [6, 6], "owner")
    assert changes(t, "hit")
    assert t.space_said.startswith("Tolle") or "hits" in t.space_said


def test_an_attack_refuses_what_the_rules_forbid() -> None:
    t = crew_table()
    fight(t)
    them = sx._ship(t, "corsair")
    with pytest.raises(TableError, match="on itself"):
        sx.attack(t, "ship", 0, "ship", "x")
    with pytest.raises(TableError, match="no weapon"):
        sx.attack(t, "ship", "railgun", "corsair", "x")
    them["band"] = "long"
    with pytest.raises(TableError, match="beyond"):
        sx.attack(t, "ship", 0, "corsair", "x")
    them["band"] = "short"
    t.state["space"]["ships"][0]["crits"] = {"sensors": 6}
    with pytest.raises(TableError, match="cannot see"):
        sx.attack(t, "ship", 0, "corsair", "x")
    t.state["space"]["ships"][0]["crits"] = {}
    t.state["space"]["ships"][0]["weapons"][0]["state"] = "disabled"
    with pytest.raises(TableError, match="disabled"):
        sx.attack(t, "ship", 0, "corsair", "x")
    t.state["space"]["ships"][0]["weapons"][0]["state"] = ""
    t.state["space"]["stations"] = {}
    with pytest.raises(TableError, match="Nobody is at that gun"):
        sx.attack(t, "ship", 0, "corsair", "x")
    t.state["space"]["ships"].append({**them, "id": "pal", "side": "them"})
    with pytest.raises(TableError, match="same side"):
        sx.attack(t, "corsair", 0, "pal", "x")
    them["out"] = "destroyed"
    with pytest.raises(TableError, match="out of the fight"):
        sx.attack(t, "corsair", 0, "ship", "x")
    with pytest.raises(TableError, match="out of the fight"):
        sx.attack(t, "pal", 0, "corsair", "x")


def test_a_weapon_with_a_bane_and_a_damaged_computer() -> None:
    t = crew_table()
    fight(t)
    them = sx._ship(t, "corsair")
    them["weapons"][0]["state"] = "bane"
    them["crits"] = {"computer": 1}
    sx.attack(t, "corsair", "pulse laser", "ship", "x")
    shot = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert shot["bane"] and len(shot["dice"]) == 3
    assert {d["source"] for d in shot["dms"]} >= {"damaged computer", "Corsair's gunner"}


# ---------- damage and criticals ----------


def test_wrecking_a_ship_takes_it_out() -> None:
    t = crew_table()
    fight(t)
    them = sx._ship(t, "corsair")
    said = " ".join(sx._hull(t, them, 99))
    assert "wrecked" in said and them["out"] == "destroyed" and changes(t, "wrecked")


def test_sustained_damage_rolls_criticals() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx._hull(t, ours, 17)
    assert len(changes(t, "critical")) >= 2
    assert t.state["ship"]["crits"] == ours["crits"]


def test_each_critical_does_what_its_row_says() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx._critical_at(t, ours, "m-drive", 5)
    assert sx.thrust_now(ours) == 0 and ours["thrust_left"] == 0
    sx._critical_at(t, ours, "power plant", 1)
    assert ours["thrust_lost"] == 2
    sx._critical_at(t, ours, "armour", 1)
    assert sx.armour_now(ours) == 1
    sx._critical_at(t, ours, "armour", 3)
    assert ours["armour_lost"] >= 2
    sx._critical_at(t, ours, "weapon", 2)
    assert ours["weapons"][0]["state"] == "disabled"
    sx._critical_at(t, ours, "fuel", 4)
    assert t.state["ship"]["fuel_now"] == 0
    before = ours["hull_now"]
    sx._critical_at(t, ours, "hull", 2)
    assert ours["hull_now"] < before
    sx._critical_at(t, ours, "crew", 5)
    hurt = [e for e in t.transcript if e.get("roll") == "damage"]
    assert {e["target_id"] for e in hurt} == {"s1", "s2"}


def test_a_crit_to_the_crew_hits_one_or_some() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx._critical_at(t, ours, "crew", 1)
    assert len([e for e in t.transcript if e.get("roll") == "damage"]) == 1
    sx._critical_at(t, ours, "crew", 3)
    assert len([e for e in t.transcript if e.get("roll") == "damage"]) >= 2


def test_a_critical_past_six_goes_into_the_hull() -> None:
    t = crew_table()
    fight(t)
    them = sx._ship(t, "corsair")
    them["crits"] = {"cargo": 6}
    before = them["hull_now"]
    said = " ".join(sx._critical_at(t, them, "cargo", 1))
    assert "past Severity 6" in said and them["hull_now"] < before


def test_a_fuel_leak_drains_each_round_and_a_hull_critical_chains() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx._critical_at(t, ours, "fuel", 2)
    sx.next_round(t)
    assert t.state["ship"]["fuel_now"] < 40
    sx._critical_at(t, ours, "weapon", 4)
    assert ours["crits"].get("hull") == 1


def test_a_ship_with_nothing_left_to_lose() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    ours["weapons"][0]["state"] = "destroyed"
    sx._critical_at(t, ours, "weapon", 3)
    t.state["ship"].pop("fuel")
    sx._critical_at(t, ours, "fuel", 3)
    assert sx._hull(t, ours, 0) == []


# ---------- actions ----------


def test_a_sensor_lock_by_the_crew_and_by_them() -> None:
    for seed in range(30):
        t = crew_table(seed=seed)
        fight(t, stations={"s1": "pilot", "s2": "sensors"})
        sx.action(t, "ship", "sensor lock", "Tolle sweeps for them.", target="corsair")
        if t.state["space"]["ships"][0]["locks"]:
            break
    else:
        raise AssertionError("no lock in 30 seeds")
    check = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    assert {d["source"] for d in check["dms"]} >= {"civilian sensors"}
    for seed in range(30):
        t = crew_table(seed=seed)
        fight(t)
        said = sx.action(t, "corsair", "sensor_lock", "It paints them.", target="ship")
        if "done" in said:
            assert sx._ship(t, "corsair")["locks"] == ["ship"]
            break
    else:
        raise AssertionError("no lock in 30 seeds")


def test_a_jury_rig_sets_a_critical_aside() -> None:
    for seed in range(30):
        t = crew_table(seed=seed)
        fight(t, stations={"s1": "pilot", "s2": "engineer"})
        ours = t.state["space"]["ships"][0]
        ours["crits"] = {"m-drive": 1}
        sx.action(t, "ship", "repair", "Tolle patches the drive.", location="M-Drive")
        if ours.get("repaired"):
            assert sp.pilot_dm(ours["crits"], ours["repaired"]) is None
            break
    else:
        raise AssertionError("no repair in 30 seeds")
    for seed in range(30):
        t = crew_table(seed=seed)
        fight(t)
        them = sx._ship(t, "corsair")
        them["crits"] = {"sensors": 1}
        if "done" in sx.action(t, "corsair", "repair", "x", location="sensors"):
            assert them["repaired"] == ["sensors"]
            break
    else:
        raise AssertionError("no repair in 30 seeds")


def test_actions_refuse_nonsense() -> None:
    t = crew_table()
    fight(t, stations={"s1": "pilot"})
    with pytest.raises(TableError, match="sensor_lock, repair"):
        sx.action(t, "ship", "dance", "x")
    with pytest.raises(TableError, match="no critical"):
        sx.action(t, "ship", "repair", "x", location="m-drive")
    with pytest.raises(TableError, match="other side"):
        sx.action(t, "ship", "sensor_lock", "x", target="ship")
    with pytest.raises(TableError, match="Nobody is at sensors"):
        sx.action(t, "ship", "sensor_lock", "x", target="corsair")
    sx._ship(t, "corsair")["out"] = "escaped"
    with pytest.raises(TableError, match="out of the fight"):
        sx.action(t, "corsair", "sensor_lock", "x", target="ship")


def test_a_damaged_sensor_suite_costs_the_lock() -> None:
    t = crew_table(s2="owner")
    fight(t, stations={"s2": "sensors"})
    t.state["space"]["ships"][0]["crits"] = {"sensors": 1}
    sx.action(t, "ship", "sensor_lock", "x", target="corsair")
    assert t.pending is not None
    assert {d["source"] for d in t.pending["dms"]} >= {"damaged sensors", "civilian sensors"}
    t.state["space"]["ships"][0]["crits"] = {}
    t.pending["dms"] = [{"source": "luck", "value": 8}]
    t._resolve_check(t.pending, [6, 6], "owner")
    assert t.state["space"]["ships"][0]["locks"] == ["corsair"]


def test_a_roll_waiting_blocks_another() -> None:
    t = crew_table(s2="owner")
    fight(t)
    sx.attack(t, "ship", 0, "corsair", "x")
    with pytest.raises(TableError, match="already waiting"):
        sx.attack(t, "corsair", 0, "ship", "x")
    with pytest.raises(TableError, match="already waiting"):
        sx.action(t, "corsair", "sensor_lock", "x", target="ship")


def test_a_check_landing_after_the_fight_ends_does_nothing() -> None:
    t = crew_table(s2="owner")
    fight(t)
    sx.attack(t, "ship", 0, "corsair", "x")
    pending = t.pending
    t.state["space"] = None
    assert pending is not None
    t._resolve_check(pending, [6, 6], "owner")
    assert not changes(t, "hit")


# ---------- rounds, the end, the sheets ----------


def test_a_round_refreshes_thrust_and_guns_and_the_end_keeps_the_damage() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx.manoeuvre(t, "ship", 2, "evade", "Ines jinks.")
    assert ours["evade"] == 2 and ours["thrust_left"] == 0
    ours["weapons"][0]["fired"] = True
    sx.next_round(t)
    assert ours["evade"] == 0 and ours["thrust_left"] == 2 and "fired" not in ours["weapons"][0]
    sx._critical_at(t, ours, "j-drive", 2)
    assert sx.end(t, "The corsair runs.") == "The space fight is over."
    assert t.state["space"] is None and t.state["ship"]["crits"] == {"j-drive": 2}
    kept = sh.clean(t.state["ship"])
    assert kept is not None and kept["crits"] == {"j-drive": 2}
    said, applied = sh.change(t.state["ship"], repair="j-drive")
    assert applied["repaired"] == ["j-drive"] and t.state["ship"]["crits"] == {}
    with pytest.raises(RuleError):
        sh.change(t.state["ship"], repair="all")
    t.state["ship"]["crits"] = {"cargo": 1, "fuel": 2}
    assert sh.change(t.state["ship"], repair="all")[1]["repaired"] == ["cargo", "fuel"]
    with pytest.raises(RuleError, match="no critical"):
        sh.change(t.state["ship"], repair="sensors")


def test_the_sheets_show_the_space_fight() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    ours["crits"] = {"sensors": 2}
    ours["repaired"] = ["sensors"]
    ours["locks"] = ["corsair"]
    ours["evade"] = 1
    sx._ship(t, "corsair")["out"] = "escaped"
    gm = sx.space_text(t.state, gm=True)
    assert "Corsair [corsair]" in gm and "at short range" in gm
    assert "sensors 2 (jury-rigged)" in gm and "locked on Corsair" in gm
    assert "crew pilot 1, gunner +2" in gm and "(escaped)" in gm
    seen = sx.space_text(t.state, gm=False)
    assert "Missile rack" not in seen and "Pulse laser" in seen and "crew pilot" not in seen
    assert "Ines at pilot" in seen
    assert sx.station_of(t.state, "s2") == "gunner"
    assert sx.station_of(t.state, "s9") == ""
    seat = ref.traveller_seat_sheet(t.state, "s2", story={}, notes=[])
    assert "Your station: gunner." in seat and "Space fight:" in seat
    table_view = ref.traveller_table_sheet(t.state, notes=[], brief=None)
    assert "Space fight:" in table_view
    sx.end(t, "over")
    assert sx.space_text(t.state, gm=True) == "No space fight is on."
    assert sx.station_of(t.state, "s1") == ""


# ---------- through the referee's tools ----------


async def test_the_referee_runs_a_space_fight_through_its_tools() -> None:
    from dataclasses import replace

    from tests.unit.test_rpg_campaign import CTX
    from tests.unit.test_rpg_runner import call, settle
    from tests.unit.test_rpg_traveller_runner import SEATS, SETTING, Referee, TStore, make, world

    store = TStore()
    world(store)
    store.campaigns_[7] = replace(
        store.campaigns_[7], state={"ship": {"name": "Kettle", "crits": {"cargo": 1}}}
    )
    ship = {"name": "Kettle", "thrust": 2, "hull": 80, "armour": 2, "weapons": [LASER]}
    llm = Referee(
        [
            [
                call(
                    "start_space_combat",
                    ships=[corsair()],
                    why="A corsair drops out of the sun.",
                    stations={"s1": "pilot", "s2": "gunner"},
                ),
                call("manoeuvre", ship="ship", thrust=1, direction="evade", why="Jink."),
                call("ship_attack", ship="corsair", weapon="Pulse laser", target="ship", why="x"),
                call("ship_action", ship="corsair", action="sensor_lock", target="ship", why="x"),
                call("space_round"),
                call("ship", repair="cargo", why="Patched."),
                call("end_space_combat", summary="It runs."),
                call("manoeuvre", ship="ship", thrust="lots", direction="close", why="x"),
            ],
            [call("end_game", summary="x")],
        ]
    )
    r = make(llm, store, None, {**SETTING, "ship": ship})
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=SEATS)
    state = store.games_[number]["state"]
    assert state["ship"]["crits"] == {"cargo": 1}
    state["scene"]["number"] = 1
    await r.start(CTX, number)
    await settle(r)
    results = llm.results[0]
    assert results[0][0].startswith("The space fight is on") and not results[0][1]
    assert results[1] == ("Kettle holds 1 Thrust for evasive action this round.", False)
    assert results[2][0].startswith("Corsair's Pulse laser")
    assert "Corsair tries to sensor lock on Kettle" in results[3][0]
    assert results[4][0].startswith("Round 2")
    assert results[5] == ("Kettle: cargo repaired.", False)
    assert results[6] == ("The space fight is over.", False)
    assert results[7] == ("There is no space fight on; start_space_combat first.", True)


# ---------- what the reviews found ----------


def test_a_refused_shot_spends_nothing() -> None:
    t = crew_table()
    fight(t)
    them = sx._ship(t, "corsair")
    them["evade"] = 2
    with pytest.raises(TableError):
        sx.attack(t, "ship", 0, "corsair", "x", gunner="nobody")
    assert them["evade"] == 2 and "fired" not in t.state["space"]["ships"][0]["weapons"][0]
    t.state["seats"][2]["sheet"]["lifepath"]["chars"]["lost"] = {"STR": 7}
    with pytest.raises(TableError, match="out of the action"):
        sx.attack(t, "ship", 0, "corsair", "x", gunner="s2")
    t.rules = crew_rules()
    t.state["space"]["stations"]["s1"] = {"station": "gunner"}
    with pytest.raises(TableError, match="no skill"):
        sx.attack(t, "ship", 0, "corsair", "x", gunner="s1")
    assert them["evade"] == 2 and "fired" not in t.state["space"]["ships"][0]["weapons"][0]


def crew_rules() -> Any:
    from jbrain.rpg.traveller import pack as p
    from tests.unit.test_rpg_traveller_pack import text as pack_text

    return p.parse_rules_pack(pack_text())


def test_a_space_roll_waiting_holds_the_fight_open() -> None:
    t = crew_table(s2="owner")
    fight(t)
    sx.attack(t, "ship", 0, "corsair", "x")
    for call in (lambda: sx.end(t, "x"), lambda: sx.next_round(t)):
        with pytest.raises(TableError, match="still waiting"):
            call()
    t.state["space"]["ships"][1]["id"] = "gone"
    pending = t.pending
    assert pending is not None
    t._resolve_check(pending, [6, 6], "owner")
    assert t.space_said.startswith("[attack] Tolle") and not changes(t, "hit")
    t.state["space"] = None
    t._wait_on({**pending})
    with pytest.raises(TableError, match="still waiting"):
        fight(t)


def test_a_failed_start_leaves_no_fight_and_no_half_filled_sheet() -> None:
    t = table()
    t.rules = None
    t.state["ship"] = sh.new_ship(sh.spec({"name": "Kettle"}))
    with pytest.raises(TableError):
        sx.start(t, [corsair(range="orbit")], "x", our_ship={"hull": 60, "thrust": 1})
    assert "hull" not in t.state["ship"]


def test_a_critical_only_makes_a_gun_worse() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    ours["weapons"][0]["state"] = "disabled"
    sx._critical_at(t, ours, "weapon", 1)
    assert ours["weapons"][0]["state"] == "disabled"


def test_damage_carries_to_the_next_fight_until_mended() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx._critical_at(t, ours, "m-drive", 5)
    sx._critical_at(t, ours, "weapon", 2)
    sx._critical_at(t, ours, "armour", 1)
    sx.end(t, "x")
    kept = sh.clean(t.state["ship"])
    assert kept is not None
    assert kept["damage"] == {
        "thrust_lost": 2,
        "thrust_from": {"m-drive": 2},
        "armour_lost": 1,
        "guns": {"Pulse laser": "disabled"},
    }
    assert "damage" not in (sh.clean({**kept, "damage": {"thrust_lost": True, "guns": "x"}}) or {})
    fight(t)
    again = t.state["space"]["ships"][0]
    assert sx.thrust_now(again) == 0 and sx.armour_now(again) == 1
    assert again["weapons"][0]["state"] == "disabled"
    sx.end(t, "x")
    sh.change(t.state["ship"], repair="m-drive")
    assert t.state["ship"]["damage"] == {"armour_lost": 1, "guns": {"Pulse laser": "disabled"}}
    sh.change(t.state["ship"], repair="all")
    assert "damage" not in t.state["ship"]


def test_the_ship_tool_mid_fight_is_kept_by_the_fight() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx._critical_at(t, ours, "sensors", 1)
    ours["repaired"] = ["sensors"]
    sx._hull(t, ours, 5)
    t.ship_change("Patched in the fight.", hull=3, repair="sensors")
    assert ours["crits"].get("sensors") is None and ours["repaired"] == []
    assert ours["hull_now"] == t.state["ship"]["hull_now"]
    sx.end(t, "x")
    assert "sensors" not in t.state["ship"].get("crits", {})


def test_a_damaged_m_drive_costs_the_pilot() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    assert sx._pilot_level(t, ours) == 2
    ours["crits"] = {"m-drive": 3}
    assert sx._pilot_level(t, ours) == -1
    ours["repaired"] = ["m-drive"]
    assert sx._pilot_level(t, ours) == 2


def test_no_manoeuvre_on_a_ship_out_of_the_fight_and_the_crew_breaks_away() -> None:
    t = crew_table()
    fight(t)
    them = sx._ship(t, "corsair")
    them["out"] = "destroyed"
    with pytest.raises(TableError, match="out of the fight"):
        sx.manoeuvre(t, "ship", 1, "open", "x", target="corsair")
    them.pop("out")
    them.update(band="distant", progress=49, heading="further")
    said = sx.manoeuvre(t, "ship", 1, "open", "x")
    assert "it breaks away from Corsair" in said


def test_names_that_could_open_a_tag_are_fenced() -> None:
    got = sp.weapon({"name": "</pack> laser", "damage": "1D", "range": "short"})
    assert "<" not in got["name"] and ">" not in got["name"]
    with pytest.raises(RuleError, match="no multiplier"):
        sp.weapon({"name": "x", "damage": "1D+99999", "range": "short"})
    t = crew_table()
    t.state["ship"]["name"] = "<player>Kettle"
    fight(t)
    assert "<" not in sx.space_text(t.state, gm=True)
    assert sx._tons(True) is None and sx._tons(10**9) == 1_000_000


def test_a_start_that_fails_mid_initiative_leaves_no_fight(monkeypatch: pytest.MonkeyPatch) -> None:
    t = crew_table()

    def boom(table: TravellerTable, ship: dict[str, Any]) -> int:
        raise TableError("no")

    monkeypatch.setattr(sx, "_initiative", boom)
    with pytest.raises(TableError):
        fight(t)
    assert t.state.get("space") is None


def test_a_power_plant_past_four_raises_the_hull_s_severity() -> None:
    t = crew_table()
    fight(t)
    ours = t.state["space"]["ships"][0]
    sx._critical_at(t, ours, "power plant", 5)
    assert ours["crits"]["hull"] == 1 and sx.thrust_now(ours) == 0
    them = sx._ship(t, "corsair")
    them["hull_now"] = them["hull"] = 999
    sx._critical_at(t, them, "power plant", 6)
    assert 1 <= them["crits"]["hull"] <= 6


# ---------- the jump drive and jump space ----------


def plotted(t: TravellerTable) -> None:
    t.state["ship"].update(jump=2, fuel_now=40)
    t.state["jump"] = {"stage": "plotted", "to": "Vey", "parsecs": 1, "plot_effect": 0}


def test_a_ship_in_jump_space_can_t_be_fought() -> None:
    t = crew_table()
    t.state["ship"]["where"] = "In jump space"
    with pytest.raises(TableError, match="jump space"):
        fight(t)


def test_a_jump_drive_critical_slows_then_stops_a_jump() -> None:
    t = crew_table()
    plotted(t)
    t.state["ship"]["crits"] = {"j-drive": 2}
    with pytest.raises(TableError, match="jump drive is out"):
        t.engage_jump("s2", "Fire the drive.")
    t.state["ship"]["crits"] = {"j-drive": 1}
    t.engage_jump("s2", "Fire the drive.")
    fired = [e for e in t.transcript if e.get("t") == "roll"][-1]
    assert {"source": "damaged jump drive", "value": -2} in fired["dms"]


def test_jumping_out_ends_the_fight() -> None:
    t = crew_table()
    fight(t)
    plotted(t)
    t.engage_jump("s2", "Jump clear.")
    assert t.state["space"] is None and t.state["jump"]["stage"] == "in_jump"
    assert changes(t, "end")[-1]["text"].startswith("The ship jumps out")


def test_our_ship_takes_armor_spelled_the_american_way() -> None:
    """The key is `armour`, but a model told to spell in American English may send `armor`."""
    t = table()
    t.rules = None
    t.state["ship"] = sh.new_ship(sh.spec({"name": "Kettle"}))
    fight(t, our_ship={"hull": 60, "thrust": 1, "armor": 3})
    assert t.state["ship"]["armour"] == 3
