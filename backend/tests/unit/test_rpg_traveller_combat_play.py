"""The rest of personal combat at the Traveller table (TRAVELLER_PLAN.md §5, p71-75): the
book's own attack modifiers (aim, cover, prone, a dodge or parry and what it costs the
defender), burst and full-auto fire, and opposed checks (p59). All data is invented (plan §1)."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.engine import HiddenRoll
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table as base_table

SKILLS = [
    *GOOD["skills"],
    {"id": "gun_combat", "name": "Gun Combat", "summary": "Shooting.", "pages": "43"},
    {
        "id": "melee",
        "name": "Melee",
        "summary": "Hitting.",
        "pages": "44",
        "specialities": [{"id": "blade", "name": "Blade"}],
    },
]


def table(**kw: Any) -> TravellerTable:
    t = base_table(**kw)
    t.rules = p.parse_rules_pack(pack_text(skills=SKILLS))
    return t


def fight(t: TravellerTable, **npc: Any) -> None:
    t.start_combat([{"name": "Guard", "DEX": 9, "STR": 8, "END": 15, **npc}], "Fight.")


def rolls(t: TravellerTable, kind: str) -> list[dict[str, Any]]:
    return [e for e in t.transcript if e.get("roll") == kind]


def sources(e: dict[str, Any]) -> dict[str, int]:
    return {d["source"]: d["value"] for d in e["dms"]}


def test_aim_cover_and_prone_are_the_engines_dms() -> None:
    t = table()
    fight(t)
    t.attack("s1", "guard", "3D", "Ines fires.", aim=3, cover="stone wall", prone=True)
    got = sources(rolls(t, "attack")[-1])
    assert got["aiming"] == 3 and got["target in cover"] == -2 and got["prone target"] == -1
    # Fighting from cover is the DM alone; the wall's armour is for a target hiding (p74).
    assert all(dmg["armour"] == 0 for dmg in rolls(t, "damage"))
    t2 = table()
    fight(t2, END=15, STR=15, DEX=15)
    for _ in range(4):
        sure = [{"source": "point blank", "value": 8}]
        t2.attack("s1", "guard", "3D", "At the wall.", cover="stone wall", hiding=True, dms=sure)
    assert rolls(t2, "damage") and all(dmg["armour"] == 8 for dmg in rolls(t2, "damage"))


def test_cover_and_prone_refusals() -> None:
    t = table()
    fight(t)
    with pytest.raises(TableError, match="not a kind of cover"):
        t.attack("s1", "guard", "3D", "Why.", cover="a cardboard box", hiding=True)
    with pytest.raises(TableError, match="names its cover"):
        t.attack("s1", "guard", "3D", "Why.", cover=True, hiding=True)
    with pytest.raises(TableError, match="not blows"):
        t.attack("s1", "guard", "2D", "Why.", cover=True, melee=True)
    with pytest.raises(TableError, match="aim is"):
        t.attack("s1", "guard", "3D", "Why.", aim=7)
    with pytest.raises(TableError, match="auto is"):
        t.attack("s1", "guard", "3D", "Why.", auto=-1)
    with pytest.raises(TableError, match="Aim is thrown away"):
        t.attack("s1", "guard", "3D", "Why.", aim=2, fire="burst", auto=3)
    with pytest.raises(TableError, match="Auto trait"):
        t.attack("s1", "guard", "3D", "Why.", fire="burst")
    with pytest.raises(TableError, match="not blows"):
        t.attack("s1", "guard", "2D", "Why.", fire="burst", auto=2, melee=True)


def test_a_dodge_costs_the_attacker_and_then_the_defender() -> None:
    t = table()
    fight(t)
    t.attack("s1", "guard", "3D", "Ines fires.", reaction="dodge")
    assert sources(rolls(t, "attack")[-1])["target dodging"] == -1  # DEX 9: DM+1
    t.attack("guard", "s1", "3D", "The guard fires back.")
    assert sources(rolls(t, "attack")[-1])["reactions taken"] == -1
    # Paid once: the next action is clear.
    t.attack("guard", "s1", "3D", "Again.")
    assert "reactions taken" not in sources(rolls(t, "attack")[-1])


def test_a_traveller_dodges_with_athletics_and_parries_with_melee() -> None:
    t = table()
    skills = t.seat("s1")["sheet"]["lifepath"]["skills"]
    skills["specialities"]["athletics"] = {"dexterity": 2}
    skills["specialities"]["melee"] = {"blade": 3}
    fight(t, melee=1)
    t.attack("guard", "s1", "3D", "A shot.", reaction="dodge")
    assert sources(rolls(t, "attack")[-1])["target dodging"] == -2
    t.attack("guard", "s1", "2D", "A blow.", reaction="parry", melee=True)
    assert sources(rolls(t, "attack")[-1])["target parrying"] == -3
    # Ines pays for both reactions on her own next action.
    t.call_for_check("s1", "Star Reading", "INT", "Average", "A glance at the stars.")
    assert sources(rolls(t, "check")[-1])["reactions taken"] == -2
    t.attack("s1", "guard", "2D", "Ines swings.", reaction="parry", melee=True)
    assert sources(rolls(t, "attack")[-1])["target parrying"] == -1


def test_reaction_refusals() -> None:
    t = table()
    fight(t)
    with pytest.raises(TableError, match="dodge, parry or dive"):
        t.attack("s1", "guard", "3D", "Why.", reaction="duck")
    with pytest.raises(TableError, match="dodge a shot"):
        t.attack("s1", "guard", "3D", "Why.", reaction="parry")
    # A pistol in close combat can be knocked aside (p73).
    t.attack("s1", "guard", "3D-3", "Point blank.", reaction="parry", range_band="close combat")
    assert "target parrying" in sources(rolls(t, "attack")[-1])
    t.state["combat"]["npcs"][0]["out"] = True
    with pytest.raises(TableError, match="cannot react"):
        t.attack("s1", "guard", "3D", "Why.", reaction="dodge")


def test_a_burst_adds_auto_to_the_damage() -> None:
    t = table()
    fight(t, END=15, STR=15, DEX=15)
    t.attack("s1", "guard", "3D", "Ines rakes the doorway.", fire="burst", auto=3, dms=[])
    hits = [r for r in rolls(t, "attack") if r["outcome"].endswith("success")]
    for dmg in rolls(t, "damage"):
        assert {"source": "burst fire", "value": 3} in dmg["bonuses"]
    assert len(rolls(t, "attack")) == 1 and len(rolls(t, "damage")) == len(hits)


def test_full_auto_is_auto_attacks_until_the_target_drops() -> None:
    t = table()
    fight(t, END=15, STR=15, DEX=15)
    t.attack("s1", "guard", "1D", "Ines empties the magazine.", fire="full auto", auto=3)
    assert len(rolls(t, "attack")) == 3
    # NPCs fire full auto too, and stop once the target is down.
    t2 = table()
    t2.start_combat([{"name": "Gunner", "attack_dm": 10}], "Fight.")
    t2.attack("gunner", "s1", "4D", "The gunner opens up.", fire="full auto", auto=4)
    shots = rolls(t2, "attack")
    assert 1 <= len(shots) <= 4
    if len(shots) < 4:
        assert t2.out("s1")


def test_the_owners_full_auto_waits_on_his_dice_each_time() -> None:
    t = table()
    fight(t, END=15, STR=15, DEX=15)
    t.attack("s2", "guard", "1D", "Tolle fires.", fire="full auto", auto=2)
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[1, 1]))
    assert t.pending is not None and t.pending["attack"]["left"] == 0
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[1, 1]))
    assert t.pending is None and len(rolls(t, "attack")) == 2


def test_an_opposed_check_against_someone_else() -> None:
    t = table()
    said = t.opposed_check("s1", "Star Reading", "INT", "Customs officer", "A forged log.")
    first, theirs = rolls(t, "check")[-2:]
    assert theirs["who"] == "Customs officer" and theirs["picked_by"] == "engine"
    result = next(e for e in reversed(t.transcript) if e.get("kind") == "opposed")["detail"]
    assert result["a"] == "Ines" and result["b"] == "Customs officer"
    if first["effect"] == theirs["effect"]:
        assert result["winner"] is None and "tie" in said
    else:
        assert result["winner"] in ("Ines", "Customs officer") and "beats" in said


def test_an_opposed_check_against_the_owners_traveller_waits_on_him() -> None:
    t = table()
    said = t.opposed_check(
        "s1",
        "Star Reading",
        "INT",
        "s2",
        "An arm wrestle in the galley.",
        opponent_skill="none",
        opponent_characteristic="STR",
    )
    assert "Tolle rolls against it" in said and t.pending is not None
    assert t.pending["seat"] == "s2" and "Against Ines" in t.pending["why"]
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    result = next(e for e in reversed(t.transcript) if e.get("kind") == "opposed")["detail"]
    assert result["a"] == "Ines" and result["b"] == "Tolle"
    assert result["b_effect"] == 12 + 1 - 8  # STR DM+1, no skill named
    assert result["winner"] in ("Ines", "Tolle", None)


def test_the_owner_opposes_someone_else_with_his_own_dice() -> None:
    t = table()
    said = t.opposed_check("s2", "none", "DEX", "Guard", "A dash past him.", opponent_dm=-6)
    assert "Wait for the roll" in said and t.pending is not None
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    result = next(e for e in reversed(t.transcript) if e.get("kind") == "opposed")["detail"]
    assert result["a"] == "Tolle" and result["winner"] == "Tolle"


def test_opposed_check_refusals() -> None:
    t = table()
    with pytest.raises(TableError, match="Name the opponent"):
        t.opposed_check("s1", "none", "DEX", " ", "Why.")
    with pytest.raises(TableError, match="themself"):
        t.opposed_check("s1", "none", "DEX", "s1", "Why.")
    with pytest.raises(TableError, match="opponent_characteristic"):
        t.opposed_check("s1", "none", "DEX", "s2", "Why.")
    with pytest.raises(TableError, match="opponent_dm"):
        t.opposed_check("s1", "none", "DEX", "Guard", "Why.", opponent_dm=11)
    with pytest.raises(TableError, match="no skill"):
        t.opposed_check(
            "s1",
            "none",
            "DEX",
            "s2",
            "Why.",
            opponent_skill="Juggling",
            opponent_characteristic="DEX",
        )
    with pytest.raises(TableError):
        t.opposed_check("s1", "none", "DEX", "s2", "Why.", opponent_characteristic="LUCK")
    t.seat("s2")["sheet"]["dead"] = True
    with pytest.raises(TableError, match="out of the action"):
        t.opposed_check("s1", "none", "DEX", "s2", "Why.", opponent_characteristic="DEX")


def test_a_refused_call_neither_charges_nor_pays_a_reaction() -> None:
    t = table()
    fight(t)
    with pytest.raises(TableError):
        t.attack("gaurd", "s1", "3D", "A typo.", reaction="dodge")
    with pytest.raises(TableError, match="Say why"):
        t.attack("s1", "guard", "3D", " ", reaction="dodge")
    assert not t.state["combat"].get("reactions")
    t.attack("guard", "s1", "3D", "A shot.", reaction="dodge")
    with pytest.raises(TableError):
        t.call_for_check("s1", "none", "LUCK", "Average", "A bad characteristic.")
    assert t.state["combat"]["reactions"] == {"s1": 1}
    t.call_for_check("s1", "none", "DEX", "Average", "A real one.")
    assert sources(rolls(t, "check")[-1])["reactions taken"] == -1
    assert not t.state["combat"]["reactions"]


def test_each_full_auto_attack_is_dodged_and_paid_for() -> None:
    t = table()
    fight(t, END=15, STR=15, DEX=15)
    t.attack("s1", "guard", "1D", "Ines sprays.", fire="full auto", auto=3, reaction="dodge")
    shots = rolls(t, "attack")
    assert len(shots) == 3 and all("target dodging" in sources(x) for x in shots)
    assert t.state["combat"]["reactions"] == {"guard": 3}
    t2 = table()
    t2.start_combat([{"name": "Gunner", "attack_dm": -6}], "Fight.")
    t2.attack(
        "gunner", "s1", "1D", "The gunner sprays.", fire="full auto", auto=3, reaction="dodge"
    )
    shots = rolls(t2, "attack")
    assert len(shots) == 3 and all("target dodging" in sources(x) for x in shots)
    assert t2.state["combat"]["reactions"] == {"s1": 3}


def test_full_auto_stops_when_the_fight_has_ended() -> None:
    t = table()
    fight(t, END=15, STR=15, DEX=15)
    t.attack("s2", "guard", "1D", "Tolle fires.", fire="full auto", auto=3)
    t.end_combat("The guard surrenders.")
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[1, 1]))
    assert t.pending is None and len(rolls(t, "attack")) == 1
