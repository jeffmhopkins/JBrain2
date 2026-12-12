"""Travel (TRAVELLER_PLAN.md §5, T5): the jump's two checks, its fuel and its week, the
misjump the referee resolves from the book, and in-system transit times. Ship and crew are
invented (plan §1)."""

from __future__ import annotations

import math
from typing import Any

import pytest

from jbrain.rpg.engine import HiddenRoll, RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import checks, travel
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller import referee as ref
from jbrain.rpg.traveller.checks import DM
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import last, table

SHIP = {"name": "Kettle", "tons": 200, "jump": 2, "thrust": 1, "fuel": 41, "fuel_now": 41}


def crew(**ship: Any) -> TravellerTable:
    t = table()
    skills = [
        *GOOD["skills"],
        {"id": "astrogation", "name": "Astrogation", "summary": "Plots.", "pages": "1"},
        {
            "id": "engineer",
            "name": "Engineer",
            "summary": "Drives.",
            "pages": "2",
            "specialities": [{"id": "j", "name": "J-drive"}],
        },
    ]
    t.rules = p.parse_rules_pack(pack_text(skills=skills))
    t.state["ship"] = {**SHIP, "account": 0, "where": "Docked", **ship}
    return t


# ---------- the rules ----------


def test_fuel_is_a_tenth_of_the_hull_per_parsec_rounded_up() -> None:
    assert travel.jump_fuel(200, 1) == 20
    assert travel.jump_fuel(200, 2) == 40
    assert travel.jump_fuel(105, 1) == 11
    with pytest.raises(RuleError):
        travel.jump_fuel(0, 1)


def test_a_jump_lasts_148_plus_6d_hours() -> None:
    assert travel.jump_hours([1] * 6) == 154
    assert travel.jump_hours([6] * 6) == 184
    with pytest.raises(RuleError):
        travel.jump_hours([3, 3])


def test_the_engineer_carries_the_plot_and_the_hazards() -> None:
    assert travel.plot_dms(3) == [DM("jump-3", -3)]
    got = travel.engage_dms(2, inside_limit=True, unrefined=True, overdue_months=2)
    assert [x.value for x in got] == [1, -4, -2, -2]
    assert travel.engage_dms(0, inside_limit=False, unrefined=False, overdue_months=0) == []
    assert travel.engage_dms(-1, inside_limit=False, unrefined=False, overdue_months=1)[1] == DM(
        "maintenance 1 month overdue", -1
    )
    with pytest.raises(RuleError):
        travel.engage_dms(0, inside_limit=False, unrefined=False, overdue_months=-1)


def test_the_limit_is_a_hundred_diameters_of_1600_km_per_size() -> None:
    assert travel.size_diameter_km("8") == 12_800
    assert travel.size_diameter_km("a") == 16_000
    assert travel.limit_km(12_800) == 1_280_000
    for bad in ("0", "B", "88"):
        with pytest.raises(RuleError):
            travel.size_diameter_km(bad)
    with pytest.raises(RuleError):
        travel.limit_km(0)


def test_transit_is_twice_the_root_of_distance_over_acceleration() -> None:
    # 1 AU at 1G: the book's table reads about 2.8 days.
    seconds = travel.transit_seconds(travel.KM_PER_AU, 1)
    assert 2.8 < seconds / 86_400 < 2.9
    assert travel.transit_seconds(1_000, 4) == math.ceil(2 * math.sqrt(1_000_000 / 40))
    assert travel.to_km(2, "AU") == 2 * travel.KM_PER_AU
    assert travel.to_km(100, "diameters", diameter_km=12_800) == 1_280_000
    assert travel.to_km(5, "km") == 5
    for args, kw in (((0, "km"), {}), ((1, "parsec"), {}), ((1, "diameters"), {})):
        with pytest.raises(RuleError):
            travel.to_km(*args, **kw)
    with pytest.raises(RuleError):
        travel.transit_seconds(10, 0)


# ---------- at the table ----------


def test_a_jump_plots_engages_and_arrives_on_the_clock() -> None:
    t = crew()
    said = t.plot_jump("s1", "Vey", 2, "The run to Vey.")
    roll = last(t, "check")
    assert roll["skill"] == "Astrogation" and roll["characteristic"] == "EDU"
    assert {"source": "jump-2", "value": -2} in roll["dms"] and "Astrogation" in said
    # The persona's dice are the engine's; the plot is set here so the rest is the test's.
    t.state["jump"] = {"stage": "plotted", "to": "Vey", "parsecs": 2, "plot_effect": 3}
    assert "plotted to Vey" in ref.jump_line(t.state)

    said = t.engage_jump("s1", "Fire the drive.", inside_limit=True)
    fired = last(t, "check")
    assert "Engineer" in said and "Breakout in" in said
    assert fired["skill"] == "Engineer (j drive)"
    assert {"source": "inside the 100-diameter limit", "value": -4} in fired["dms"]
    assert {"source": "plot, Effect +3", "value": 1} in fired["dms"]
    trip = t.state["jump"]
    assert trip["stage"] == "in_jump" and 154 <= trip["hours"] <= 184
    assert trip["misjump"] is (fired["effect"] < 0)
    assert t.state["ship"]["fuel_now"] == 1 and t.state["ship"]["where"] == "In jump space"
    assert "breakout in" in ref.jump_line(t.state)

    t.pass_time(2, "days", "Quiet watch.")
    where = "" if not trip["misjump"] else "A dark system off the charts"
    said = t.arrive("Breakout.", where)
    assert t.state["time"]["seconds"] == trip["hours"] * 3_600
    assert t.state.get("jump") is None
    assert t.state["ship"]["where"] == (where or "Out of jump at Vey")
    assert f"{trip['hours']} hours in jump" in said


def test_the_owner_plots_and_fires_with_his_own_dice() -> None:
    t = owner_jump([6, 6])
    assert t.state["jump"]["stage"] == "plotted" and t.state["jump"]["plot_effect"] > 0
    t.engage_jump("s2", "Fire.")
    assert t.pending and t.pending["jump"]["step"] == "engage"
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    assert t.state["jump"]["misjump"] is False
    t.arrive("Breakout.")
    assert t.state["ship"]["where"] == "Out of jump at Vey"


def owner_jump(faces: list[int]) -> TravellerTable:
    """The owner's Tolle plots with his own dice: the roll waits, then lands as he picks."""
    t = crew()
    said = t.plot_jump("s2", "Vey", 1, "Plot.")
    assert "Wait for the roll" in said and t.pending and t.pending["jump"]["step"] == "plot"
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=faces))
    return t


def test_a_failed_plot_is_plotted_again() -> None:
    t = owner_jump([1, 1])
    assert t.state.get("jump") is None
    with pytest.raises(TableError, match="No jump is plotted"):
        t.engage_jump("s2", "Fire.")


def test_a_failed_engage_misjumps_and_needs_the_book_for_where() -> None:
    t = owner_jump([6, 6])
    assert t.state["jump"]["stage"] == "plotted"
    t.engage_jump("s2", "Fire.", unrefined="true", overdue_months=3)
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[1, 1]))
    trip = t.state["jump"]
    assert trip["misjump"] is True and trip["effect"] < 0
    assert trip["kind"] == "lost" and "look_up_rules misjump" in ref.jump_line(t.state)
    assert t.state["ship"]["fuel_now"] == 21
    with pytest.raises(TableError, match="look_up_rules misjump"):
        t.arrive("Breakout.")
    with pytest.raises(TableError, match="jump arrive first"):
        t.plot_jump("s2", "Home", 1, "Again.")
    with pytest.raises(TableError, match="jump arrive first"):
        t.transit(1, "AU", "Anywhere", "Burn.")
    t.arrive("Breakout.", "Two parsecs off course")
    assert t.state["ship"]["where"] == "Two parsecs off course"


def test_a_jump_is_refused_past_the_drive_or_the_tanks() -> None:
    t = crew()
    with pytest.raises(TableError, match="at most 2"):
        t.plot_jump("s1", "Far", 3, "Too far.")
    with pytest.raises(TableError, match="burns 40 t"):
        crew(fuel_now=30).plot_jump("s1", "Vey", 2, "Low tanks.")
    with pytest.raises(TableError, match="no jump drive"):
        crew(jump=0).plot_jump("s1", "Vey", 1, "No drive.")
    with pytest.raises(TableError, match="tons and fuel"):
        crew(tons=None).plot_jump("s1", "Vey", 1, "No hull.")
    with pytest.raises(TableError, match="whole number"):
        t.plot_jump("s1", "Vey", True, "Bad.")
    with pytest.raises(TableError, match="where the jump"):
        t.plot_jump("s1", "  ", 1, "Nowhere.")
    with pytest.raises(TableError, match="not in jump space"):
        t.arrive("Early.")
    t.state["ship"] = {}
    with pytest.raises(TableError, match="no ship"):
        t.plot_jump("s1", "Vey", 1, "Shipless.")


def test_engage_checks_its_inputs() -> None:
    t = owner_jump([6, 6])
    with pytest.raises(TableError, match="whole number of months"):
        t.engage_jump("s2", "Fire.", overdue_months="two")
    with pytest.raises(TableError, match="maintenance_overdue"):
        t.engage_jump("s2", "Fire.", overdue_months=99)
    t.state["ship"]["fuel_now"] = 0
    with pytest.raises(TableError, match="burns 20 t"):
        t.engage_jump("s2", "Fire.")


def test_a_transit_passes_its_time_and_moves_the_ship() -> None:
    t = crew(thrust=2)
    said = t.transit(100, "diameters", "At the limit", "Out to jump.", size="8")
    expected = travel.transit_seconds(1_280_000, 2)
    assert t.state["time"]["seconds"] == expected
    assert t.state["ship"]["where"] == "At the limit" and "at 2G" in said
    t.transit(3, "AU", "At the gas giant", "Skim.", thrust=1)
    assert t.state["time"]["seconds"] == expected + travel.transit_seconds(3 * travel.KM_PER_AU, 1)
    t.transit(10, "diameters", "Close in", "Approach.", diameter_km=140_000)
    for kwargs, match in (
        ({"thrust": 3}, "1 to the ship's 2"),
        ({"thrust": True}, "1 to the ship's 2"),
        ({"diameter_km": "big"}, "whole number of km"),
        ({"size": "0"}, "asteroid"),
    ):
        with pytest.raises(TableError, match=match):
            t.transit(1, "diameters", "X", "Y", **kwargs)
    with pytest.raises(TableError, match="where the ship"):
        t.transit(1, "AU", " ", "Y")
    with pytest.raises(TableError, match="at most"):
        crew(thrust=1).transit(101, "AU", "Edge", "Long haul.")
    with pytest.raises(TableError, match="no thrust"):
        crew(thrust=None).transit(1, "AU", "X", "Y")


def test_the_check_chain_dm_matches_the_book() -> None:
    assert travel.engage_dms(6, inside_limit=False, unrefined=False, overdue_months=0) == [
        DM("plot, Effect +6", checks.task_chain_dm(6))
    ]


def test_a_blank_why_is_filled_not_left_half_done() -> None:
    t = owner_jump([6, 6])
    t.engage_jump("s2", "Fire.")
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    t.arrive("   ")
    assert t.state["ship"]["where"] == "Out of jump at Vey" and t.state.get("jump") is None
    before = t.state["time"]["seconds"]
    t.transit(1, "AU", "Inbound", "  ")
    assert t.state["time"]["seconds"] > before and t.state["ship"]["where"] == "Inbound"


def test_a_failed_replot_drops_the_old_plot() -> None:
    t = owner_jump([6, 6])
    t.plot_jump("s2", "Elsewhere", 1, "Change course.")
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[1, 1]))
    assert t.state.get("jump") is None


def test_a_ship_left_in_jump_by_the_last_game_comes_out_where_told() -> None:
    t = crew(where="In jump space")
    assert "began this game in jump space" in ref.jump_line(t.state)
    with pytest.raises(TableError, match="left in the last game"):
        t.arrive("Breakout.")
    with pytest.raises(TableError, match="jump arrive first"):
        t.transit(1, "AU", "Out", "Burn.")
    with pytest.raises(TableError, match="jump arrive first"):
        t.plot_jump("s1", "Vey", 1, "Again.")
    assert t.arrive("Breakout.", "Vey highport") == "The ship is now: Vey highport."
    assert t.state["time"]["seconds"] == 0


def test_an_absurd_distance_is_refused_not_a_crash() -> None:
    with pytest.raises(RuleError, match="at most"):
        travel.to_km(10**400, "km")


@pytest.mark.parametrize(("faces", "kind"), [([2, 3], "late"), ([2, 2], "off")])
def test_a_near_miss_misjump_is_settled_by_the_engine(faces: list[int], kind: str) -> None:
    # Plot Effect +4 chains in +1; unskilled Engineer -3: Effect is the dice less 6.
    t = owner_jump([6, 6])
    t.engage_jump("s2", "Fire.")
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=faces))
    trip = t.state["jump"]
    assert trip["misjump"] is True and trip["kind"] == kind
    said = ref.jump_line(t.state)
    t.arrive("Breakout.")
    if kind == "late":
        assert 1 <= trip["late_days"] <= 6 and f"{trip['late_days']} day(s) late" in said
        assert t.state["time"]["seconds"] == trip["hours"] * 3_600 >= (154 + 24) * 3_600
        assert t.state["ship"]["where"] == "Out of jump at Vey"
    else:
        assert trip["off_diameters"] in range(100, 601, 100)
        assert t.state["ship"]["where"] == f"Out of jump {trip['off_diameters']} diameters from Vey"


def test_misjump_kinds_follow_the_effect() -> None:
    assert [travel.misjump_kind(e) for e in (0, 3, -1, -2, -3, -9)] == [
        None,
        None,
        "late",
        "off",
        "lost",
        "lost",
    ]


def test_the_ships_unrefined_fuel_and_skipped_maintenance_apply_themselves() -> None:
    # The ship's own record carries the DM-2 and DM-1 a month (p148) without the referee.
    t = crew(fuel_unrefined=10, maintenance_skipped=2)
    t.state["jump"] = {"stage": "plotted", "to": "Vey", "parsecs": 1, "plot_effect": 0}
    t.engage_jump("s1", "Fire the drive.")
    fired = last(t, "check")
    assert {"source": "unrefined fuel", "value": -2} in fired["dms"]
    assert {"source": "maintenance 2 months overdue", "value": -2} in fired["dms"]
    assert t.state["ship"]["fuel_now"] == 21 and "fuel_unrefined" in t.state["ship"]
    assert t.state["ship"]["fuel_unrefined"] == 0
