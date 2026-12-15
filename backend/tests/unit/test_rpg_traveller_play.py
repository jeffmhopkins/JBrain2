"""Traveller at the table (TRAVELLER_PLAN.md §5, T3): checks with every DM named, the owner's
picked dice, a fight from initiative to the last wound, healing, credits and time, and the
sheets the referee and a seat are handed. All data is invented (plan §1)."""

from __future__ import annotations

import copy
import random
from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.rpg import sheet
from jbrain.rpg.engine import HiddenRoll
from jbrain.rpg.table import StalePendingError, TableError, new_state
from jbrain.rpg.traveller import checks, play
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller import referee as ref
from jbrain.rpg.traveller.play import NotPlayableError, TravellerTable
from tests.unit.test_rpg_traveller_pack import text as pack_text

AT = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def traveller(
    name: str,
    chars: dict[str, int] | None = None,
    skills: dict[str, Any] | None = None,
    *,
    credits: int = 1000,
    step: str = "done",
) -> dict[str, Any]:
    full = chars or {"STR": 7, "DEX": 10, "END": 8, "INT": 11, "EDU": 9, "SOC": 5}
    return {
        "name": name,
        "pack": "starwright_rules",
        "lifepath": {
            "name": name,
            "step": step,
            "age": 34,
            "chars": {"full": full, "lost": {}, "stunned": 0},
            "skills": skills or {"base": {"star reading": 2}, "specialities": {}},
            "credits": credits,
            "items": ["Vacc suit"],
        },
        "roll": None,
        "held": None,
    }


def table(s1: str = "persona", s2: str = "owner", seed: int = 3) -> TravellerTable:
    seats = [
        {"seat": "gm", "kind": "persona", "persona": "jerv"},
        {
            "seat": "s1",
            "kind": s1,
            "persona": "crew",
            "character_id": 1,
            "sheet": traveller("Ines"),
        },
        {
            "seat": "s2",
            "kind": s2,
            "character_id": 2,
            "sheet": traveller(
                "Tolle",
                {"STR": 9, "DEX": 6, "END": 9, "INT": 7, "EDU": 8, "SOC": 6},
                {"base": {"hull welding": 0}, "specialities": {"hull welding": {"arc": 2}}},
            ),
        },
        {"seat": "s3", "kind": "empty"},
        {"seat": "s4", "kind": "empty"},
    ]
    state = new_state(title="Open", seats=seats, ship={"name": "Kettle"}, clocks=[], now=AT)
    state.update(ruleset="traveller", combat=None, time={"seconds": 0})
    t = TravellerTable(state, [], rng=random.Random(seed), now=lambda: AT)
    t.rules = p.parse_rules_pack(pack_text())
    return t


def last(t: TravellerTable, kind: str) -> dict[str, Any]:
    return next(e for e in reversed(t.transcript) if e.get("roll") == kind)


# ---------- the character ----------


def test_only_a_finished_traveller_sits_at_the_table() -> None:
    play.playable(traveller("Ines"))
    with pytest.raises(NotPlayableError, match="still being made"):
        play.playable(traveller("Ines", step="term"))
    with pytest.raises(NotPlayableError, match="died"):
        play.playable(traveller("Ines", step="dead"))
    with pytest.raises(NotPlayableError, match="is dead"):
        play.playable({**traveller("Ines"), "dead": True})
    with pytest.raises(NotPlayableError, match="not a Traveller"):
        play.playable({"name": "Rook", "playbook": "Pilot"})
    broken = traveller("Ines")
    broken["lifepath"]["chars"]["full"]["STR"] = "x"
    with pytest.raises(NotPlayableError, match="unreadable"):
        play.playable(broken)


def test_a_line_for_the_model_shows_upp_dms_skills_and_condition() -> None:
    line = play.traveller_line(traveller("Ines"), private=True)
    assert "UPP 7A8B95" in line and "DEX 10(+1)" in line and "Star Reading 2" in line
    assert "fit" in line and "Cr1,000" in line and "Vacc suit" in line
    assert "Cr" not in play.traveller_line(traveller("Ines"), private=False)
    assert "unreadable" in play.traveller_line({"name": "X", "lifepath": {}}, private=False)


# ---------- checks ----------


def test_a_persona_check_rolls_at_once_with_every_dm_named() -> None:
    t = table()
    said = t.call_for_check(
        "s1",
        "Star Reading",
        "int",
        "Difficult",
        "Plot the course before the patrol arrives.",
        dms=[{"source": "good charts", "value": "+1"}],
    )
    e = last(t, "check")
    assert [d["source"] for d in e["dms"]] == ["INT 11", "Star Reading 2", "good charts"]
    assert [d["value"] for d in e["dms"]] == [1, 2, 1]
    assert e["target"] == 10 and e["difficulty"] == "Difficult" and e["picked_by"] == "engine"
    assert e["total"] == sum(e["kept"]) + 4 and e["effect"] == e["total"] - 10
    assert t.pending is None and "[check] Ines (s1)" in said and t.roll_log


def test_untrained_and_speciality_levels_come_from_the_sheet() -> None:
    t = table(s2="persona")
    t.call_for_check("s2", "Star Reading", "EDU", 8, "Read the chart.")
    assert last(t, "check")["dms"][1] == {"source": "Star Reading unskilled", "value": -3}
    t.call_for_check("s2", "Hull Welding (arc)", "DEX", "Average", "Seal the breach.")
    assert last(t, "check")["dms"][1] == {"source": "Hull Welding (arc) 2", "value": 2}
    t.call_for_check("s2", "none", "STR", "Routine", "Force the hatch.")
    assert len(last(t, "check")["dms"]) == 1 and last(t, "check")["skill"] is None


def test_a_check_refuses_what_the_rules_do_not_have() -> None:
    t = table()
    with pytest.raises(TableError, match="no skill 'Warp Weaving'"):
        t.call_for_check("s1", "Warp Weaving", "INT", "Average", "Why.")
    with pytest.raises(TableError, match="not a difficulty"):
        t.call_for_check("s1", "Star Reading", "INT", "Tricky", "Why.")
    with pytest.raises(TableError, match="not a characteristic"):
        t.call_for_check("s1", "Star Reading", "Luck", "Average", "Why.")
    with pytest.raises(TableError, match="Say why"):
        t.call_for_check("s1", "Star Reading", "INT", "Average", " ")
    with pytest.raises(TableError, match="at most 4"):
        t.call_for_check(
            "s1", "Star Reading", "INT", 8, "Why.", dms=[{"source": "a", "value": 1}] * 5
        )
    with pytest.raises(TableError, match="between"):
        t.call_for_check("s1", "Star Reading", "INT", 8, "Why.", dms=[{"source": "a", "value": 9}])
    with pytest.raises(TableError, match="source and a whole"):
        t.call_for_check("s1", "Star Reading", "INT", 8, "Why.", dms=[{"value": 1}])
    with pytest.raises(TableError, match="list"):
        t.call_for_check("s1", "Star Reading", "INT", 8, "Why.", dms="+2")
    with pytest.raises(TableError, match="Each DM is"):
        t.call_for_check("s1", "Star Reading", "INT", 8, "Why.", dms=[3])


def test_the_owner_picks_his_check_dice_and_a_bane_rolls_three() -> None:
    t = table()
    said = t.call_for_check("s2", "Hull Welding (arc)", "DEX", "Average", "Seal it.", bane=True)
    pending = t.pending
    assert pending is not None and pending["stage"] == "pick" and pending["picks"] == 3
    assert "needing 6+" in said
    with pytest.raises(TableError, match="already waiting"):
        t.call_for_check("s1", "Star Reading", "INT", 8, "Why.")
    dealt = t.deal()
    assert len(dealt.boards) == 3
    picked = HiddenRoll(dealt.boards, zero_pool=False, picked=[6, 2, 5])
    t.finish_pick(picked)
    e = last(t, "check")
    assert e["dice"] == [6, 2, 5] and e["kept"] == [2, 5] and e["picked_by"] == "owner"
    assert t.pending is None and not t.roll_log
    with pytest.raises(StalePendingError):
        t.finish_pick(picked)


def test_a_waiting_check_rolls_on_the_box_when_a_persona_takes_the_seat() -> None:
    t = table()
    t.call_for_check("s2", "none", "STR", 8, "Lift.")
    t.engine_roll()
    assert last(t, "check")["picked_by"] == "engine" and t.pending is None
    with pytest.raises(StalePendingError):
        t.engine_roll()


def test_a_chained_check_carries_the_last_ones_effect_within_the_scene() -> None:
    t = table()
    with pytest.raises(TableError, match="No check in this scene"):
        t.call_for_check("s1", "Star Reading", "INT", 8, "Plot it.", chain=True)
    t.call_for_check("s1", "Star Reading", "INT", 8, "Ines spots for Tolle.")
    helped = last(t, "check")
    t.call_for_check("s2", "Hull Welding (arc)", "DEX", 8, "Seal it.", chain=True)
    pending = t.pending
    assert pending is not None
    link = pending["dms"][-1]
    assert link["source"].startswith("chain: Ines's Star Reading, Effect")
    assert link["value"] == checks.task_chain_dm(helped["effect"])
    t.engine_roll()
    assert last(t, "check")["dms"][-1] == link
    t.call_for_check("s1", "none", "INT", 8, "Next step.", chain=True)
    assert last(t, "check")["dms"][-1]["source"].startswith("chain: Tolle's Hull Welding (arc)")
    t.call_for_check("s1", "none", "INT", 8, "And on.", chain=True)
    assert last(t, "check")["dms"][-1]["source"].startswith("chain: Ines's INT, Effect")
    t.end_scene("They sealed it.")
    with pytest.raises(TableError, match="No check in this scene"):
        t.call_for_check("s1", "none", "INT", 8, "After.", chain=True)
    t.frame_scene("The Lower Deck", "Dark.")
    with pytest.raises(TableError, match="No check in this scene"):
        t.call_for_check("s1", "none", "INT", 8, "Carry on.", chain=True)


def test_a_chain_after_an_opposed_check_carries_the_travellers_own_effect() -> None:
    t = table()
    t.opposed_check("s1", "Star Reading", "INT", "Customs officer", "A forged log.")
    mine, theirs = [e for e in t.transcript if e.get("roll") == "check"][-2:]
    assert theirs["who"] == "Customs officer"
    t.call_for_check("s1", "Star Reading", "INT", 8, "Then the manifest.", chain=True)
    link = last(t, "check")["dms"][-1]
    assert link["source"] == f"chain: Ines's Star Reading, Effect {mine['effect']:+d}"
    assert link["value"] == checks.task_chain_dm(mine["effect"])


def test_a_chain_passes_over_a_crew_opponents_answering_check() -> None:
    t = table()
    t.opposed_check(
        "s1",
        "Star Reading",
        "INT",
        "s2",
        "Who reads the chart first.",
        opponent_characteristic="INT",
    )
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    assert last(t, "check")["opposing"] is True
    t.call_for_check("s1", "Star Reading", "INT", 8, "Plot it.", chain=True)
    assert last(t, "check")["dms"][-1]["source"].startswith("chain: Ines's Star Reading")


def test_each_task_done_at_once_makes_the_check_a_step_harder() -> None:
    t = table()
    t.call_for_check("s1", "Star Reading", "INT", "Easy", "Plot while flying.", also_doing=1)
    e = last(t, "check")
    assert e["difficulty"] == "Routine" and e["target"] == 6
    t.call_for_check("s1", "none", "INT", "Formidable", "Three at once.", also_doing=3)
    assert last(t, "check")["target"] == 16
    with pytest.raises(TableError, match="also_doing"):
        t.call_for_check("s1", "none", "INT", 8, "Why.", also_doing=-1)


def test_hurrying_a_task_costs_dm_2_a_step_and_the_engine_rolls_its_time() -> None:
    t = table()
    t.call_for_check(
        "s1", "Star Reading", "INT", 8, "Fix it before they close.", timeframe="1D hours", haste=1
    )
    e = last(t, "check")
    assert e["dms"][-1] == {"source": "working 1 level(s) faster", "value": -2}
    minutes = int(e["took"].split()[0])
    assert e["took"].endswith("minutes") and minutes in range(10, 61, 10)
    assert t.state["time"]["seconds"] == minutes * 60
    said = _last_words(t)
    assert f"It took {e['took']}." in said
    t.call_for_check("s1", "none", "INT", 8, "Overhaul it.", timeframe="1d hours", haste="-2")
    e = last(t, "check")
    assert e["dms"][-1] == {"source": "working 2 level(s) slower", "value": 4}
    assert e["took"].endswith("hours")
    t.call_for_check("s1", "none", "INT", 8, "No rush.", timeframe="1D minutes")
    assert "took" in last(t, "check") and last(t, "check")["dms"][-1]["source"] == "INT 11"


def test_hurrying_refusals() -> None:
    t = table()
    with pytest.raises(TableError, match="Name the task's timeframe"):
        t.call_for_check("s1", "none", "INT", 8, "Why.", haste=1)
    with pytest.raises(TableError, match="not on the timeframe ladder"):
        t.call_for_check("s1", "none", "INT", 8, "Why.", timeframe="a fortnight")
    with pytest.raises(TableError, match="does not go that far"):
        t.call_for_check("s1", "none", "INT", 8, "Why.", timeframe="1D seconds", haste=1)
    with pytest.raises(TableError, match="haste"):
        t.call_for_check("s1", "none", "INT", 8, "Why.", timeframe="1D hours", haste=True)
    assert t.state["time"]["seconds"] == 0 and t.pending is None


def test_each_side_of_an_opposed_check_takes_its_own_dms_boon_and_bane() -> None:
    t = table()
    t.opposed_check(
        "s1",
        "Star Reading",
        "INT",
        "Smuggler",
        "Spotting the hidden hold.",
        boon=True,
        opponent_dm=1,
        opponent_dms=[{"source": "camouflage", "value": 2}],
        opponent_bane=True,
    )
    mine, theirs = [e for e in t.transcript if e.get("roll") == "check"][-2:]
    assert mine["boon"] and len(mine["dice"]) == 3
    assert theirs["bane"] and len(theirs["dice"]) == 3
    assert theirs["kept"] == sorted(theirs["dice"])[:2]
    assert [d["source"] for d in theirs["dms"]] == ["Smuggler's skill", "camouflage"]
    t.opposed_check(
        "s1",
        "none",
        "DEX",
        "s2",
        "A race down the corridor.",
        opponent_characteristic="DEX",
        opponent_dms=[{"source": "knows the deck", "value": 1}],
        opponent_boon=True,
    )
    pending = t.pending
    assert pending is not None and pending["seat"] == "s2" and pending["boon"]
    assert pending["pool"] == 3 and pending["dms"][-1]["source"] == "knows the deck"
    with pytest.raises(TableError, match="DM"):
        table().opposed_check(
            "s1", "none", "DEX", "Guard", "Why.", opponent_dms=[{"source": "x", "value": 20}]
        )


def _last_words(t: TravellerTable) -> str:
    return play._roll_words(t.state, last(t, "check"))


# ---------- a fight ----------


GUARDS = [
    {
        "name": "Dock guard",
        "STR": 8,
        "DEX": 7,
        "END": 7,
        "armour": 2,
        "attack_dm": 1,
        "weapon": "pistol 3D-3",
    },
    {"name": "Dock guard", "END": 1},
]


def test_combat_rolls_initiative_and_tracks_the_round() -> None:
    t = table()
    said = t.start_combat(copy.deepcopy(GUARDS), "The guards draw.")
    fight = t.state["combat"]
    assert fight["round"] == 1 and len(fight["order"]) == 4
    assert [n["id"] for n in fight["npcs"]] == ["dock-guard", "dock-guard-2"]
    assert fight["npcs"][1]["chars"]["full"]["STR"] == 7
    order = [(c["initiative"], c["dex"]) for c in fight["order"]]
    assert order == sorted(order, reverse=True)
    assert "round 1" in said and sum(1 for e in t.transcript if e.get("roll") == "initiative") == 4
    assert "Round 1" in play.combat_text(t.state, gm=True)
    assert "attack DM" in play.combat_text(t.state, gm=True)
    assert "attack DM" not in play.combat_text(t.state, gm=False)
    with pytest.raises(TableError, match="already on"):
        t.start_combat(GUARDS, "Again.")
    assert "Round 2" in t.next_round()
    assert t.end_combat("They run.") == "The fight is over." and t.state["combat"] is None
    assert play.combat_text(t.state, gm=True) == "No fight is on."
    with pytest.raises(TableError, match="no fight"):
        t.next_round()


def test_combat_refuses_bad_npcs_and_an_ambush_moves_initiative() -> None:
    t = table()
    for npcs, match in (
        ([], "needs the people"),
        ([{"name": ""}], "needs a name"),
        ([{"name": "A", "DEX": 20}], "DEX"),
        ([{"name": "A", "armour": -1}], "armour"),
        ([5], "Each NPC"),
        ([{"name": f"n{i}"} for i in range(13)], "At most"),
    ):
        with pytest.raises(TableError, match=match):
            t.start_combat(npcs, "Why.")
    with pytest.raises(TableError, match="ambush is"):
        t.start_combat([{"name": "A"}], "Why.", ambush="sideways")
    t.start_combat([{"name": "A"}], "Why.", ambush="crew", seats=["s1"])
    ids = [c["id"] for c in t.state["combat"]["order"]]
    assert ids == ["s1", "a"]
    dms = [e["dms"] for e in t.transcript if e.get("roll") == "initiative"]
    assert dms[0][1] == {"source": "ambush", "value": 6}
    assert dms[1][1] == {"source": "ambushed", "value": -6}
    first = {c["id"]: c["initiative"] for c in t.state["combat"]["order"]}
    t.next_round()
    later = {c["id"]: c["initiative"] for c in t.state["combat"]["order"]}
    assert later == {"s1": first["s1"] - 6, "a": first["a"] + 6}
    assert "first_round" not in str(t.state["combat"]["order"])


def test_a_crew_attack_hits_rolls_damage_and_drops_a_guard() -> None:
    t = table()
    t.start_combat(copy.deepcopy(GUARDS), "Fight.")
    for _ in range(20):
        t.attack(
            "s1",
            "dock-guard-2",
            "3D",
            "Ines fires.",
            skill="Star Reading",
            range_band="short",
        )
        if t.state["combat"]["npcs"][1].get("out"):
            break
    a = last(t, "attack")
    assert a["dms"][2] == {"source": "short range", "value": 1}
    dmg = last(t, "damage")
    assert dmg["target_name"] == "Dock guard" and dmg["taken"]["END"] == 1
    assert dmg["armour"] == 0 and "[damage] Dock guard takes" in play.roll_line(t.state, dmg)
    assert t.state["combat"]["npcs"][1]["out"]


def test_an_npc_attack_wounds_a_traveller_and_can_knock_them_out() -> None:
    t = table(s1="persona", s2="persona")
    t.start_combat([{"name": "Brute", "attack_dm": 10, "STR": 15}], "Fight.")
    t.attack("brute", "s2", "4D", "The brute swings.", melee=True, armour=1)
    e = last(t, "attack")
    assert e["who"] == "Brute" and e["dms"][0] == {"source": "Brute's attack", "value": 10}
    assert "Average 8+" in play.roll_line(t.state, e)
    dmg = last(t, "damage")
    assert dmg["armour"] == 1 and dmg["bonuses"][-1]["source"] == "STR DM (melee)"
    assert dmg["dice_total"] == sum(dmg["dice"])
    body = t.body("s2")
    assert body.current("END") < 9
    while not t.out("s2"):
        t.attack("brute", "s2", "4D", "Again.", melee=True)
    assert "s2" not in [s["seat"] for s in t.in_play()]
    with pytest.raises(TableError, match="out of the action"):
        t.spotlight("s2")
    assert play.condition(t.body("s2"), dead=bool(t.seat("s2")["sheet"].get("dead"))) in (
        "unconscious",
        "dead",
    )


def test_the_owner_attack_waits_on_his_dice_then_hits() -> None:
    t = table()
    t.start_combat([{"name": "Target", "END": 3, "STR": 3, "DEX": 3}], "Fight.")
    said = t.attack(
        "s2", "target", "2D", "Tolle swings.", skill="none", characteristic="STR", melee=True
    )
    pending = t.pending
    assert pending is not None and pending["attack"]["target"] == "target"
    assert "Wait for the roll" in said
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    assert last(t, "attack")["picked_by"] == "owner"
    dmg = last(t, "damage")
    assert dmg["seat"] == "s2" and dmg["bonuses"][-1] == {"source": "STR DM (melee)", "value": 1}


def test_attack_refuses_nonsense() -> None:
    t = table()
    with pytest.raises(TableError, match="no fight"):
        t.attack("s1", "x", "3D", "Why.")
    t.start_combat([{"name": "A"}], "Fight.")
    for args, match in (
        (("s1", "a", "lots", "Why."), "damage"),
        (("s1", "nobody", "3D", "Why."), "no combatant"),
        (("a", "a", "3D", "Why."), "themself"),
    ):
        with pytest.raises(TableError, match=match):
            t.attack(*args)
    with pytest.raises(TableError, match="Range is"):
        t.attack("s1", "a", "3D", "Why.", range_band="miles")
    with pytest.raises(TableError, match="armour"):
        t.attack("s1", "a", "3D", "Why.", armour=-2)
    with pytest.raises(TableError, match="no multiplier"):
        t.attack("s1", "a", "2D+30", "Why.")
    # p125's plasma and fusion guns are a few DD; more is a ship's weapon.
    with pytest.raises(TableError, match="3DD"):
        t.attack("s1", "a", "4DD", "Why.")
    with pytest.raises(TableError, match="up to 10D"):
        t.attack("s1", "a", "11D", "Why.")
    with pytest.raises(TableError, match="weapon's dice"):
        t.attack("s1", "a", "", "Why.")
    with pytest.raises(TableError, match="at most 80"):
        t.attack("s1", "a", "3D", "Why.", skill="Gun Combat (" + "x" * 90 + ")")
    with pytest.raises(TableError, match="difficulty is a name"):
        t.call_for_check("s1", "none", "STR", 8.0, "Why.")  # type: ignore[arg-type]
    four = [{"source": f"d{i}", "value": 1} for i in range(4)]
    t.attack("s1", "a", "3D", "Why.", skill="Star Reading", range_band="long", dms=four)
    assert len(last(t, "attack")["dms"]) == 7
    t.state["combat"]["npcs"][0]["out"] = True
    with pytest.raises(TableError, match="out of the fight"):
        t.attack("a", "s1", "3D", "Why.")


def test_damage_and_stun_rest() -> None:
    t = table()
    t.apply_damage("s1", 5, "A fall down the shaft.")
    assert t.body("s1").current("END") == 3
    assert last(t, "damage")["dice_total"] is None and last(t, "damage")["raw"] == 5
    with pytest.raises(TableError, match="points"):
        t.apply_damage("s1", 0, "Nothing.")
    with pytest.raises(TableError, match="what caused"):
        t.apply_damage("s1", 2, "")
    with pytest.raises(TableError, match="not a crew seat"):
        t.apply_damage("nobody", 2, "Why.")
    t.apply_damage("s1", 2, "A stunner.", stun=True)
    assert t.body("s1").stunned == 2
    said = t.heal("s1", "stun", "A sit-down in the galley.")
    assert "2 stun" in said and t.body("s1").current("END") == 3 and t.body("s1").stunned == 0
    assert t.state["time"]["seconds"] == 3600
    heals = [e for e in t.transcript if e.get("kind") == "heal"]
    assert heals[-1]["detail"]["healed"] == {"END (stun)": 2}
    with pytest.raises(TableError, match="no stun"):
        t.heal("s1", "stun", "Again.")
    with pytest.raises(TableError, match="method is one of"):
        t.heal("s1", "prayer", "Why.")
    with pytest.raises(TableError, match="Say what heals"):
        t.heal("s1", "stun", " ")
    t.seat("s1")["sheet"]["dead"] = True
    with pytest.raises(TableError, match="dead"):
        t.heal("s1", "rest", "Why")


def test_credits_and_time() -> None:
    t = table()
    assert t.credits("s1", "spend", 400, "A berth.") == "Ines has Cr600."
    assert t.seat("s1")["sheet"]["lifepath"]["credits"] == 600
    with pytest.raises(TableError, match="only Cr600"):
        t.credits("s1", "spend", 700, "Too much.")
    with pytest.raises(TableError, match="gain or spend"):
        t.credits("s1", "steal", 1, "Why.")
    with pytest.raises(TableError, match="above 0"):
        t.credits("s1", "gain", 0, "Why.")
    t.credits("s1", "gain", 50, "Pay.")
    assert "1d 2h 0m" in t.pass_time(26, "hour", "Waiting at the port.")
    with pytest.raises(TableError, match="unit is"):
        t.pass_time(1, "fortnights", "Why.")
    with pytest.raises(TableError, match="three months"):
        t.pass_time(20, "weeks", "Why.")
    with pytest.raises(TableError, match="above 0"):
        t.pass_time(0, "days", "Why.")
    assert play.elapsed(90) == "1m"


# ---------- the sheets ----------


def test_the_referee_sees_the_chapter_sections_and_the_seat_its_own_sheet() -> None:
    t = table()
    t.call_for_check("s2", "none", "STR", 8, "Lift the crate.")
    sheet = ref.referee_sheet(
        t.state,
        kind="starter",
        stage="early",
        sessions=1,
        notes=[],
        brief={"plot": {"title": "Open", "pitch": "Go."}, "plot_notes": "Secret.", "private": True},
        books=("adventure",),
        sections=("Arrival, p4", "The dock, p5"),
    )
    assert "Arrival, p4; The dock, p5" in sheet and "<pack>Secret.</pack>" in sheet
    assert "Tolle (s2) to roll a Average (8+) STR check" in sheet and "Their ship: Kettle" in sheet
    no_sections = ref.referee_sheet(
        t.state,
        kind="starter",
        stage="early",
        sessions=1,
        notes=[],
        brief=None,
        books=("adventure",),
        sections=(),
    )
    assert "adventure: read_book lists" in no_sections
    bare = ref.referee_sheet(
        t.state,
        kind="starter",
        stage="early",
        sessions=1,
        notes=[],
        brief=None,
        books=(),
        sections=(),
    )
    assert "no adventure book" in bare
    # The book's party size never stands in for the table's: the sheet counts who is seated.
    assert "The crew: two Travellers, whatever number the book assumes" in bare
    assert ref._count(1) == "one Traveller" and ref._count(5) == "5 Travellers"
    seat = ref.traveller_seat_sheet(t.state, "s1", story={"drive": "home"}, notes=[])
    assert "You play s1: Ines" in seat and "Drive: home" in seat and "Cr1,000" in seat
    assert "Tolle" in seat and "Cr" not in seat.split("The rest of the crew:")[1]
    table_view = ref.traveller_table_sheet(t.state, notes=[], brief={"plot": {"pitch": "Go."}})
    assert "The job: Go." in table_view and "Secret" not in table_view
    t.state["pending"] = None
    assert ref.pending_text(t.state).startswith("Nothing")


def test_session_zero_then_the_adventure_opens() -> None:
    t = table()
    first = ref.opening(t.state, t.transcript, "A distress call.")
    assert "session zero" in first and "Ines (s1)'s player" in first
    t.narrate("The world.")
    t._add({"t": "speech", "seat": "s1", "text": "I am Ines."})
    assert "Tolle (s2)" in ref.opening(t.state, t.transcript, "")
    t._add({"t": "speech", "seat": "s2", "text": "I am Tolle."})
    # Then a connection each, every Traveller tied to the next round the table.
    linking = ref.opening(t.state, t.transcript, "")
    assert "connections" in linking and "on Ines (s1)" in linking and "to Tolle (s2)" in linking
    t._add({"t": "speech", "seat": "s1", "text": "Tolle owes me a ship."})
    # A crewmate's answer is not the connection it answers.
    t._add({"t": "speech", "seat": "s2", "text": "Do not.", "reply_to": "s1"})
    linking = ref.opening(t.state, t.transcript, "")
    assert "on Tolle (s2)" in linking and "to Ines (s1)" in linking
    t._add({"t": "speech", "seat": "s2", "text": "She saved my life once."})
    assert "read_book its opening" in ref.opening(t.state, t.transcript, "")
    assert "already set up" in ref.opening(t.state, t.transcript, "")
    t.frame_scene("Docks", "Rain.")
    assert ref.opening(t.state, t.transcript, "") == "It is your turn. Go on with the game."


def test_the_owner_s_spoken_line_and_move_are_one_introduction() -> None:
    t = table()
    t.narrate("The world.")
    t._add({"t": "speech", "seat": "s1", "text": "Hello.", "said": True})
    t._add({"t": "speech", "seat": "s1", "text": "I am Ines."})
    t._add({"t": "speech", "seat": "s2", "text": "I am Tolle."})
    assert "on Ines (s1)" in ref.opening(t.state, t.transcript, "")


def test_a_lone_traveller_has_no_one_to_be_connected_to() -> None:
    t = table()
    t.state["seats"] = [s for s in t.state["seats"] if s["seat"] != "s2"]
    t.narrate("The world.")
    t._add({"t": "speech", "seat": "s1", "text": "I am Ines."})
    assert "read_book its opening" in ref.opening(t.state, t.transcript, "")


def test_the_transcript_reads_traveller_rolls() -> None:
    from jbrain.rpg.sheet import transcript_text

    t = table()
    t.call_for_check("s1", "Star Reading", "INT", 8, "Plot.")
    t.start_combat([{"name": "A"}], "Fight.")
    text = transcript_text(t.state, t.transcript, 10_000)
    assert "[check] Ines (s1), Star Reading" in text and "[initiative] A:" in text
    assert play.roll_line(t.state, {"roll": "other"}) == ""


def test_a_traveller_brings_their_past_to_the_table() -> None:
    sheet = {
        "name": "Mesa",
        "lifepath": {
            "careers": [
                {"career": "marine", "assignment": "ground_assault", "terms": 2, "officer_rank": 2},
                {"career": "army", "assignment": "infantry", "terms": 1, "officer_rank": None},
            ],
            "last_left": {"career": "army", "ejected": True},
            "log": [
                {"what": "event", "text": "Surrounded, you hold out until relief. Gain DM+2."},
                {"what": "event", "text": "Surrounded, you hold out until relief. Gain DM+2."},
                {"what": "event", "text": "Life Event. Roll on the Life Events Table."},
                {"what": "mishap", "text": "Severely injured (as a 2 on the Injury Table)."},
                {"what": "event roll", "text": "Nearly killed - reduce one characteristic by 1D"},
                {"what": "gained", "entry": "Gambler"},
            ],
        },
    }
    told = ref.past(sheet, {})
    assert told.startswith(
        "Marine (ground assault), 2 terms as an officer; Army (infantry), 1 term"
    )
    assert "forced out" in told and told.count("Surrounded") == 1
    assert "Severely injured. Nearly killed." in told
    assert "Gain" not in told and "Life Event" not in told and "Table" not in told
    # A history the owner saved is the past, as written.
    assert ref.past(sheet, {"history": "Grew up on a hauler."}) == "Grew up on a hauler."


def test_the_referee_and_the_seat_both_read_each_travellers_past() -> None:
    t = table()
    sheet = ref.referee_sheet(
        t.state,
        kind="starter",
        stage="early",
        sessions=1,
        notes=[],
        brief=None,
        books=(),
        sections=(),
        stories={"s1": {"history": "Ines ran guns for the Navy."}},
    )
    assert sheet.count("Their past:") == 2 and "Ines ran guns for the Navy." in sheet
    looked = ref.referee_sheet(
        t.state,
        kind="starter",
        stage="early",
        sessions=1,
        notes=[],
        brief=None,
        books=(),
        sections=(),
        stories={"s2": {"look": "Shaved head, new burn scar."}},
    )
    assert looked.count("How they look now:") == 1 and "new burn scar" in looked
    me = ref.traveller_seat_sheet(t.state, "s2", story={"look": "Shaved head."}, notes=[])
    assert "How they look now: Shaved head." in me
    seat = ref.traveller_seat_sheet(t.state, "s2", story={}, notes=[])
    assert "Your past, from your careers:" in seat
    written = ref.traveller_seat_sheet(t.state, "s1", story={"history": "Gun runner."}, notes=[])
    assert "Your past" not in written and "History: Gun runner." in written
    # The AI seat plays the character from the personality its owner saved.
    minded = ref.traveller_seat_sheet(t.state, "s1", story={"personality": "Wry."}, notes=[])
    assert "Personality: Wry." in minded


def test_a_strange_lifepath_never_costs_the_referee_its_turn() -> None:
    assert ref.past({"lifepath": "garbage"}, {}) == "(not recorded)"
    assert ref.past({"lifepath": {"careers": ["x"]}}, {}) == "(not recorded)"
    odd = {
        "careers": [{"career": "navy", "terms": "two"}],
        "log": [
            {"what": "event", "text": "(DM+2)"},
            {"what": "event roll", "text": "Navy"},
            {"what": "event", "text": "You win the lottery!"},
        ],
    }
    told = ref.past({"lifepath": odd}, {})
    assert told == "Navy (), 0 terms. In service: You win the lottery!"
    long = ref.past({}, {"history": "One thing happened. " * 80})
    assert len(long) <= ref.PAST_MAX and long.endswith("happened.")


def test_the_referee_marks_a_changed_look_everyone_sees() -> None:
    t = table()
    assert "now shows: left sleeve torn off" in t.mark_look("s1", "  left sleeve\ntorn off <b> ")
    assert t.seat("s1")["sheet"]["marks"] == "left sleeve torn off ‹b›"
    change = t.transcript[-1]
    assert change["t"] == "change" and change["kind"] == "look" and change["seat"] == "s1"
    gm = ref.referee_sheet(
        t.state,
        kind="starter",
        stage="early",
        sessions=1,
        notes=[],
        brief=None,
        books=(),
        sections=(),
    )
    assert "Marked in play: left sleeve torn off" in gm
    # The other seat sees it on its crew list, the Traveller on their own sheet.
    assert "Marked in play: left sleeve torn off" in ref.traveller_seat_sheet(
        t.state, "s2", story={}, notes=[]
    )
    assert "Marked in play: left sleeve" in ref.traveller_seat_sheet(
        t.state, "s1", story={}, notes=[]
    )
    assert "cleared" in t.mark_look("s1", "")
    assert "marks" not in t.seat("s1")["sheet"]
    with pytest.raises(TableError):
        t.mark_look("s9", "soot")


def test_a_declared_action_lands_before_anyone_else_acts() -> None:
    t = table()
    # In session zero one introduction hands straight on to the next.
    t.spotlight("s2", "Tolle, who are you?")
    t.move("s2", "A welder, gray at the temples.", t.state["pending"]["id"])
    t.spotlight("s1", "Ines, and you?")
    t.move("s1", "A pilot.", t.state["pending"]["id"])
    t.state["scene"]["number"] = 1
    t.narrate("The hatch opens on the dock.")
    t.spotlight("s2", "Tolle, the guard turns. What now?")
    t.move("s2", "I pistol-whip the guard.", t.state["pending"]["id"])
    # The referee may not hand the moment to Ines to stop Tolle's swing first.
    with pytest.raises(TableError, match="Resolve Tolle's action first"):
        t.spotlight("s1", "Ines, Tolle swings. Stop him?")
    # Asking Tolle himself is fine (a question about his own move), and so is the runner's own
    # fallback, which must never be refused.
    t.spotlight("s2", "Tolle, which temple?")
    t.move("s2", "The left.", t.state["pending"]["id"])
    t.spotlight("s1", "", unpaid=True)
    t.move("s1", "I watch.", t.state["pending"]["id"])
    # Once the referee says how it went, anyone may answer it.
    t.narrate("Ines watches the guard slump.")
    t.spotlight("s2", "Tolle, he's down. Search him?")
    assert t.state["pending"]["seat"] == "s2"
    # Words the referee took back never count as resolving the action before them.
    t.move("s2", "I search his pockets.", t.state["pending"]["id"])
    t.sealed = len(t.transcript)
    t.narrate("Ines grabs the keycard first.")
    t.spotlight("s1", "", unpaid=True)
    t.take_back("s1", "I gave Tolle's search to Ines.")
    with pytest.raises(TableError, match="Resolve Tolle's action first"):
        t.spotlight("s1", "Ines, what now?")


def test_a_line_to_a_crewmate_finds_them_by_name_and_their_answer_is_not_a_move() -> None:
    t = table()
    assert t.crewmate("s1", "tolle") == "s2" and t.crewmate("s1", " Tolle ") == "s2"
    assert t.crewmate("s1", "Ines") is None and t.crewmate("s1", "Vey") is None
    assert t.crewmate("s1", "") is None
    t.state["scene"]["number"] = 1
    t.spotlight("s1", "Ines?")
    t.move("s1", 'I pry the panel. "Tolle, the hatch?"')
    t.crew_reply("s2", "s1", '"On it."')
    e = t.transcript[-1]
    assert e["text"] == "On it." and e["reply_to"] == "s1" and e["said"]
    live = t.last_live()
    assert live is not None and live["seat"] == "s1"
    assert "Tolle (s2) (to Ines (s1)): On it." in sheet.transcript_text(t.state, t.transcript, 9999)
    with pytest.raises(TableError, match="Resolve Ines's action first"):
        t.spotlight("s2", "Tolle?")
    before = len(t.transcript)
    t.crew_reply("s2", "s1", '  ""  ')
    assert len(t.transcript) == before


def test_a_line_goes_to_one_crewmate_only_when_the_name_is_theirs_alone() -> None:
    t = table()
    t.state["seats"][3] = {
        "seat": "s3",
        "kind": "persona",
        "persona": "crew",
        "character_id": 3,
        "sheet": traveller("Dr. Tolle Vey"),
    }
    assert t.crewmate("s1", "Tolle") == "s2"
    assert t.crewmate("s1", "vey") == "s3" and t.crewmate("s1", "Dr. Tolle Vey") == "s3"
    assert t.crewmate("s2", "tolle") == "s3"
    t.state["seats"][3]["sheet"] = traveller("Tolle Brant")
    t.state["seats"][2]["sheet"] = traveller("Tolle Ward")
    assert t.crewmate("s1", "tolle") is None and t.crewmate("s1", "Brant") == "s3"


def _check(seat: str, skill: str, *, unskilled: bool = False) -> dict[str, Any]:
    source = f"{skill} unskilled" if unskilled else f"{skill} 1"
    return {"t": "roll", "roll": "check", "seat": seat, "skill": skill, "dms": [{"source": source}]}


def _move(seat: str, **extra: Any) -> dict[str, Any]:
    return {"t": "speech", "seat": seat, "text": "I look.", **extra}


def test_the_sheet_asks_for_a_check_after_a_stretch_with_none() -> None:
    t = table()
    t.frame_scene("Dock", "Rain.")
    lines = [_check("s1", "Recon"), *[_move("s1"), _move("s2")] * 2]
    assert "No check in the crew's last 4 moves" in ref.pacing(t.state, lines)
    # A crewmate's answer and the owner's spoken line are not moves.
    fewer = [_check("s1", "Recon"), _move("s1"), _move("s2", reply_to="s1"), _move("s2")]
    assert "No check" not in ref.pacing(t.state, [*fewer, _move("s1", said=True)])
    # Not in session zero or a fight, where the rounds pace it.
    t.state["combat"] = {"round": 1}
    assert ref.pacing(t.state, lines) == ""
    t.state["combat"] = None
    t.state["scene"]["number"] = 0
    assert ref.pacing(t.state, lines) == ""


def test_the_sheet_notes_one_skill_or_no_skill_every_time() -> None:
    t = table()
    t.frame_scene("Dock", "Rain.")
    same = [_check("s1", "Recon", unskilled=True), _check("s2", "Recon", unskilled=True)] * 2
    got = ref.pacing(t.state, same)
    assert "last 3 checks were all Recon" in got and "None of the last 3 checks used" in got
    mixed = [_check("s1", "Recon"), _check("s2", "Persuade"), _check("s1", "Education")]
    assert ref.pacing(t.state, mixed) == ""


def test_the_sheet_notes_every_turn_ending_on_an_either_or() -> None:
    t = table()
    t.frame_scene("Dock", "Rain.")
    menu = {"t": "narration", "seat": "gm", "text": "Rain. Push on, or hold here?"}
    open_end = {"t": "narration", "seat": "gm", "text": "The hatch clicks. What do you do?"}
    assert "each ended on an either-or" in ref.pacing(t.state, [menu] * 3)
    assert "either-or" not in ref.pacing(t.state, [menu, menu, open_end])


def test_the_pacing_reads_only_this_scene_and_the_referee_s_own_checks() -> None:
    t = table()
    t.frame_scene("Dock", "Rain.")
    engine = {**_check("s1", "Tactics"), "picked_by": "engine", "by_rule": True}
    # Engine-rolled checks and an earlier scene's checks count for nothing here.
    old = [_check("s1", "Recon", unskilled=True)] * 3
    now = [{"t": "scene", "number": 2}, engine, engine, engine]
    assert ref.pacing(t.state, [*old, *now]) == ""
    # A characteristic-only check names no skill to move off.
    bare = [_check("s1", "")] * 3
    assert "were all" not in ref.pacing(t.state, bare)
    # An open question with an "or" in it is not a menu.
    asked = {
        "t": "narration",
        "seat": "gm",
        "text": "What do you do before the guards or drones come?",
    }
    assert "either-or" not in ref.pacing(t.state, [asked] * 3)


def test_a_check_the_engine_rolls_for_an_ai_seat_still_counts_as_called() -> None:
    t = table()
    t.frame_scene("Dock", "Rain.")
    for _ in range(4):
        t._add(_move("s2"))
    t.call_for_check("s1", "Star Reading", "INT", 8, "Plot.")
    t.state["pending"] = None
    assert "No check" not in ref.pacing(t.state, t.transcript)
