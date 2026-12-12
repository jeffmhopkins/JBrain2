"""Power in a space fight (Core p143-144, p160), the pilot's Aid Gunners (p156) and sand
against boarders (p160). Every ship and name is invented."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import space as sp
from jbrain.rpg.traveller import space_play as sx
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_traveller_space_missiles import (
    LASER,
    SAND,
    armed,
    changes,
    corsair,
    got,
    start,
)

BEAM = {"name": "Beam laser", "damage": "1D", "range": "medium"}


def ours(t: TravellerTable) -> dict[str, Any]:
    return t.state["space"]["ships"][0]


def powered(power: int, weapons: list[Any] | None = None) -> TravellerTable:
    t = armed(weapons=weapons if weapons is not None else [LASER, BEAM, SAND])
    t.state["ship"]["power"] = power
    return t


# ---------- the rules ----------


def test_power_draws() -> None:
    assert sp.basic_power(200) == 40 and sp.basic_power(99) == 20
    assert sp.drive_power(200, 2) == 40 and sp.thrust_power(200) == 20
    assert sp.thrust_power(5) == 1
    assert sp.weapon_power({"name": "Pulse laser"}) == 5
    assert sp.weapon_power({"name": "Particle Beam", "mount": "bay"}) == 8
    assert sp.weapon_power({"name": "Sandcaster"}) == 1
    assert sp.weapon_power({"name": "Missile rack", "mount": "fixed"}) == 0
    assert [sp.power_now(100, s) for s in range(6)] == [100, 90, 80, 30, 0, 0]
    assert sp.drive_power(6, 5) == 3 and sp.basic_power(6) == 2
    assert sp.power_now(100, 0, overloaded=True) == 110


# ---------- at the table ----------


def test_a_ship_with_no_power_figure_keeps_no_account() -> None:
    t = armed()
    start(t)
    assert sx.power_of(ours(t)) is None
    assert sx.jump_power(t) is None


def test_power_feeds_basic_then_weapons_then_thrust() -> None:
    # 200 tons: basic 40, two lasers 10, a sandcaster 1; 20 Power a point of Thrust.
    t = powered(75)
    sx.start(t, [corsair()], "A corsair closes.", stations={"s1": "pilot", "s2": "gunner"})
    assert sx.power_of(ours(t)) == {
        "have": 75, "basic": 40, "weapons": 11, "thrust": 1, "short": 0,
    }  # fmt: skip
    assert ours(t)["thrust_left"] == 1
    assert "Power for only Thrust 1" not in sx.next_round(t)
    assert "Power" in sx.space_text(t.state, gm=True)


def test_a_damaged_plant_leaves_weapons_short_until_some_go_offline() -> None:
    t = powered(60)
    t.state["space"] = None
    start(t)
    ship = ours(t)
    ship["crits"] = {"power plant": 2}
    with pytest.raises(TableError, match="short"):
        sx.attack(t, "ship", "pulse laser", "corsair", "x", gunner="s2")
    fight = t.state["space"]
    assert fight is not None
    fight["stations"]["s1"] = {"station": "engineer"}
    sx.action(t, "ship", "offline_system", "Shed load.", systems=["beam laser", "non-essentials"])
    assert changes(t, "offline")
    ship["going_offline"] = ["Beam laser", "non-essentials"]
    sx.next_round(t)
    assert ship["offline"] == ["Beam laser", "non-essentials"]
    budget = sx.power_of(ship)
    assert budget is not None and budget["basic"] == 20 and budget["short"] == 0
    with pytest.raises(TableError, match="offline"):
        sx.attack(t, "ship", "beam laser", "corsair", "x", gunner="s2")
    sx.attack(t, "ship", "pulse laser", "corsair", "x", gunner="s2")
    assert "come back online next round" in sx.action(
        t, "ship", "online", "Back.", systems="beam laser"
    )
    with pytest.raises(TableError, match="not offline"):
        sx.action(t, "ship", "online", "x", systems=["pulse laser"])
    sx.next_round(t)
    assert ship["offline"] == ["non-essentials"]
    assert "jury" not in sx.space_text(t.state, gm=True)


def test_an_offline_check_that_fails_changes_nothing() -> None:
    t = powered(75)
    start(t)
    ship = ours(t)
    assert "stay on" in sx._offlined(t, ship, ["Beam laser"], got(-1))
    assert "going_offline" not in ship
    with pytest.raises(TableError, match="systems is a list"):
        sx.action(t, "ship", "offline_system", "x", systems=[])
    with pytest.raises(TableError, match="no weapon"):
        sx.action(t, "ship", "offline_system", "x", systems=["railgun"])


def test_point_defense_needs_power_too() -> None:
    t = powered(75)
    start(t)
    ours(t)["crits"] = {"power plant": 4}
    sx.attack(t, "corsair", "missile", "ship", "Launch.")
    with pytest.raises(TableError, match="short"):
        sx.action(t, "ship", "point_defence", "x", target="m1", weapon="pulse laser")


def test_jumping_out_needs_the_drive_s_power() -> None:
    # 200 tons at Jump-2: basic 40, weapons 11 and the drive 40.
    t = powered(95)
    t.state["ship"]["jump"] = 2
    start(t)
    assert sx.jump_power(t) is None
    ours(t)["crits"] = {"power plant": 2}
    assert "needs 91 Power" in (sx.jump_power(t) or "")
    ours(t)["offline"] = ["non-essentials"]
    assert sx.jump_power(t) is None


def test_jumping_in_combat_takes_dm_2() -> None:
    t = powered(200)
    t.state["ship"].update(jump=2, fuel=80, fuel_now=80)
    start(t)
    assert [x.source for x in t._jump_in_combat()] == ["jumping in combat"]
    t.state["space"] = None
    assert t._jump_in_combat() == []


def test_the_referee_s_ship_power_and_an_overload() -> None:
    t = armed()
    start(t, power=30, tons=100)
    them = sx._ship(t, "corsair")
    assert them["power"] == 30 and them["thrust_left"] == 0
    them["powered"] = True
    budget = sx.power_of(them)
    assert budget is not None and budget["have"] == 33
    t.state["space"] = None
    with pytest.raises(TableError, match="power"):
        start(t, power=-1)


# ---------- the pilot's aid ----------


def test_the_pilot_aids_the_gunners() -> None:
    t = armed()
    start(t)
    sx.action(t, "ship", "aid_gunners", "Ines holds her steady.")
    roll = next(e for e in reversed(t.transcript) if e.get("skill") == "Pilot (spacecraft)")
    ship = ours(t)
    assert ship["thrust_left"] == 1 and ship["aid"]["round"] == 1
    with pytest.raises(TableError, match="already aiding"):
        sx.action(t, "ship", "aid", "again")
    assert "DM+2" in sx._aided(t, ship, got(6))
    sx.attack(t, "ship", "pulse laser", "corsair", "Fire.", gunner="s2")
    shot = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert {d["source"]: d["value"] for d in shot["dms"]}["pilot aiding"] == 2
    assert roll["seat"] == "s1"
    sx.next_round(t)
    assert sx._aid_dm(t, ship) is None
    ship["thrust_left"] = 0
    with pytest.raises(TableError, match="no Thrust left"):
        sx.action(t, "ship", "aid_gunners", "x")
    assert "gunners" in sx.action(t, "corsair", "aid_gunners", "Its pilot lines up.")


# ---------- sand against boarders ----------


def test_sand_tears_into_the_crew_s_boarders(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed(weapons=[LASER, SAND])
    start(t, range="adjacent", weapons=[LASER, SAND])
    sx.action(t, "ship", "board", "Over we go.", target="corsair", party=["s1"])
    b = t.state["space"]["boardings"][0]
    assert b["party"] == ["s1"] and b["round"] == 1
    monkeypatch.setattr(sx, "_engine_check", lambda *_a, **_k: got(1))
    said = sx.action(t, "corsair", "disperse_sand", "It sprays the lock.", target=b["id"])
    assert "Sand tears into the boarders: Ines" in said
    assert changes(t, "sand_boarders")[0]["hit"]
    assert any(e.get("why") == "sand thrown at the boarders" for e in t.transcript)
    with pytest.raises(TableError, match="own ship"):
        sx.action(t, "ship", "disperse_sand", "x", target=b["id"])


def test_sand_at_the_referee_s_boarders_is_theirs_to_apply() -> None:
    t = armed(weapons=[LASER, SAND])
    start(t, range="adjacent")
    t.state["space"]["stations"]["s2"] = {"station": "gunner", "weapon": 1}
    sx.action(t, "corsair", "board", "They come.", target="ship")
    b = t.state["space"]["boardings"][0]
    assert b["party"] == []
    sx.action(t, "ship", "sand", "Tolle sprays them.", target=b["id"])
    roll = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    if roll["effect"] >= 0:
        assert "each takes 8D" in t.space_said or "each takes 8D" in str(t.transcript[-1])
    assert "misses" in sx._sand_boarders(t, b, got(-1))
    assert "each takes 8D" in sx._sand_boarders(t, b, got(2))


def test_sand_meets_boarders_only_as_they_cross() -> None:
    t = armed(weapons=[LASER, SAND])
    start(t, range="adjacent")
    sx.action(t, "corsair", "board", "They come.", target="ship")
    b = t.state["space"]["boardings"][0]
    b["round"] = 0
    with pytest.raises(TableError, match="the round they launch"):
        sx.action(t, "ship", "sand", "x", target=b["id"], seat="s2")


def test_the_owner_s_sand_at_boarders_lands_later() -> None:
    t = armed(s2="owner", weapons=[LASER, SAND])
    start(t, range="adjacent")
    sx.action(t, "corsair", "board", "They come.", target="ship")
    sx.action(t, "ship", "sand", "Tolle.", target="b1", seat="s2")
    pending = t.pending
    assert pending is not None and pending["space"]["boarding"] == "b1"
    t._resolve_check(pending, [6, 6], "owner")
    assert "each takes 8D" in t.space_said


def test_power_notes_come_at_the_start_and_when_they_change() -> None:
    t = powered(75)
    said = sx.start(t, [corsair()], "x", stations={"s1": "pilot", "s2": "gunner"})
    assert "Kettle has Power for only Thrust 1." in said
    assert "Power" not in sx.next_round(t)
    ours(t)["crits"] = {"power plant": 4}
    assert "short for basic systems" in sx.next_round(t)


def test_an_offline_rack_or_sandcaster_can_t_be_used() -> None:
    t = armed(weapons=[LASER, SAND, {"name": "Missile rack", "damage": "4D", "range": "any"}])
    start(t, range="adjacent", weapons=[LASER, SAND])
    ours(t)["offline"] = ["Missile rack", "Sandcaster"]
    with pytest.raises(TableError, match="offline"):
        sx.attack(t, "ship", "missile rack", "corsair", "x", gunner="s2")
    with pytest.raises(TableError, match="offline"):
        sx.action(t, "ship", "disperse_sand", "x", seat="s2")
    them = sx._ship(t, "corsair")
    them["offline"] = ["Sandcaster"]
    sx.attack(t, "ship", "pulse laser", "corsair", "x", gunner="s2")
    assert not any(e.get("event") == "sand" for e in changes(t, "sand"))


def test_a_refused_boarding_keeps_the_counter_boarding_dm() -> None:
    t = armed()
    start(t, range="adjacent")
    fight = t.state["space"]
    assert fight is not None
    fight["counters"] = ["ship>corsair"]
    with pytest.raises(TableError):
        sx.action(t, "ship", "board", "x", target="corsair", party=["nobody"])
    assert fight["counters"] == ["ship>corsair"]
    sx.action(t, "ship", "board", "x", target="corsair", party="s1")
    assert fight["boardings"][0]["party"] == ["s1"]


def test_twin_weapons_can_t_be_named_apart_for_offline() -> None:
    t = armed(weapons=[LASER, LASER])
    start(t)
    fight = t.state["space"]
    assert fight is not None
    fight["stations"]["s1"] = {"station": "engineer"}
    with pytest.raises(TableError, match="told apart"):
        sx.action(t, "ship", "offline", "x", systems=["pulse laser"])
    assert "non-essential" not in str(sx.action(t, "ship", "offline", "x", systems="non-essential"))
