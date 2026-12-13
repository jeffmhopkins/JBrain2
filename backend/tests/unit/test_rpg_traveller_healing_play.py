"""Healing at the Traveller table by the book (TRAVELLER_PLAN.md §5, p78-79): first aid and
surgery run the medic's own Medic check and heal by its Effect, care and rest go day by day on
the engine's dice and move the clock, and an unconscious Traveller comes round on END checks.
All data is invented (plan §1)."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.engine import HiddenRoll
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller import play
from jbrain.rpg.traveller import referee as ref
from jbrain.rpg.traveller.play import TravellerTable
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table as base_table

MEDIC = {"id": "medic", "name": "Medic", "summary": "Patching people up.", "pages": "42"}


def table(**kw: Any) -> TravellerTable:
    t = base_table(**kw)
    t.rules = p.parse_rules_pack(pack_text(skills=[*GOOD["skills"], MEDIC]))
    t.seat("s1")["sheet"]["lifepath"]["skills"]["base"]["medic"] = 2
    return t


def hurt(t: TravellerTable, seat: str, **lost: int) -> None:
    body = t.body(seat)
    for k, v in lost.items():
        body.lose(k, v)
    t._put_body(seat, body)


def heals(t: TravellerTable) -> list[dict[str, Any]]:
    return [e["detail"] for e in t.transcript if e.get("kind") == "heal"]


def picked(t: TravellerTable, faces: list[int]) -> HiddenRoll:
    return HiddenRoll(t.deal().boards, zero_pool=False, picked=faces)


def test_first_aid_is_the_medics_check_and_heals_its_effect() -> None:
    t = table()
    hurt(t, "s2", END=6, STR=2)
    # The persona medic rolls at once; Medic 2 and EDU 9 (+1) on top of the dice.
    said = t.heal("s2", "first aid", "Ines binds the cut.", medic="s1", favour=["STR"])
    check = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    assert check["skill"] == "Medic" and check["characteristic"] == "EDU"
    assert check["treat"] == "first aid" and check["target_name"] == "Tolle"
    assert [dm["value"] for dm in check["dms"]] == [1, 2]
    done = heals(t)[-1]
    assert done["method"] == "first aid" and done["by"] == "Ines"
    effect = check["effect"]
    restored = sum(done["healed"].values())
    assert restored == (max(0, effect) if check["outcome"].endswith("success") else 0)
    if restored:
        # STR was asked for first, so it heals before END gets anything.
        assert list(done["healed"])[0] == "STR"
    assert "UPP now" in said and "Tolle" in said


def test_first_aid_by_the_owner_waits_on_his_dice_then_heals() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=6)
    said = t.heal("s2", "first aid", "Ines kneels by Tolle.", medic="s1")
    assert "Wait for the roll" in said
    assert t.pending is not None and t.pending["treat"]["patient"] == "s2"
    t.finish_pick(picked(t, [6, 5]))  # 11 + 3 = 14: Effect 6
    assert heals(t)[-1]["healed"] == {"END": 6} and t.body("s2").current("END") == 9


def test_first_aid_refusals() -> None:
    t = table()
    with pytest.raises(TableError, match="no wounds"):
        t.heal("s2", "first aid", "Why.", medic="s1")
    hurt(t, "s2", END=2)
    with pytest.raises(TableError, match="Name the medic"):
        t.heal("s2", "first aid", "Why.")
    with pytest.raises(TableError, match="favour"):
        t.heal("s2", "first aid", "Why.", medic="s1", favour=["INT"])
    with pytest.raises(TableError, match="each once"):
        t.heal("s2", "first aid", "Why.", medic="s1", favour=["END", "end"])
    with pytest.raises(TableError, match="Surgery is for"):
        t.heal("s2", "surgery", "Why.", medic="s1")


def test_failed_surgery_costs_the_patient_and_can_kill() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=9, STR=8, DEX=5)  # STR 1, DEX 1, END 0
    t.heal("s2", "surgery", "On the galley table.", medic="s1")
    t.finish_pick(picked(t, [1, 1]))  # 2 + 3 = 5 against 8: Effect -3, a loss of 6
    done = heals(t)[-1]
    assert done["method"] == "surgery" and sum(done["healed"].values()) == -2
    assert done["dead"] and t.seat("s2")["sheet"]["dead"]


def test_good_surgery_heals_like_first_aid() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=3, STR=1, DEX=1)
    t.heal("s2", "surgery", "In the sickbay.", medic="s1")
    t.finish_pick(picked(t, [5, 5]))  # 13: Effect 5
    assert sum(heals(t)[-1]["healed"].values()) == 5 and not t.body("s2").damaged()


def test_medical_care_runs_day_by_day_and_moves_the_clock() -> None:
    t = table()
    hurt(t, "s2", END=6, INT=2)
    # 3 + END DM (9 less 6 is 3: DM -1) + doctor's Medic 2 = 4 a day.
    said = t.heal("s2", "medical care", "The station sickbay.", days=10, doctor="s1")
    done = heals(t)[-1]
    assert done == {**done, "days": 2, "by": "Ines", "healed": {"END": 6, "INT": 2}}
    assert t.state["time"]["seconds"] == 2 * 86_400 and "2 day(s)" in said
    hurt(t, "s2", END=1)
    t.heal("s2", "medical care", "A clinic.", doctor_medic=-3)
    assert heals(t)[-1]["by"] == "the doctor"


def test_medical_care_refusals() -> None:
    t = table()
    with pytest.raises(TableError, match="nothing that heals"):
        t.heal("s2", "medical care", "Why.", doctor="s1")
    hurt(t, "s2", END=1)
    with pytest.raises(TableError, match="Name the doctor"):
        t.heal("s2", "medical care", "Why.")
    with pytest.raises(TableError, match="-3 to 6"):
        t.heal("s2", "medical care", "Why.", doctor_medic=9)
    with pytest.raises(TableError, match="own doctor"):
        t.heal("s2", "medical care", "Why.", doctor="s2")
    with pytest.raises(TableError, match="days"):
        t.heal("s2", "medical care", "Why.", doctor="s1", days=31)
    hurt(t, "s2", STR=1, DEX=1)
    with pytest.raises(TableError, match="surgery comes before"):
        t.heal("s2", "medical care", "Why.", doctor="s1")
    t.state["combat"] = {"npcs": []}
    with pytest.raises(TableError, match="end the fight"):
        t.heal("s2", "rest", "Why.")


def test_natural_rest_rolls_a_die_a_day() -> None:
    t = table()
    hurt(t, "s2", END=8)
    said = t.heal("s2", "rest", "Bunks down for the week.", days=7)
    done = heals(t)[-1]
    assert done["method"] == "rest" and done["healed"] == {"END": 8}
    assert len(done["dice"]) == done["days"] and t.state["time"]["seconds"] == done["days"] * 86_400
    assert "recovers 8 END" in said


def test_rest_without_surgery_worsens_a_weak_patient() -> None:
    t = table()
    # END 1 is DM-2: with all three hurt, rest takes points instead of giving them.
    hurt(t, "s2", END=8, STR=1, DEX=1)
    said = t.heal("s2", "rest", "Left in a bunk.", days=30)
    assert t.seat("s2")["sheet"]["dead"] and "has died" in said
    assert heals(t)[-1]["dead"] and heals(t)[-1]["dice"] == []


def test_waking_up_is_an_end_check_a_minute() -> None:
    t = table()
    hurt(t, "s2", END=9, STR=9)
    assert t.out("s2")
    with pytest.raises(TableError, match="not unconscious"):
        t.heal("s1", "wake", "Why.")
    said = t.heal("s2", "wake", "Tolle stirs on the deck.")
    done = heals(t)[-1]
    assert done["woke"] and "comes round" in said and not t.out("s2")
    assert t.state["time"]["seconds"] == done["minutes"] * 60
    # Hurt again while a characteristic is still 0, he goes back under.
    t.apply_damage("s2", 1, "A kick.")
    assert t.out("s2")
    # Healed off 0, the flag goes.
    t = table()
    hurt(t, "s2", END=9, STR=9)
    t.seat("s2")["sheet"]["awake"] = True
    t.heal("s2", "rest", "Sleeps it off.", days=30)
    assert "awake" not in t.seat("s2")["sheet"] and not t.body("s2").damaged()


def test_waking_gets_easier_each_minute() -> None:
    t = table()
    hurt(t, "s2", END=9, STR=9)
    t.rng.randint = lambda a, b: 1  # type: ignore[method-assign]
    # Snake eyes every minute: 2, END 0's DM-3 and +1 a failure reach 8 on the tenth try.
    said = t.heal("s2", "wake", "Out cold.")
    assert "after 10 minute(s)" in said and heals(t)[-1]["minutes"] == 10


def test_the_helpers_words() -> None:
    assert play._points({"END": 2, "STR": -1}) == "recovers 2 END and loses 1 STR"
    assert play._points({}) == "recovers nothing"


def test_a_woken_traveller_reads_awake_everywhere() -> None:
    t = table()
    hurt(t, "s1", END=8, STR=7)
    hurt(t, "s2", END=9, STR=9)
    assert ref._all_down(t.state)
    t.heal("s2", "wake", "Tolle stirs.")
    assert not ref._all_down(t.state)
    line = play.traveller_line(t.seat("s2")["sheet"], private=False)
    assert "awake, badly hurt" in line


def test_first_aid_once_per_injury() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=6)
    t.heal("s2", "first aid", "Ines kneels by Tolle.", medic="s1")
    t.finish_pick(picked(t, [1, 1]))  # a failure still uses the attempt
    with pytest.raises(TableError, match="has had first aid"):
        t.heal("s2", "first aid", "Again.", medic="s1")
    t.apply_damage("s2", 1, "A new cut.")
    t.heal("s2", "first aid", "The new cut.", medic="s1")
    assert t.pending is not None


def test_treating_the_dead_heals_nothing() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=6)
    t.heal("s2", "first aid", "Ines kneels by Tolle.", medic="s1")
    t.seat("s2")["sheet"]["dead"] = True
    t.finish_pick(picked(t, [6, 6]))
    assert heals(t)[-1]["healed"] == {}


def test_days_of_rest_clear_stun_too() -> None:
    t = table()
    hurt(t, "s2", END=2)
    t.apply_damage("s2", 3, "A stunner.", stun=True)
    t.heal("s2", "rest", "Two days in a bunk.", days=2)
    assert heals(t)[-1]["healed"]["END (stun)"] == 3 and t.body("s2").stunned == 0


def test_a_woken_patient_goes_under_when_treatment_hurts() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=9, STR=6, DEX=3)  # STR 3, DEX 3, END 0
    t.seat("s2")["sheet"]["awake"] = True
    t.heal("s2", "surgery", "On the galley table.", medic="s1")
    t.finish_pick(picked(t, [1, 2]))  # Effect -2: a loss of 5
    assert "awake" not in t.seat("s2")["sheet"]
    t = table()
    hurt(t, "s2", END=9, STR=8, DEX=1)
    t.seat("s2")["sheet"]["awake"] = True
    t.heal("s2", "rest", "A bunk, no doctor.", days=1)
    assert "awake" not in t.seat("s2")["sheet"]


def test_stun_leaves_first_aid_standing() -> None:
    t = table()
    hurt(t, "s2", END=4)
    t.heal("s2", "first aid", "A bandage.", medic="s1")
    t.apply_damage("s2", 1, "A stunner.", stun=True)
    with pytest.raises(TableError, match="has had first aid"):
        t.heal("s2", "first aid", "Again.", medic="s1")


def test_a_medikit_adds_its_tl_dm_to_first_aid() -> None:
    t = table()
    hurt(t, "s2", END=4)
    t.heal("s2", "first aid", "Ines opens her kit.", medic="s1", medikit_tl=12)
    check = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    assert check["dms"][-1] == {"source": "TL12 medikit", "value": 2}
    t2 = table()
    hurt(t2, "s2", END=4)
    t2.heal("s2", "first aid", "An old kit.", medic="s1", medikit_tl=8)
    check = next(e for e in reversed(t2.transcript) if e.get("roll") == "check")
    assert [dm["source"] for dm in check["dms"]] == ["EDU 9", "Medic 2"]
    t3 = table()
    hurt(t3, "s2", END=4)
    # A model's tool call can carry the TL as text; it reads the same as the number.
    t3.heal("s2", "first aid", "Her kit.", medic="s1", medikit_tl=" 12 ")
    check = next(e for e in reversed(t3.transcript) if e.get("roll") == "check")
    assert check["dms"][-1] == {"source": "TL12 medikit", "value": 2}


def test_surgery_on_an_implant_ahead_of_the_facility_takes_the_gap_as_a_dm() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=3, STR=1, DEX=1)
    t.heal("s2", "surgery", "A TL10 clinic.", medic="s1", facility_tl=10, implant_tl=13)
    assert t.pending is not None
    assert t.pending["dms"][-1] == {"source": "TL13 implant, TL10 facility", "value": -3}


def test_a_hospital_bills_surgery_and_care_from_the_patients_credits() -> None:
    t = table(s1="owner", s2="persona")
    hurt(t, "s2", END=3, STR=1, DEX=1)
    t.heal("s2", "surgery", "The starport hospital.", medic="s1", facility_tl=10, billed=True)
    t.finish_pick(picked(t, [5, 5]))
    done = heals(t)[-1]
    paid = 1000 - t.seat("s2")["sheet"]["lifepath"]["credits"]
    # 1D x Cr50 x TL10, as much as the Cr1,000 on hand covers.
    assert paid in (500, 1000) and done["bill"].startswith("TL10 surgery")
    t.seat("s2")["sheet"]["lifepath"]["credits"] = 30
    hurt(t, "s2", END=4)
    said = t.heal(
        "s2", "medical care", "A week's stay.", doctor_medic=2, facility_tl=12, billed=True
    )
    days = heals(t)[-1]["days"]
    owed = round(100 * 12 * days / 30) - 30
    assert t.seat("s2")["sheet"]["lifepath"]["credits"] == 0
    assert f"Cr{owed:,} still owed" in said


def test_medical_extras_are_refused_where_the_book_does_not_put_them() -> None:
    t = table()
    hurt(t, "s2", END=4)
    with pytest.raises(TableError, match="first aid"):
        t.heal("s2", "medical care", "Why.", doctor="s1", medikit_tl=12)
    with pytest.raises(TableError, match="facility_tl"):
        t.heal("s2", "surgery", "Why.", medic="s1", implant_tl=12)
    with pytest.raises(TableError, match="for surgery"):
        t.heal("s2", "first aid", "Why.", medic="s1", implant_tl=12, facility_tl=10)
    with pytest.raises(TableError, match="bills"):
        t.heal("s2", "first aid", "Why.", medic="s1", billed=True)
    with pytest.raises(TableError, match="bills"):
        t.heal("s2", "medical care", "Why.", doctor="s1", billed=True)
    with pytest.raises(TableError, match="Tech Level"):
        t.heal("s2", "first aid", "Why.", medic="s1", medikit_tl=40)
