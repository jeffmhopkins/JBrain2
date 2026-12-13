"""The rest of space combat (Core p157-163): missile salvos in flight over several rounds,
point defense, sand, electronic warfare, reloading and boarding. Every ship and name is
invented."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import space as sp
from jbrain.rpg.traveller import space_play as sx
from jbrain.rpg.traveller.checks import DM, Check, Difficulty
from jbrain.rpg.traveller.checks import check as read_check
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_traveller_space_play import LASER, MISSILE, changes, corsair, crew_table

SAND = {"name": "Sandcaster", "damage": "Special", "range": "special"}
BEAM = {"name": "Beam laser", "damage": "1D", "range": "medium"}


def armed(s2: str = "persona", seed: int = 3, weapons: list[Any] | None = None) -> TravellerTable:
    t = crew_table(s2=s2, seed=seed)
    t.state["ship"]["weapons"] = [
        sp.weapon(w) for w in (weapons if weapons is not None else [LASER, MISSILE, SAND])
    ]
    return t


def start(t: TravellerTable, **ship: Any) -> None:
    sx.start(
        t,
        [corsair(**ship)],
        "A corsair closes.",
        stations={"s1": "pilot", "s2": "gunner"},
    )


def got(effect: int, *, target: int = 8) -> Check:
    """A check that lands at the Effect asked for."""
    need = target + effect - 2
    return read_check([1, 1], [DM("set", need)] if need else [], target)


def salvo(t: TravellerTable) -> dict[str, Any]:
    return t.state["space"]["salvos"][0]


# ---------- the rules ----------


def test_missile_flight_and_smart() -> None:
    assert [sp.flight(b) for b in sp.BANDS] == [0, 0, 0, 0, 1, 4, 10]
    assert not sp.keeps_smart(sp.Band.CLOSE) and sp.keeps_smart(sp.Band.SHORT)
    assert sp.smart_dm(None, 9) == 1 and sp.smart_dm(12, 9) == 3
    assert sp.smart_dm(7, 12) == 1 and sp.smart_dm(15, 2) == 6


def test_a_salvo_s_dms_and_its_damage() -> None:
    dms = {x.source: x.value for x in sp.salvo_dms(3, smart=2, distant=True)}
    assert dms == {"3 missiles": 3, "Smart": 2, "launched at Distant": -6}
    assert [x.source for x in sp.salvo_dms(1, smart=0, distant=False)] == ["1 missile"]
    with pytest.raises(RuleError, match="no missiles"):
        sp.salvo_dms(0, smart=1, distant=False)
    hit = sp.salvo_hit("4D", [3, 3, 3, 3], got(3), 2)
    assert hit.points == (12 - 2) * 3 and not hit.critical
    assert sp.salvo_hit("4D", [3, 3, 3, 3], got(0), 2).points == 10
    assert sp.salvo_hit("4D", [6, 6, 6, 6], got(6), 2).critical
    assert sp.salvo_hit("4D", [1, 1, 1, 1], got(6), 9).points == 0
    with pytest.raises(RuleError, match="missed"):
        sp.salvo_hit("4D", [3, 3, 3, 3], got(-1), 0)
    with pytest.raises(RuleError, match="never negative"):
        sp.salvo_hit("4D", [3, 3, 3, 3], got(1), -1)


def test_weapon_kinds_and_a_sandcaster_with_no_damage() -> None:
    sand = sp.weapon(SAND)
    assert sand == {
        "name": "Sandcaster",
        "damage": "",
        "range": "any",
        "mount": "turret",
        "kind": "sand",
    }
    assert sp.weapon_kind(sp.weapon(MISSILE)) == "missile"
    assert sp.weapon_kind({"name": "Torpedo"}) == "missile"
    assert sp.weapon_kind({"name": "Pulse laser"}) == "gun"
    assert sp.is_laser({"name": "Beam Laser"}) and not sp.is_laser(sand)
    rack = sp.weapon({"name": "Rack", "damage": "4D", "range": "long", "kind": "missile", "tl": 9})
    assert rack["range"] == "any" and rack["kind"] == "missile" and rack["tl"] == 9
    with pytest.raises(RuleError, match="kind"):
        sp.weapon({"name": "x", "damage": "1D", "range": "short", "kind": "plasma"})
    with pytest.raises(RuleError, match="tech level"):
        sp.weapon({"name": "x", "damage": "1D", "range": "short", "tl": 40})


@pytest.mark.parametrize(
    ("margin", "outcome", "hull", "again", "side"),
    [
        (-9, "routed", "", "", ""),
        (-5, "repelled", "", "", ""),
        (-2, "fighting", "2D", "1D", "defender"),
        (0, "fighting", "", "1D", ""),
        (2, "fighting", "2D", "1D", "attacker"),
        (5, "taking", "1D", "2D", ""),
        (7, "taken", "", "", ""),
    ],
)
def test_the_boarding_actions_table(
    margin: int, outcome: str, hull: str, again: str, side: str
) -> None:
    row = sp.boarding(margin)
    assert (row.outcome, row.hull_dice, row.again, row.dm_side) == (outcome, hull, again, side)


def test_boarding_edges() -> None:
    dms = sp.boarding_dms(["Armor", "weaponry", "skills", "numbers", "numbers", "no marines"])
    assert [(x.source, x.value) for x in dms] == [
        ("superior armor", 1),
        ("superior weaponry", 1),
        ("superior skills and tactics", 2),
        ("superior numbers", 1),
        ("no marines on duty", -2),
    ]
    assert sp.boarding_dms(["vastly superior numbers"])[0].value == 3
    with pytest.raises(RuleError, match="boarding edge"):
        sp.boarding_dms(["luck"])


# ---------- missiles at the table ----------


def test_a_close_salvo_strikes_in_the_same_step_and_racks_join_it() -> None:
    t = armed()
    start(t, weapons=[LASER, MISSILE, MISSILE])
    said = sx.attack(t, "corsair", "missile", "ship", "A rack fires.")
    assert "salvo_impact m1" in said and "striking now" in said
    sx.attack(t, "corsair", 2, "ship", "And the second.")
    v = salvo(t)
    assert v["missiles"] == 2 and v["rounds"] == 0 and v["smart"] == 1 and not v["distant"]
    them = sx._ship(t, "corsair")
    assert them["weapons"][1]["ammo"] == 11 and them["weapons"][1]["fired"]
    with pytest.raises(TableError, match="salvo_impact"):
        sx.next_round(t)
    sx.impact(t, "m1")
    assert t.state["space"]["salvos"] == []
    roll = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert {d["source"] for d in roll["dms"]} == {"2 missiles", "Smart"}
    assert changes(t, "impact") and changes(t, "launch")
    assert "Round 2" in sx.next_round(t)


def test_a_salvo_flies_for_rounds_and_a_ship_can_run_from_it() -> None:
    t = armed()
    start(t, range="long", tl=12)
    t.state["space"]["ships"][0]["tl"] = 10
    sx.attack(t, "corsair", "missile", "ship", "Launch.")
    v = salvo(t)
    assert v["rounds"] == 1 and v["smart"] == 2
    with pytest.raises(TableError, match="still 1 round"):
        sx.impact(t, "m1")
    # The crew opens to Very Long: the salvo needs the longer flight.
    sx._ship(t, "corsair").update(progress=9, heading="further")
    said = sx.manoeuvre(t, "ship", 1, "open", "Run.", target="corsair")
    assert sx._ship(t, "corsair")["band"] == "very long" and v["rounds"] == 4
    assert "Salvo" not in said
    said = sx.next_round(t)
    assert v["rounds"] == 3 and v["flown"] == 1
    sx.next_round(t)
    sx.next_round(t)
    said = sx.next_round(t)
    assert "striking now" in said and v["rounds"] == 0
    assert "m1" in sx.space_text(t.state, gm=True)


def test_a_salvo_that_can_t_catch_its_target_goes_inert() -> None:
    t = armed()
    start(t, range="very long")
    sx.attack(t, "ship", "missile", "corsair", "Launch.", gunner="s2")
    v = salvo(t)
    assert v["rounds"] == 4 and v["ship"] == "ship"
    v["flown"] = 4
    sx._ship(t, "corsair").update(progress=24, heading="further")
    said = sx.manoeuvre(t, "corsair", 1, "open", "It runs.")
    assert "fuel runs out" in said and t.state["space"]["salvos"] == []
    assert changes(t, "inert")


def test_a_salvo_launched_at_distant_or_close() -> None:
    t = armed()
    start(t, range="distant", tl=8)
    sx.attack(t, "ship", "missile", "corsair", "Long shot.", gunner="s2")
    v = salvo(t)
    assert v["rounds"] == 10 and v["distant"] and v["smart"] == 1
    sx._ship(t, "corsair")["band"] = "close"
    v["rounds"] = 0
    sx.impact(t, "m1")
    roll = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert {d["source"]: d["value"] for d in roll["dms"]}["launched at Distant"] == -6
    t2 = armed()
    start(t2, range="close")
    sx.attack(t2, "ship", "missile", "corsair", "Point blank.", gunner="s2")
    assert salvo(t2)["smart"] == 0


def test_a_salvo_at_a_ship_gone_goes_inert() -> None:
    t = armed()
    start(t, range="long")
    sx.attack(t, "ship", "missile", "corsair", "Launch.", gunner="s2")
    sx._ship(t, "corsair")["out"] = "destroyed"
    sx.next_round(t)
    assert t.state["space"]["salvos"] == [] and changes(t, "inert")
    start_again = armed()
    start(start_again)
    sx.attack(start_again, "ship", "missile", "corsair", "Launch.", gunner="s2")
    sx._ship(start_again, "corsair")["out"] = "escaped"
    assert "inert" in sx.impact(start_again, "m1")
    with pytest.raises(TableError, match="no missile salvo"):
        sx.impact(start_again, "m9")


def test_a_salvo_hit_uses_evasion_and_a_lock() -> None:
    for seed in range(60):
        t = armed(seed=seed)
        start(t)
        ours = t.state["space"]["ships"][0]
        ours["evade"] = 1
        sx._ship(t, "corsair")["locks"] = ["ship"]
        for _ in range(3):
            sx._ship(t, "corsair")["weapons"][1].pop("fired", None)
            sx.attack(t, "corsair", "missile", "ship", "Launch.")
        said = sx.impact(t, "m1")
        if "hits" in said:
            break
    else:
        raise AssertionError("no salvo hit in 60 seeds")
    roll = next(e for e in reversed(t.transcript) if e.get("roll") == "attack")
    assert roll["boon"] and {d["source"] for d in roll["dms"]} >= {"3 missiles", "target evading"}
    assert ours["evade"] == 0
    hit = changes(t, "impact")[-1]
    assert hit["points"] == max(0, sum(hit["dice"]) - 2) * max(1, hit["effect"])


def test_an_empty_rack_must_be_reloaded() -> None:
    t = armed()
    start(t)
    ours = t.state["space"]["ships"][0]
    ours["weapons"][1]["ammo"] = 0
    with pytest.raises(TableError, match="empty"):
        sx.attack(t, "ship", "missile", "corsair", "x", gunner="s2")
    said = sx.action(t, "ship", "reload", "Tolle reloads.", weapon="missile")
    assert "reloaded (12)" in said and ours["weapons"][1]["fired"]
    with pytest.raises(TableError, match="already been used"):
        sx.action(t, "ship", "reload", "again", weapon="missile")
    with pytest.raises(TableError, match="takes no reloading"):
        sx.action(t, "ship", "reload", "x", weapon="pulse laser")
    ours["weapons"][2]["ammo"] = 3
    assert "Sandcaster is reloaded (20)" in sx.action(t, "ship", "reload", "x")
    with pytest.raises(TableError, match="nothing to reload"):
        sx.action(t, "corsair", "reload", "x")
    t.state["space"]["ships"][0]["weapons"][1].pop("fired")
    t.state["seats"][2]["sheet"]["lifepath"]["skills"] = {"base": {}, "specialities": {}}
    with pytest.raises(TableError, match="no Gunner skill"):
        sx.action(t, "ship", "reload", "x", weapon="missile", seat="s2")
    assert changes(t, "reload")


def test_a_sandcaster_does_not_attack() -> None:
    t = armed()
    start(t)
    with pytest.raises(TableError, match="only defends"):
        sx.attack(t, "ship", "sandcaster", "corsair", "x", gunner="s2")


# ---------- countermeasures ----------


def test_point_defense_downs_missiles_by_its_effect() -> None:
    t = armed()
    start(t, weapons=[LASER, MISSILE])
    for _ in range(4):
        sx._ship(t, "corsair")["weapons"][1].pop("fired", None)
        sx.attack(t, "corsair", "missile", "ship", "Launch.")
    v = salvo(t)
    said = sx.action(t, "ship", "point_defense", "Tolle fires at the missiles.", target="m1")
    pd = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    assert pd["seat"] == "s2" and "Gunner (turret) 2" in {d["source"] for d in pd["dms"]}
    ours = t.state["space"]["ships"][0]
    assert ours["weapons"][0]["fired"]
    if pd["effect"] >= 0:
        assert v["missiles"] == max(0, 4 - pd["effect"]) or v not in t.state["space"]["salvos"]
    else:
        assert v["missiles"] == 4 and "misses" in said
    with pytest.raises(TableError, match="already been used"):
        sx.action(t, "ship", "point_defence", "again", target="m1", weapon="pulse laser")


def test_point_defense_waits_for_the_owner_and_lands() -> None:
    t = armed(s2="owner")
    start(t, weapons=[LASER, MISSILE])
    for _ in range(3):
        sx._ship(t, "corsair")["weapons"][1].pop("fired", None)
        sx.attack(t, "corsair", "missile", "ship", "Launch.")
    said = sx.action(t, "ship", "point_defence", "Tolle.", target="m1", weapon="pulse laser")
    assert "Wait for the roll" in said
    pending = t.pending
    assert pending is not None and pending["space"]["kind"] == "point_defence"
    with pytest.raises(TableError, match="still waiting"):
        sx.next_round(t)
    t._resolve_check(pending, [6, 6], "owner")
    assert t.state["space"]["salvos"] == [] or salvo(t)["missiles"] < 3
    assert "Point defense downs" in t.space_said


def test_point_defense_refuses_what_the_rules_forbid() -> None:
    t = armed()
    start(t, range="long")
    sx.attack(t, "corsair", "missile", "ship", "Launch.")
    with pytest.raises(TableError, match="too far"):
        sx.action(t, "ship", "point_defence", "x", target="m1")
    salvo(t)["rounds"] = 0
    with pytest.raises(TableError, match="turret-mounted laser"):
        sx.action(t, "ship", "point_defence", "x", target="m1", weapon="missile")
    with pytest.raises(TableError, match="own ship"):
        sx.action(t, "corsair", "point_defence", "x", target="m1")
    t2 = armed(weapons=[MISSILE])
    start(t2, range="short")
    sx.attack(t2, "corsair", "missile", "ship", "Launch.")
    with pytest.raises(TableError, match="no weapon for that"):
        sx.action(t2, "ship", "point_defence", "x", target="m1")


def test_the_referee_s_ship_defends_with_its_own_point_defense() -> None:
    t = armed()
    start(t)
    sx.attack(t, "ship", "missile", "corsair", "Launch.", gunner="s2")
    said = sx.action(t, "corsair", "point_defence", "Its laser tracks.", target="m1")
    assert "Point defense" in said or "Salvo" in said
    pd = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    assert pd["who"] == "Corsair" and pd["picked_by"] == "engine"
    assert changes(t, "point_defence")


def test_jamming_a_salvo_is_difficult_and_once_a_round() -> None:
    t = armed()
    start(t, range="long")
    t.state["space"]["stations"]["s1"] = {"station": "sensors"}
    sx.attack(t, "corsair", "missile", "ship", "Launch.")
    sx.action(t, "ship", "jam_missiles", "Ines jams.", target="m1")
    roll = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    assert roll["difficulty"] == "Difficult" and roll["seat"] == "s1"
    assert {d["source"] for d in roll["dms"]} >= {"civilian sensors"}
    if t.state["space"]["salvos"]:
        with pytest.raises(TableError, match="already been jammed"):
            sx.action(t, "ship", "jam_missiles", "again", target="m1")
    with pytest.raises(TableError, match="aimed at the operator"):
        sx.action(t, "corsair", "jam_missiles", "x", target="m1")


def test_jamming_removes_missiles() -> None:
    t = armed()
    start(t)
    v = {
        "id": "m7",
        "ship": "corsair",
        "target": "ship",
        "missiles": 2,
        "rounds": 1,
        "flown": 0,
    }
    t.state["space"]["salvos"].append(v)
    assert "astray" in sx._jammed(t, v, got(1))
    assert v["missiles"] == 1
    assert "gone" in sx._jammed(t, v, got(3))
    assert "doesn't take" in sx._jammed(t, {**v, "missiles": 1}, got(-1))


def test_the_referee_s_ship_puts_up_sand_against_a_crew_laser() -> None:
    for seed in range(40):
        t = armed(seed=seed)
        start(t, weapons=[LASER, SAND])
        sx.attack(t, "ship", "pulse laser", "corsair", "Tolle fires.", gunner="s2")
        sand = changes(t, "sand")
        if sand and sand[0]["armour"] and changes(t, "hit"):
            break
    else:
        raise AssertionError("no sanded hit in 40 seeds")
    caster = sx._ship(t, "corsair")["weapons"][1]
    assert caster["ammo"] == 19 and caster["fired"]
    hit = changes(t, "hit")[0]
    assert hit["sand"] == sand[0]["armour"] and hit["armour"] == 1 + sand[0]["armour"]


def test_crew_sand_meets_the_next_laser_from_that_ship() -> None:
    t = armed()
    start(t)
    ours = t.state["space"]["ships"][0]
    ours["sand"] = {"against": "corsair", "armour": 50}
    for _ in range(30):
        sx._ship(t, "corsair")["weapons"][0].pop("fired", None)
        said = sx.attack(t, "corsair", "pulse laser", "ship", "It fires.")
        if "hits" in said:
            break
    assert ours["sand"] is None
    sx.next_round(t)
    assert ours["sand"] is None


def test_crew_put_up_sand_by_a_check() -> None:
    t = armed()
    start(t)
    said = sx.action(t, "ship", "disperse_sand", "Tolle throws sand.", target="corsair")
    ours = t.state["space"]["ships"][0]
    assert ours["weapons"][2]["ammo"] == 19
    roll = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    if roll["effect"] >= 0:
        assert ours["sand"]["against"] == "corsair" and "Sand adds" in said
    else:
        assert not ours.get("sand")
    with pytest.raises(TableError, match="already been used"):
        sx.action(t, "ship", "sand", "again")
    ours["weapons"][2].pop("fired")
    ours["weapons"][2]["ammo"] = 0
    with pytest.raises(TableError, match="out of sand"):
        sx.action(t, "ship", "sand", "again")
    with pytest.raises(TableError, match="other side"):
        sx.action(t, "ship", "sand", "x", target="ship")
    with pytest.raises(TableError, match="not a sandcaster"):
        sx.action(t, "ship", "sand", "x", weapon="pulse laser")


def test_crew_sand_by_the_owner_lands_later() -> None:
    t = armed(s2="owner")
    start(t)
    sx.action(t, "ship", "disperse_sand", "Tolle.", seat="s2")
    pending = t.pending
    assert pending is not None and pending["space"]["kind"] == "sand"
    t._resolve_check(pending, [6, 6], "owner")
    assert t.state["space"]["ships"][0]["sand"]["against"] == ""


# ---------- electronic warfare ----------


def test_breaking_a_lock_is_opposed() -> None:
    t = armed()
    start(t)
    t.state["space"]["stations"]["s1"] = {"station": "sensors"}
    them = sx._ship(t, "corsair")
    with pytest.raises(TableError, match="holds no sensor lock"):
        sx.action(t, "ship", "break_lock", "x", target="corsair")
    them["locks"] = ["ship"]
    said = sx.action(t, "ship", "break_lock", "Ines spoofs it.", target="corsair")
    out = changes(t, "break_lock")[0]
    assert ("breaks the lock" in said) == out["won"] == ("ship" not in them["locks"])
    resist = next(e for e in reversed(t.transcript) if e.get("skill") == "resist break lock")
    assert resist["who"] == "Corsair"


def test_the_referee_s_ship_breaks_the_crew_s_lock_against_their_operator() -> None:
    t = armed()
    start(t)
    t.state["space"]["ships"][0]["locks"] = ["corsair"]
    sx.action(t, "corsair", "break_lock", "It spoofs.", target="ship")
    assert changes(t, "break_lock")
    # Nobody at sensors: the crew answers unskilled.
    defend = next(e for e in reversed(t.transcript) if e.get("why") == "resisting break lock")
    assert defend["seat"] == "gm"
    t.state["space"]["stations"]["s1"] = {"station": "sensors"}
    t.state["space"]["ships"][0]["locks"] = ["corsair"]
    sx.action(t, "corsair", "break_lock", "Again.", target="ship")
    defend = next(e for e in reversed(t.transcript) if e.get("why") == "resisting break lock")
    assert defend["seat"] == "s1"


def test_jamming_comms() -> None:
    t = armed(s2="owner")
    start(t)
    t.state["space"]["stations"]["s2"] = {"station": "sensors"}
    said = sx.action(t, "ship", "jam_comms", "Tolle floods the band.", target="corsair")
    assert "Wait for the roll" in said
    pending = t.pending
    assert pending is not None and pending["space"]["kind"] == "jam_comms"
    t._resolve_check(pending, [6, 6], "owner")
    them = sx._ship(t, "corsair")
    assert changes(t, "jam_comms")[0]["won"] == bool(them.get("jammed"))
    them["jammed"] = True
    assert "comms jammed" in sx.space_text(t.state, gm=True)
    with pytest.raises(TableError, match="other side"):
        sx.action(t, "ship", "jam_comms", "x", target="ship")


def test_a_tie_leaves_things_as_they_were(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t)
    them = sx._ship(t, "corsair")
    them["locks"] = ["ship"]
    monkeypatch.setattr(sx, "_defend", lambda *_: got(1))
    assert "it fails" in sx._contest(t, t.state["space"]["ships"][0], them, "break_lock", got(1))
    assert them["locks"] == ["ship"]
    assert "breaks the lock" in sx._contest(
        t, t.state["space"]["ships"][0], them, "break_lock", got(2)
    )
    assert them["locks"] == []


# ---------- boarding ----------


def boarding_at(t: TravellerTable, row: sp.Boarded, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(sx.sp, "boarding", lambda _m: row)
    b = t.state["space"]["boardings"][0]
    b["rounds"] = 1
    return sx.next_round(t)


def test_boarding_needs_adjacent_range_and_takes_2d_rounds() -> None:
    t = armed()
    start(t)
    with pytest.raises(TableError, match="Adjacent"):
        sx.action(t, "ship", "board", "Over we go.", target="corsair")
    sx._ship(t, "corsair")["band"] = "adjacent"
    with pytest.raises(TableError, match="Only the defender"):
        sx.action(t, "ship", "board", "x", target="corsair", edges={"attacker": ["no marines"]})
    with pytest.raises(TableError, match="short list"):
        sx.action(t, "ship", "board", "x", target="corsair", edges={"attacker": "armour"})
    said = sx.action(
        t,
        "ship",
        "boarding",
        "Over we go.",
        target="corsair",
        edges={"attacker": ["tactics"], "defender": ["armour", "no marines"]},
    )
    b = t.state["space"]["boardings"][0]
    assert f"decided in {b['rounds']} rounds" in said and 2 <= b["rounds"] <= 12
    assert b["edges"] == {
        "attacker": ["superior skills and tactics"],
        "defender": ["superior armor", "no marines on duty"],
    }
    with pytest.raises(TableError, match="already boarding"):
        sx.action(t, "ship", "board", "x", target="corsair")
    with pytest.raises(TableError, match="other side"):
        sx.action(t, "ship", "board", "x", target="ship")
    assert "Boarding [b1]" in sx.space_text(t.state, gm=False)
    before = b["rounds"]
    if before > 1:
        sx.next_round(t)
        assert b["rounds"] == before - 1


def test_a_boarding_storms_the_ship(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="adjacent")
    sx.action(t, "ship", "board", "Go.", target="corsair")
    said = boarding_at(t, sp.boarding(9), monkeypatch)
    them = sx._ship(t, "corsair")
    assert them["out"] == "captured" and "in Kettle's hands" in said
    assert t.state["space"]["boardings"] == []
    assert changes(t, "captured") and changes(t, "boarding")[0]["outcome"] == "taken"
    rolls = [e for e in t.transcript if e.get("skill") == "boarding action"]
    assert [r["who"] for r in rolls] == ["Kettle", "Corsair"]


def test_a_boarding_wins_through_then_pacifies(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="adjacent")
    sx.action(t, "corsair", "board", "They come.", target="ship")
    said = boarding_at(t, sp.boarding(5), monkeypatch)
    b = t.state["space"]["boardings"][0]
    assert b["stage"] == "pacify" and "Pacified in" in said
    ours = t.state["space"]["ships"][0]
    assert ours["hull_now"] < 80
    b["rounds"] = 1
    said = sx.next_round(t)
    assert ours["out"] == "taken" and "hold the crew's ship" in said


def test_fighting_goes_on_with_the_edge(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="adjacent")
    sx.action(t, "ship", "board", "Go.", target="corsair")
    said = boarding_at(t, sp.boarding(-2), monkeypatch)
    b = t.state["space"]["boardings"][0]
    assert b["dm"] == {"attacker": 0, "defender": 2} and "Decided again" in said
    assert sx._ship(t, "corsair")["hull_now"] < 40
    assert {x.source: x.value for x in sx._edges(b, "defender")} == {"pressing the fight": 2}


def test_a_rout_lets_the_defenders_board_back(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, range="adjacent")
    sx.action(t, "corsair", "board", "They come.", target="ship")
    t.state["space"]["docked"] = ["corsair|ship"]
    boarding_at(t, sp.boarding(-8), monkeypatch)
    assert t.state["space"]["boardings"] == []
    assert t.state["space"]["counters"] == ["ship>corsair"]
    sx.action(t, "ship", "board", "Counter-attack.", target="corsair")
    assert t.state["space"]["boardings"][0]["dm"]["attacker"] == sp.COUNTER_BOARDING_DM
    assert t.state["space"]["counters"] == []


def test_a_repelled_boarding_ends_and_one_with_a_side_gone_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t = armed()
    start(t, range="adjacent")
    sx.action(t, "corsair", "board", "They come.", target="ship")
    boarding_at(t, sp.boarding(-5), monkeypatch)
    assert t.state["space"]["boardings"] == []
    sx.action(t, "corsair", "board", "Again.", target="ship")
    sx._ship(t, "corsair")["out"] = "destroyed"
    sx.next_round(t)
    assert t.state["space"]["boardings"] == []


def test_a_bad_action_name_is_refused() -> None:
    t = armed()
    start(t)
    with pytest.raises(TableError, match="point_defence"):
        sx.action(t, "ship", "teleport", "x")


def test_the_fight_text_shows_ammo_sand_and_salvos() -> None:
    t = armed()
    start(t, range="long", tl=11)
    t.state["space"]["ships"][0]["sand"] = {"against": "", "armour": 4}
    sx.attack(t, "corsair", "missile", "ship", "Launch.")
    seen = sx.space_text(t.state, gm=True)
    assert "Missile rack 4D any (11 left) used" in seen
    assert "Sandcaster sand any (20 left)" in seen
    assert "sand up (+4 armor" in seen and "TL11" in seen
    assert "Missile salvo [m1]: 1 from Corsair at Kettle, 1 round(s) out" in seen
    assert Difficulty.DIFFICULT == sp.JAM_MISSILES


# ---------- review follow-ups ----------


def test_a_fight_saved_before_magazines_reads_them_full() -> None:
    t = armed()
    start(t)
    rack = t.state["space"]["ships"][0]["weapons"][1]
    rack.pop("ammo")
    sx.attack(t, "ship", "missile", "corsair", "Launch.", gunner="s2")
    assert rack["ammo"] == 11
    assert sx.impact(t, "M1")


def test_racks_of_different_smart_fly_as_separate_salvos() -> None:
    t = armed()
    start(t, weapons=[LASER, MISSILE, {**MISSILE, "name": "Smart missile rack", "tl": 12}])
    t.state["space"]["ships"][0]["tl"] = 8
    sx.attack(t, "corsair", "missile rack", "ship", "One.")
    sx.attack(t, "corsair", "smart missile rack", "ship", "Two.")
    assert [v["smart"] for v in t.state["space"]["salvos"]] == [1, 4]


def test_a_ship_that_escapes_keeps_its_missiles_flying() -> None:
    t = armed()
    start(t, range="very long")
    sx.attack(t, "corsair", "missile", "ship", "Parting shot.")
    sx.attack(t, "ship", "missile", "corsair", "Reply.", gunner="s2")
    sx._ship(t, "corsair").update(progress=49, band="distant", heading="further")
    sx.manoeuvre(t, "corsair", 1, "open", "It runs.")
    # A pursuer may still hold it this round (p156): the reply goes inert as the round ends.
    assert [v["target"] for v in t.state["space"]["salvos"]] == ["ship", "corsair"]
    sx.next_round(t)
    assert [v["target"] for v in t.state["space"]["salvos"]] == ["ship"]


def test_a_refused_shot_puts_the_target_s_sand_back(monkeypatch: pytest.MonkeyPatch) -> None:
    t = armed()
    start(t, weapons=[LASER, SAND])
    caster = sx._ship(t, "corsair")["weapons"][1]

    def refuse(*_a: Any, **_k: Any) -> str:
        raise TableError("no")

    monkeypatch.setattr(t, "call_for_check", refuse)
    with pytest.raises(TableError):
        sx.attack(t, "ship", "pulse laser", "corsair", "x", gunner="s2")
    assert caster["ammo"] == 20 and "fired" not in caster


def test_a_crew_member_out_of_the_action_cannot_reload() -> None:
    t = armed()
    start(t)
    t.state["space"]["ships"][0]["weapons"][1]["ammo"] = 0
    t.state["seats"][2]["sheet"]["dead"] = True
    with pytest.raises(TableError, match="out of the action"):
        sx.action(t, "ship", "reload", "x", weapon="missile", seat="s2")


def test_a_name_with_sand_inside_a_word_is_a_gun() -> None:
    assert sp.weapon_kind({"name": "Thousand-ton gun"}) == "gun"
