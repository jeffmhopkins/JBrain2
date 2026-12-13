"""Close-in space combat (Core p156, p160-163): dogfights, docking, the engineer's overloads
and the captain's Leadership. Every ship and name is invented."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import space as sp
from jbrain.rpg.traveller import space_play as sx
from jbrain.rpg.traveller.checks import DM
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_traveller_space_missiles import armed, changes, got, start

FIXED = {"name": "Nose laser", "damage": "1D", "range": "short", "mount": "fixed"}


def ours(t: TravellerTable) -> dict[str, Any]:
    return t.state["space"]["ships"][0]


# ---------- the rules ----------


@pytest.mark.parametrize(
    ("tons", "want"),
    [(None, {}), (40, {}), (60, {"60 tons": -1}), (100, {"100 tons": -2}), (400, {"400 tons": -5})],
)
def test_dogfight_tonnage(tons: int | None, want: dict[str, int]) -> None:
    assert {x.source: x.value for x in sp.dogfight_dms(tons)} == want


def test_dogfight_other_dms_and_overloads() -> None:
    dms = {x.source: x.value for x in sp.dogfight_dms(20, others=2, thrust=3, lead=4)}
    assert dms == {"more enemies in the dogfight": -2, "Thrust into the dogfight": 3,
                   "won the last round": 4}  # fmt: skip
    assert sp.big_ship(100) and not sp.big_ship(99) and not sp.big_ship(None)
    assert sp.overload_dm(0) is None and sp.overload_dm(2) == DM("overloaded before", -4)
    assert sp.weapon(FIXED)["mount"] == "fixed" and sp.gunner_skill("fixed") == "gunner (turret)"


def test_a_capital_ship_is_more_than_5000_tons() -> None:
    """p142, p226: small craft under 100 tons, capital ships more than 5,000."""
    assert sp.pilot_skill(99) == "pilot (small craft)"
    assert sp.pilot_skill(100) == sp.pilot_skill(5000) == "pilot (spacecraft)"
    assert sp.pilot_skill(5001) == "pilot (capital ships)"


# ---------- dogfights ----------


def test_a_dogfight_needs_close_range() -> None:
    t = armed()
    start(t)
    with pytest.raises(TableError, match="dogfights are in Close"):
        sx.action(t, "ship", "dogfight", "x", target="corsair")
    sx._ship(t, "corsair")["band"] = "close"
    with pytest.raises(TableError, match="other side"):
        sx.action(t, "ship", "dogfight", "x", target="ship")
    with pytest.raises(TableError, match="only 2 Thrust"):
        sx.action(t, "ship", "dogfight", "x", target="corsair", thrust=5)


def test_a_dogfight_is_won_and_moves_the_attacks(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="close", tons=40)
    monkeypatch.setattr(sx, "_npc_pilot", lambda *_a, **_k: got(-3))
    said = sx.action(t, "ship", "dogfight", "Ines cuts inside.", target="corsair", thrust=2)
    assert "Kettle wins the dogfight" in said
    roll = next(e for e in reversed(t.transcript) if e.get("why", "").startswith("dogfight"))
    dms = {d["source"]: d["value"] for d in roll["dms"]}
    assert dms["200 tons"] == -3 and dms["Thrust into the dogfight"] == 2
    assert ours(t)["thrust_left"] == 0 and sx._ship(t, "corsair")["thrust_left"] == 0
    with pytest.raises(TableError, match="already dogfought"):
        sx.action(t, "ship", "dogfight", "x", target="corsair")
    sx.attack(t, "ship", "pulse laser", "corsair", "Fire.", gunner="s2")
    shot = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    sources = {d["source"]: d["value"] for d in shot["dms"]}
    assert sources["won the dogfight"] == 2 and sources["too big to dogfight"] == -6
    sx.attack(t, "corsair", "pulse laser", "ship", "Back.")
    shot = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert {d["source"]: d["value"] for d in shot["dms"]}["lost the dogfight"] == -2
    assert changes(t, "dogfight")[0]["winner"] == "ship"
    # The next round's dogfight carries the winner's margin.
    sx.next_round(t)
    record = t.state["space"]["dogfights"][0]
    sx.action(t, "corsair", "dogfight", "It turns.", target="ship")
    roll = next(e for e in reversed(t.transcript) if e.get("why", "").startswith("dogfight"))
    assert {d["source"]: d["value"] for d in roll["dms"]}["won the last round"] == record["margin"]


def test_a_draw_keeps_fixed_mounts_off() -> None:
    t = armed(weapons=[FIXED, sp.weapon({"name": "Pulse laser", "damage": "2D", "range": "short"})])
    start(t, range="adjacent")
    t.state["space"]["dogfights"] = [
        {"pair": "corsair|ship", "round": 1, "winner": "", "margin": 0}
    ]
    with pytest.raises(TableError, match="fixed mount"):
        sx.attack(t, "ship", "nose laser", "corsair", "x", gunner="s2")
    sx.attack(t, "ship", "pulse laser", "corsair", "x", gunner="s2")
    shot = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert {d["source"] for d in shot["dms"]} >= {"too big to dogfight"}


def test_a_dogfight_by_the_owner_lands_later() -> None:
    t = armed()
    t.state["seats"][1]["kind"] = "owner"
    start(t, range="close")
    said = sx.action(t, "ship", "dogfight", "x", target="corsair")
    assert "Wait for the roll" in said
    pending = t.pending
    assert pending is not None and pending["space"]["kind"] == "dogfight"
    t._resolve_check(pending, [6, 6], "owner")
    assert changes(t, "dogfight")


def test_a_refused_dogfight_gives_the_thrust_back() -> None:
    t = armed()
    start(t, range="close")
    t.state["space"]["stations"] = {}
    with pytest.raises(TableError, match="Nobody is at the helm"):
        sx.action(t, "ship", "dogfight", "x", target="corsair", thrust=1)
    assert ours(t)["thrust_left"] == 2 and sx._ship(t, "corsair")["thrust_left"] == 3


# ---------- docking ----------


def test_docking_an_unwilling_ship(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t)
    with pytest.raises(TableError, match="Adjacent"):
        sx.action(t, "ship", "dock", "x", target="corsair")
    sx._ship(t, "corsair")["band"] = "adjacent"
    monkeypatch.setattr(sx, "_npc_pilot", lambda *_a, **_k: got(-9))
    for _ in range(30):
        ours(t)["thrust_left"] = 2
        said = sx.action(t, "ship", "dock", "Ines matches its spin.", target="corsair")
        if "docked" in said:
            break
    roll = next(e for e in reversed(t.transcript) if e.get("why", "").startswith("dock with"))
    assert roll["bane"]
    assert t.state["space"]["docked"] == ["corsair|ship"]
    with pytest.raises(TableError, match="already docked"):
        sx.action(t, "ship", "dock", "x", target="corsair")
    sx.manoeuvre(t, "ship", 1, "open", "Break off.", target="corsair")
    assert t.state["space"]["docked"] == [] and changes(t, "undock")
    ours(t)["thrust_left"] = 0
    sx._ship(t, "corsair")["band"] = "adjacent"
    with pytest.raises(TableError, match="no Thrust left"):
        sx.action(t, "ship", "dock", "x", target="corsair")


def test_a_willing_dock_and_the_referee_s_ship_docking(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="adjacent")
    monkeypatch.setattr(sx, "_npc_pilot", lambda *_a, **_k: got(2))
    said = sx.action(t, "corsair", "dock", "It hails, then docks.", target="ship", willing=True)
    assert "docked" in said and sx._ship(t, "corsair")["thrust_left"] == 2
    t.state["space"]["docked"] = []
    sx._ship(t, "corsair")["thrust_left"] = 3
    sx.action(t, "corsair", "dock", "It grapples.", target="ship")
    roll = next(e for e in reversed(t.transcript) if "keep clear" in e.get("why", ""))
    assert roll["seat"] == "s1" and not roll["bane"]
    t.state["space"]["docked"] = []
    sx.action(t, "ship", "dock", "Friendly.", target="corsair", willing=True)
    assert changes(t, "dock")


def test_docking_is_a_routine_pilot_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """p143: docking is Routine (6+); p156's combat docking names no other difficulty."""
    t = armed()
    start(t, range="adjacent")
    asked: list[Any] = []

    def npc(*_a: Any, **k: Any) -> Any:
        asked.append(k.get("target"))
        return got(2)

    monkeypatch.setattr(sx, "_npc_pilot", npc)
    sx.action(t, "corsair", "dock", "It hails, then docks.", target="ship", willing=True)
    assert asked == [sp.DOCK] and sp.DOCK.value == 6
    t.state["space"]["docked"] = []
    sx.action(t, "ship", "dock", "Friendly.", target="corsair", willing=True)
    roll = next(e for e in reversed(t.transcript) if "dock with" in e.get("why", ""))
    assert roll["difficulty"] == "Routine" and roll["target"] == 6


# ---------- the engineer and the captain ----------


def test_overloading_the_drive(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t)
    t.state["space"]["stations"]["s2"] = {"station": "engineer"}
    sx.action(t, "ship", "overload_drive", "Tolle pushes it.")
    roll = next(e for e in reversed(t.transcript) if e.get("skill") == "Engineer (m drive)")
    assert roll["difficulty"] == "Difficult"
    assert ours(t)["overloads"] == {"m-drive": 1}
    sx.action(t, "ship", "overload_drive", "Again.")
    roll = next(e for e in reversed(t.transcript) if e.get("skill") == "Engineer (m drive)")
    assert {d["source"]: d["value"] for d in roll["dms"]}["overloaded before"] == -2
    ship = ours(t)
    assert "Thrust +1" in sx._overloaded(t, ship, "m-drive", got(1))
    sx.next_round(t)
    assert ship["thrust_left"] == 3
    sx.next_round(t)
    assert ship["thrust_left"] == 2
    assert "doesn't take" in sx._overloaded(t, ship, "m-drive", got(-2))
    said = sx._overloaded(t, ship, "m-drive", got(-6))
    assert "fails badly" in said and ship["crits"]["m-drive"] == 1


def test_overloading_the_plant_and_a_referee_ship_s_engineer() -> None:
    t = armed()
    start(t)
    ship = sx._ship(t, "corsair")
    sx.action(t, "corsair", "overload_power", "Its engineer redlines it.")
    assert ship["overloads"] == {"power plant": 1}
    assert "10% more power" in sx._overloaded(t, ship, "power plant", got(0))
    sx.next_round(t)
    assert ship["powered"]
    t.state["space"]["stations"] = {}
    with pytest.raises(TableError, match="Nobody is at engineer"):
        sx.action(t, "ship", "overload_drive", "x")
    assert "overloads" not in ours(t) or ours(t)["overloads"] is None


def test_leadership_moves_the_next_round_s_initiative() -> None:
    t = armed()
    start(t)
    t.state["space"]["stations"]["s1"] = {"station": "captain"}
    sx.action(t, "ship", "leadership", "Ines steadies them.")
    roll = next(e for e in reversed(t.transcript) if e.get("skill") == "Leadership")
    assert roll["seat"] == "s1"
    ship = ours(t)
    sx._led(t, ship, got(20))
    said = sx.next_round(t)
    assert ship["initiative_dm"] == 20 and t.state["space"]["order"][0] == "ship"
    assert "New order" in said or t.state["space"]["order"][0] == "ship"
    sx.next_round(t)
    assert ship["initiative_dm"] == 0
    assert "initiative" in sx.action(t, "corsair", "improve_initiative", "Its captain shouts.")


def test_review_follow_ups(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="close")
    sx.attack(t, "ship", "pulse laser", "corsair", "x", gunner="s2")
    with pytest.raises(TableError, match="before either ship fires"):
        sx.action(t, "ship", "dogfight", "x", target="corsair")
    t.state["space"]["stations"]["s1"] = {"station": "captain"}
    sx.action(t, "ship", "leadership", "Rally.")
    with pytest.raises(TableError, match="already rallied"):
        sx.action(t, "ship", "leadership", "Again.")
    ship = ours(t)
    ship.update(boost=1, powered=True, initiative_dm=2)
    t.state["space"]["docked"] = ["corsair|ship"]
    t.state["space"]["dogfights"] = [{"pair": "corsair|ship", "round": 1, "winner": "corsair",
                                      "margin": 2}]  # fmt: skip
    seen = sx.space_text(t.state, gm=True)
    assert "initiative +2 this round" in seen and "Thrust +1 next round" in seen
    assert "+10% power" in seen and "docked with Corsair" in seen
    assert "lost its dogfight with Corsair" in seen and "won its dogfight with Kettle" in seen
    sx._ship(t, "corsair")["out"] = "destroyed"
    sx.next_round(t)
    assert t.state["space"]["docked"] == []


def test_the_referee_s_dms_go_on_its_own_pilot(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="close")
    seen: list[Any] = []
    monkeypatch.setattr(sx, "_npc_pilot", lambda *a, **_k: (seen.append(a[3]), got(0))[1])
    sx.action(t, "corsair", "dogfight", "It turns.", target="ship",
              dms=[{"source": "ace", "value": 2}])  # fmt: skip
    assert ["ace", 2] in seen[-1]
    roll = next(e for e in reversed(t.transcript) if e.get("why", "").startswith("dogfight"))
    assert "ace" not in {d["source"] for d in roll["dms"]}
