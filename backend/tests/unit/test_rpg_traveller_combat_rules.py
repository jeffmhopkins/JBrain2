"""Personal combat as the rulebook writes it (the combat audit): destructive and Stun weapons,
the target's choice of STR or DEX, worn armor and its skill, the attack options the book names,
diving for cover, Blast, Tactics, wounded NPCs, animals with Hits, and damage from hazards
rolled on the engine's dice. All data is invented (plan §1)."""

from __future__ import annotations

import random
from typing import Any

import pytest

from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import combat as fight
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller.characteristics import Characteristics
from jbrain.rpg.traveller.play import (
    TravellerTable,
    combat_text,
    npc_rest,
    npc_stats,
    stats_summary,
    traveller_line,
)
from tests.unit.test_rpg_traveller_combat_play import SKILLS
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table as base_table

ARMOUR = [
    {"id": "weave", "name": "Weave", "tl": 6, "cost": 100, "protection": 4, "pages": "9"},
    {
        "id": "mirror_coat",
        "name": "Mirror Coat",
        "tl": 10,
        "cost": 900,
        "protection": 0,
        "protection_vs_lasers": 9,
        "stacks_with_other_armour": True,
        "pages": "9",
    },
    {
        "id": "char_plate",
        "name": "Char Plate",
        "tl": 9,
        "cost": 75,
        "protection": 1,
        "protection_vs_lasers": 5,
        "pages": "9",
    },
    {
        "id": "hard_suit",
        "name": "Hard Suit",
        "tl": 12,
        "cost": 9000,
        "protection": 10,
        "skill_required": "Vacc Suit 2",
        "pages": "9",
    },
]
SURE = [{"source": "point blank", "value": 8}]
MISS = [{"source": "blind", "value": -8}]


def table(seed: int = 3) -> TravellerTable:
    t = base_table(seed=seed)
    t.rules = p.parse_rules_pack(pack_text(skills=SKILLS, armour=ARMOUR))
    return t


def rolls(t: TravellerTable, kind: str) -> list[dict[str, Any]]:
    return [e for e in t.transcript if e.get("roll") == kind]


def sources(e: dict[str, Any]) -> dict[str, int]:
    return {d["source"]: d["value"] for d in e["dms"]}


def fight_on(t: TravellerTable, *npcs: dict[str, Any]) -> None:
    t.start_combat(list(npcs) or [{"name": "Guard", "DEX": 9, "STR": 8, "END": 15}], "Fight.")


def wear(t: TravellerTable, item: str, seat: str = "s1") -> str:
    t.gear(seat, "gain", item, "Issued.")
    return t.gear(seat, "wear", item, "Suits up.")


# ---------- F1, F2, F3, F4: the damage itself ----------


def test_a_destructive_weapon_fires_ten_times_its_dice_and_no_effect() -> None:
    t = table()
    fight_on(t, {"name": "Guard", "END": 15, "STR": 15, "DEX": 15})
    t.attack("s1", "guard", "1DD", "The plasma gun.", dms=SURE)
    dmg = rolls(t, "damage")[-1]
    assert dmg["raw"] == dmg["dice_total"] == 10 * dmg["dice"][0]
    assert dmg["bonuses"] == []
    with pytest.raises(TableError, match="no stunner"):
        t.attack("s1", "guard", "1DD", "Why.", stun=True)


def test_a_stun_hit_takes_only_end_and_keeps_the_target_out_for_its_rounds() -> None:
    t = table()
    fight_on(t, {"name": "Guard", "END": 1, "STR": 9, "DEX": 9})
    t.attack("s1", "guard", "3D", "The stunner.", stun=True, dms=SURE)
    dmg = rolls(t, "damage")[-1]
    assert dmg["stun"] and set(dmg["taken"]) == {"END"} and dmg["stunned_rounds"] >= 2
    until = t.state["combat"]["stunned"]["guard"]
    assert until == 1 + dmg["stunned_rounds"]
    with pytest.raises(TableError, match="out of the fight"):
        t.attack("guard", "s1", "3D", "It tries to fire.")
    assert "stunned through round" in combat_text(t.state, gm=True)
    while t.state["combat"]["round"] <= until:
        t.next_round()
    assert "guard" not in t.state["combat"]["stunned"]
    t.attack("guard", "s1", "3D", "Back on its feet.", dms=MISS)


def test_a_lighter_second_stun_does_not_shorten_the_first() -> None:
    t = table()
    fight_on(t, {"name": "Guard", "END": 1, "STR": 9, "DEX": 9})
    t.apply_damage("guard", 10, "A full stunner burst.", stun=True)
    assert t.state["combat"]["stunned"]["guard"] == 1 + 9
    t.apply_damage("guard", 1, "A glancing second shot.", stun=True)
    assert t.state["combat"]["stunned"]["guard"] == 1 + 9


def test_a_stunned_traveller_cannot_act_until_their_rounds_pass() -> None:
    t = table()
    fight_on(t, {"name": "Guard", "attack_dm": 10})
    t.attack("guard", "s1", "6D+10", "The stunstick.", stun=True, melee=True, dms=SURE)
    assert t.out("s1") and t.body("s1").stunned == 8
    with pytest.raises(TableError, match="out of the action"):
        t.call_for_check("s1", "Star Reading", "INT", "Average", "A glance.")
    said = ""
    while t.out("s1"):
        said = t.next_round()
    assert "Back from the stun: Ines" in said


def test_the_target_chooses_dex_for_damage_past_end() -> None:
    t = table()
    t.apply_damage("s1", 10, "A beam falls.", second="DEX")
    body = t.body("s1")
    assert body.current("END") == 0 and body.current("DEX") == 8 and body.current("STR") == 7
    with pytest.raises(TableError, match="second is STR or DEX"):
        t.apply_damage("s1", 1, "Why.", second="INT")
    fight_on(t, {"name": "Guard", "END": 1, "STR": 15, "DEX": 15})
    t.attack("s1", "guard", "2D", "A shot.", dms=SURE, second="DEX")
    taken = rolls(t, "damage")[-1]["taken"]
    assert taken.get("DEX") and "STR" not in taken


# ---------- F5, F6, F7: armor worn ----------


def test_worn_armour_stops_the_hit_and_lasers_read_their_own_value() -> None:
    t = table()
    assert "armor now 4" in wear(t, "Weave")
    assert t.worn_armour("s1") == 4
    # Made to go over another suit (p95): it adds, and only against lasers.
    said = wear(t, "Mirror Coat")
    assert "armor now 4 (13 against lasers)" in said
    with pytest.raises(TableError, match="take it off first"):
        wear(t, "Char Plate")
    t.gear("s1", "take off", "Weave", "Too hot.")
    assert "armor now 1 (14 against lasers)" in wear(t, "Char Plate")
    fight_on(t, {"name": "Guard"})
    t.attack("guard", "s1", "1D", "A slug.", dms=SURE)
    assert rolls(t, "damage")[-1]["armour"] == 1
    t.attack("guard", "s1", "1D", "A laser.", dms=SURE, laser=True)
    assert rolls(t, "damage")[-1]["armour"] == 14
    # A fall is not stopped by what they wear (p76).
    t.apply_damage("s1", 2, "A slip.")
    assert rolls(t, "damage")[-1]["armour"] == 0
    assert "Wearing: Mirror Coat, Char Plate." in traveller_line(t._sheet("s1"), private=True)


def test_wear_refusals_and_a_sale_takes_the_suit_off() -> None:
    t = table()
    with pytest.raises(TableError, match="carries no"):
        t.gear("s1", "wear", "Weave", "Why.")
    with pytest.raises(TableError, match="not armor"):
        t.gear("s1", "wear", "Vacc suit", "Why.")
    with pytest.raises(TableError, match="not wearing"):
        t.gear("s1", "take off", "Weave", "Why.")
    wear(t, "Weave")
    assert "already wears" in t.gear("s1", "wear", "weave", "Again.")
    t.gear("s1", "sell", "Weave", "Sold.")
    assert t._sheet("s1")["worn"] == [] and t.worn_armour("s1") == 0


def test_armour_without_its_skill_costs_every_check() -> None:
    t = table()
    wear(t, "Hard Suit")
    t.call_for_check("s1", "Star Reading", "INT", "Average", "Reading charts in the suit.")
    assert sources(rolls(t, "check")[-1])["armor without vacc suit"] == -3
    # p94's "usual DM-3 unskilled penalty" is cut by Jack-of-all-Trades like any other (p66).
    t._sheet("s1")["lifepath"]["skills"]["base"]["jack of all trades"] = 2
    t.call_for_check("s1", "Star Reading", "INT", "Average", "Jack of all trades.")
    assert sources(rolls(t, "check")[-1])["armor without vacc suit"] == -1
    t._sheet("s1")["lifepath"]["skills"]["base"]["jack of all trades"] = 3
    t.call_for_check("s1", "Star Reading", "INT", "Average", "Jack of all trades 3.")
    assert not any(k.startswith("armor") for k in sources(rolls(t, "check")[-1]))
    del t._sheet("s1")["lifepath"]["skills"]["base"]["jack of all trades"]
    t._sheet("s1")["lifepath"]["skills"]["base"]["vacc suit"] = 1
    t.call_for_check("s1", "Star Reading", "INT", "Average", "Again.")
    assert sources(rolls(t, "check")[-1])["armor needs vacc suit 2"] == -1
    t._sheet("s1")["lifepath"]["skills"]["base"]["vacc suit"] = 2
    t.call_for_check("s1", "Star Reading", "INT", "Average", "Again.")
    assert not any(k.startswith("armor") for k in sources(rolls(t, "check")[-1]))


def test_armour_helpers() -> None:
    assert fight.required_skill("Vacc Suit 2") == ("vacc suit", 2)
    assert fight.required_skill(None) is None and fight.required_skill("Vacc Suit") is None
    assert fight.armour_skill_dm(None, None) is None
    suits = [fight.Suit("a", 4), fight.Suit("b", 6), fight.Suit("c", 0, 9, stacks=True)]
    assert fight.worn_armour(suits) == 6 and fight.worn_armour(suits, laser=True) == 15


# ---------- F8: the book's own attack options ----------


def test_the_named_attack_options_are_the_engines_dms() -> None:
    t = table()
    fight_on(t)
    t.attack("s1", "guard", "3D", "Heavy gun.", bulky="very bulky", dual=False, dms=MISS)
    assert sources(rolls(t, "attack")[-1])["very bulky weapon"] == -2  # STR 7: DM+0
    t.attack("s1", "guard", "3D", "Two pistols.", dual=True, target_moved_m=25, dms=MISS)
    got = sources(rolls(t, "attack")[-1])
    assert got["two weapons"] == -2 and got["fast-moving target"] == -2
    t.attack("s1", "guard", "3D", "Smart rounds.", smart_tl=12, target_tl=9, dms=MISS)
    assert sources(rolls(t, "attack")[-1])["smart rounds"] == 3
    t.attack("s1", "guard", "3D", "It backs away.", break_away=True, melee=True, dms=MISS)
    assert sources(rolls(t, "attack")[-1])["foe breaking away"] == 2
    t.attack("s1", "guard", "3D", "Aimed.", aim=2, laser_sight=True, dms=MISS)
    assert sources(rolls(t, "attack")[-1])["aiming"] == 3
    with pytest.raises(TableError, match="neither can aim"):
        t.attack("s1", "guard", "3D", "Why.", dual=True, aim=1)
    with pytest.raises(TableError, match="bulky is"):
        t.attack("s1", "guard", "3D", "Why.", bulky="heavy")
    with pytest.raises(TableError, match="target_tl"):
        t.attack("s1", "guard", "3D", "Why.", smart_tl=12)
    with pytest.raises(TableError, match="target_moved_m"):
        t.attack("s1", "guard", "3D", "Why.", target_moved_m="far")


def test_distance_finds_the_band_and_scope_lifts_the_hundred_meter_limit() -> None:
    t = table()
    fight_on(t)
    t.attack("s1", "guard", "3D", "Across the yard.", distance_m=150, weapon_range_m=300, dms=MISS)
    assert sources(rolls(t, "attack")[-1])["extreme range"] == -4
    t.attack(
        "s1", "guard", "3D", "Scoped.", distance_m=150, weapon_range_m=300, scope=True, aim=1,
        dms=MISS,
    )  # fmt: skip
    assert not any("range" in k for k in sources(rolls(t, "attack")[-1]))
    t.attack("s1", "guard", "3D", "Close.", distance_m=20, weapon_range_m=100, dms=MISS)
    assert sources(rolls(t, "attack")[-1])["short range"] == 1
    cases: list[tuple[dict[str, Any], str]] = [
        ({"distance_m": 5, "range_band": "short", "weapon_range_m": 50}, "not both"),
        ({"distance_m": 5}, "weapon_range_m"),
        ({"weapon_range_m": 50}, "go with distance_m"),
        ({"distance_m": -1, "weapon_range_m": 50}, "distance_m is 0"),
        ({"distance_m": 900, "weapon_range_m": 50}, "out of range"),
    ]
    for kw, match in cases:
        with pytest.raises(TableError, match=match):
            t.attack("s1", "guard", "3D", "Why.", **kw)


# ---------- F9, F10: diving for cover and Blast ----------


def test_a_dive_counts_against_every_shot_that_round_and_costs_the_divers_actions() -> None:
    t = table()
    fight_on(t, {"name": "Guard", "attack_dm": 10}, {"name": "Thug", "attack_dm": 10})
    t.attack("guard", "s1", "1D", "A shot.", reaction="dive", cover="stone wall", dms=SURE)
    assert sources(rolls(t, "attack")[-1])["target diving for cover"] == -2
    # The second shooter gets the same DM with no reaction named, and the wall's armor counts.
    t.attack("thug", "s1", "1D", "Another.", dms=MISS)
    assert sources(rolls(t, "attack")[-1])["target diving for cover"] == -2
    assert all(e["armour"] == 8 for e in rolls(t, "damage"))
    assert "reactions" not in t.state["combat"] or not t.state["combat"]["reactions"]
    with pytest.raises(TableError, match="forgoes their next actions"):
        t.attack("s1", "guard", "3D", "Return fire.")
    t.next_round()
    t.attack("s1", "guard", "3D", "Return fire.", dms=MISS)
    with pytest.raises(TableError, match="shots only"):
        t.attack("guard", "s1", "2D", "A blow.", reaction="dive", melee=True)


def test_a_diver_who_already_acted_loses_the_next_round_and_no_cover_is_only_prone() -> None:
    t = table()
    fight_on(t, {"name": "Guard", "attack_dm": 10})
    t.attack("s1", "guard", "3D", "Ines fires first.", dms=MISS)
    t.attack("guard", "s1", "2D", "Return fire.", reaction="dive", dms=MISS)
    assert sources(rolls(t, "attack")[-1])["target diving for cover"] == -1
    t.next_round()
    with pytest.raises(TableError, match="forgoes"):
        t.attack("s1", "guard", "3D", "Again.")
    # A dive no longer counts in the round after it.
    t.attack("guard", "s1", "2D", "Again.", dms=MISS)
    assert "target diving for cover" not in sources(rolls(t, "attack")[-1])
    t.next_round()
    t.attack("s1", "guard", "3D", "Now.", dms=MISS)


def test_a_blast_lands_on_everyone_caught_and_cannot_be_dodged() -> None:
    t = table()
    fight_on(
        t,
        {"name": "Guard", "END": 15, "STR": 15, "DEX": 15, "armour": 2},
        {"name": "Thug", "END": 15, "STR": 15, "DEX": 15},
    )
    t.attack("s1", "guard", "3D", "A grenade.", blast=6, extra_targets=["thug"], dms=SURE)
    hits = rolls(t, "damage")
    assert [h["target_id"] for h in hits] == ["guard", "thug"]
    assert hits[0]["raw"] == hits[1]["raw"] and [h["armour"] for h in hits] == [2, 0]
    with pytest.raises(TableError, match="dodge a Blast"):
        t.attack("s1", "guard", "3D", "Why.", blast=6, reaction="dodge")
    with pytest.raises(TableError, match="extra_targets are for a Blast"):
        t.attack("s1", "guard", "3D", "Why.", extra_targets=["thug"])
    with pytest.raises(TableError, match="once"):
        t.attack("s1", "guard", "3D", "Why.", blast=6, extra_targets=["guard"])
    with pytest.raises(TableError, match="not a blow or a burst"):
        t.attack("s1", "guard", "3D", "Why.", blast=6, fire="burst", auto=2)
    with pytest.raises(TableError, match="blast is"):
        t.attack("s1", "guard", "3D", "Why.", blast=500)


# ---------- F11, F12: Tactics and a wounded NPC ----------


def test_tactics_moves_the_whole_sides_initiative_for_the_fight() -> None:
    t = table()
    t.start_combat([{"name": "Guard"}], "Fight.", ambush="crew", tactics="s1", their_tactics=None)
    check = rolls(t, "check")[-1]
    assert check["skill"] == "Tactics (military)" and check["why"] == "Tactics as the fight opens"
    inits = {e["who"]: sources(e) for e in rolls(t, "initiative")}
    assert inits["Ines"]["Tactics"] == check["effect"] and "Tactics" in inits["Tolle"]
    assert "Tactics" not in inits["Guard"]
    assert all(c.get("first_round") in (None, 6, -6) for c in t.state["combat"]["order"])
    t2 = table()
    with pytest.raises(TableError, match="caught by an ambush"):
        t2.start_combat([{"name": "Guard"}], "Fight.", ambush="them", tactics="s1")
    with pytest.raises(TableError, match="caught by an ambush"):
        t2.start_combat([{"name": "Guard"}], "Fight.", ambush="crew", their_tactics=2)
    with pytest.raises(TableError, match="their_tactics is"):
        t2.start_combat([{"name": "Guard"}], "Fight.", their_tactics=40)
    with pytest.raises(TableError, match="tactics is a crew seat"):
        t2.start_combat([{"name": "Guard"}], "Fight.", tactics="guard")
    t2.start_combat([{"name": "Guard"}], "Fight.", their_tactics=2)
    assert rolls(t2, "check")[-1]["who"] == "Their leader"


def test_a_refused_start_combat_leaves_no_tactics_roll_behind() -> None:
    t = table()
    before, logged = list(t.transcript), list(t.roll_log)
    with pytest.raises(TableError, match="their_tactics is"):
        t.start_combat([{"name": "Guard"}], "Fight.", tactics="s1", their_tactics=40)
    with pytest.raises(TableError, match="caught by an ambush"):
        t.start_combat([{"name": "Guard"}], "Fight.", ambush="crew", tactics="s1", their_tactics=2)
    assert t.transcript == before and t.roll_log == logged


def test_an_npcs_attack_drops_with_the_dm_of_a_wounded_characteristic() -> None:
    t = table()
    fight_on(t, {"name": "Guard", "DEX": 9, "END": 1, "attack_dm": 2})
    t.apply_damage("guard", 8, "A beam falls.", second="DEX")
    t.attack("guard", "s1", "2D", "It fires, shaking.", dms=MISS)
    assert sources(rolls(t, "attack")[-1])["DEX 2 (hurt)"] == -3


# ---------- encounters F3: animals ----------


def test_an_animal_loses_hits_and_passes_the_books_thresholds() -> None:
    t = table()
    fight_on(t, {"name": "Howler", "hits": 20, "armour": 1})
    t.apply_damage("howler", 10, "Claws of a rival.")
    npc = t._npc("howler")
    assert npc["hits_now"] == 10 and npc["driven_off"] and not npc["out"]
    assert "Hits 10 of 20" in combat_text(t.state, gm=True)
    assert "may be driven off" in t._last_result()
    t.apply_damage("howler", 8, "Again.")
    assert t._npc("howler")["out"] and not t._npc("howler")["dead"]
    t.apply_damage("howler", 2, "Again.")
    assert t._npc("howler")["dead"] and not t._npc("howler")["destroyed"]
    t.apply_damage("howler", 30, "A blast.")
    assert t._npc("howler")["hits_now"] == -20 and t._npc("howler")["destroyed"]
    with pytest.raises(TableError, match="no END for stun"):
        t.apply_damage("howler", 1, "Why.", stun=True)
    with pytest.raises(TableError, match="Hits alone"):
        t.apply_damage("howler", 1, "Why.", characteristic="INT")


def test_a_refused_hazard_on_an_animal_rolls_no_dice() -> None:
    t = table()
    fight_on(t, {"name": "Howler", "hits": 20})
    before, drawn = list(t.transcript), t.rng.getstate()
    with pytest.raises(TableError, match="no END for stun"):
        t.apply_damage("howler", None, "A stun field.", dice="2D", stun=True)
    with pytest.raises(TableError, match="Hits alone"):
        t.apply_damage("howler", None, "A neurotoxin.", dice="2D", characteristic="INT")
    assert t.transcript == before and t.rng.getstate() == drawn


def test_an_attack_on_an_animal_takes_hits_less_its_armour() -> None:
    t = table()
    fight_on(t, {"name": "Howler", "hits": 40, "armour": 2})
    t.attack("s1", "howler", "3D", "A shot.", dms=SURE)
    dmg = rolls(t, "damage")[-1]
    assert dmg["armour"] == 2 and dmg["hits_left"] == 40 - dmg["points"]
    assert dmg["taken"] == {"Hits": dmg["points"]}
    assert t.roster_outcomes() == []
    with pytest.raises(TableError, match="no END for stun"):
        t.attack("s1", "howler", "3D", "A stunner.", stun=True)


def test_animal_stats_rest_and_the_roster() -> None:
    with pytest.raises(TableError, match="hits is a whole number"):
        npc_stats({"hits": 0}, "Howler")
    stats = stats_summary(npc_stats({"hits": 20}, "Howler"))
    assert stats["condition"] == "fit" and stats["hits_now"] == 20
    hurt = stats_summary({**stats, "hits_now": 5})
    assert hurt["condition"] == "badly hurt (may be driven off)"
    assert stats_summary({**stats, "hits_now": 2})["condition"] == "unconscious"
    assert stats_summary({**stats, "hits_now": -20})["condition"] == "destroyed"
    healed, said = npc_rest(hurt, 30, random.Random(1))
    assert healed["hits_now"] == 20 and "Hits now 20 of 20" in said
    with pytest.raises(TableError, match="nothing that heals"):
        npc_rest(stats, 1, random.Random(1))
    t = table()
    t.start_combat([{"name": "Howler", "stats": hurt, "roster": "howler"}], "Again.")
    assert t._npc("howler")["hits_now"] == 5
    assert t.roster_outcomes()[0]["hits_now"] == 5


# ---------- encounters F4, F5, F6: hazards ----------


def test_hazard_dice_are_the_engines_and_armour_is_not_assumed() -> None:
    t = table()
    t.apply_damage("s1", None, "A fall of four meters.", dice="2D")
    dmg = rolls(t, "damage")[-1]
    assert len(dmg["dice"]) == 2 and dmg["raw"] == sum(dmg["dice"]) and dmg["expr"] == "2D"
    with pytest.raises(TableError, match="exactly one"):
        t.apply_damage("s1", 2, "Why.", dice="1D")
    with pytest.raises(TableError, match="exactly one"):
        t.apply_damage("s1", None, "Why.")
    fight_on(t, {"name": "Guard", "armour": 5})
    t.apply_damage("guard", 4, "Off the gantry.")
    assert rolls(t, "damage")[-1]["armour"] == 0 and rolls(t, "damage")[-1]["points"] == 4


def test_a_neurotoxin_takes_int_and_a_grapple_ignores_armour() -> None:
    t = table()
    t.apply_damage("s1", 3, "Neurotoxin.", characteristic="INT")
    assert t.body("s1").current("INT") == 8 and t.body("s1").current("END") == 8
    with pytest.raises(TableError, match="Stun only comes off END"):
        t.apply_damage("s1", 1, "Why.", characteristic="INT", stun=True)
    wear(t, "Weave")
    t.apply_damage("s1", None, "Pinned and pounded.", grapple_effect=3)
    assert rolls(t, "damage")[-1]["points"] == 5 and rolls(t, "damage")[-1]["armour"] == 0
    with pytest.raises(TableError, match="ignores armor"):
        t.apply_damage("s1", None, "Why.", grapple_effect=3, armour=2)
    assert t.apply_damage("s1", None, "A weak hold.", grapple_effect=-4) == (
        "The grapple does no damage."
    )
    with pytest.raises(TableError, match="-6 to 20"):
        t.apply_damage("s1", None, "Why.", grapple_effect=-7)


def test_rads_add_up_roll_their_damage_and_take_end_for_good() -> None:
    t = table()
    said = t.apply_damage("s1", None, "A reactor leak.", rads=100)
    assert "100 in all" in said and "Nausea" in said
    assert len(rolls(t, "damage")[-1]["dice"]) == 1
    assert t.body("s1").full["END"] == 8
    t.heal("s1", "rest", "Rest it off.", days=30)
    said = t.apply_damage("s1", None, "Another leak.", rads=60)
    assert "160 in all" in said and "1 END for good" in said and "Nausea" in said
    assert t.body("s1").full["END"] == 7 and t._sheet("s1")["rads"] == 160
    assert "Lifetime rads: 160." in traveller_line(t._sheet("s1"), private=True)
    with pytest.raises(TableError, match="rads goes alone"):
        t.apply_damage("s1", 2, "Why.", rads=10)
    with pytest.raises(TableError, match="rads is the dose"):
        t.apply_damage("s1", None, "Why.", rads=0)


def test_radiation_bands() -> None:
    assert [fight.rad_dice(n) for n in (50, 51, 300, 301, 800, 801)] == [0, 1, 2, 4, 6, 8]
    assert [fight.rad_end_loss(n) for n in (150, 151, 500, 801)] == [0, 1, 2, 4]


def test_hits_thresholds() -> None:
    assert fight.Hits(36, 18).driven_off and not fight.Hits(36, 19).driven_off
    assert fight.Hits(36, 3).unconscious and not fight.Hits(36, 4).unconscious
    assert fight.Hits(36, 0).dead and fight.Hits(36, -36).destroyed


# ---------- F18: one rounding for a sale ----------


def test_a_sale_through_the_gear_tool_halves_the_whole_price() -> None:
    t = table()
    t.gear("s1", "gain", "Char Plate", "Issued.", qty=3)
    t.gear("s1", "sell", "Char Plate", "Sold off.", qty=3)
    assert t._sheet("s1")["lifepath"]["credits"] == 1000 + (75 * 3) // 2


def test_body_helpers_still_read_a_stunned_body() -> None:
    body = Characteristics.of({"STR": 7, "DEX": 7, "END": 3, "INT": 7, "EDU": 7, "SOC": 7})
    assert fight.stun(body, 5).stunned_rounds == 2
