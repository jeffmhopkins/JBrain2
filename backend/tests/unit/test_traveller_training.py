"""Training between adventures (`training.py`): eight-week study periods, each closed by an
Average EDU check, as many won periods as the new level, one skill at a time, the lifelong skill
limits; taken on the finished sheet with the owner's dice and at the table through the referee's
`study`. All data is invented (TRAVELLER_PLAN.md §1)."""

from __future__ import annotations

import random
from typing import Any

import pytest

from jbrain.rpg.engine import HiddenRoll, RuleError
from jbrain.rpg.table import TableError
from jbrain.rpg.traveller import creation, training
from jbrain.rpg.traveller import pack as p
from jbrain.rpg.traveller.careers import rules_from_rules_pack
from jbrain.rpg.traveller.characteristics import Characteristics
from jbrain.rpg.traveller.lifepath import Lifepath, Step
from jbrain.rpg.traveller.lifepath import from_dict as path_from_dict
from jbrain.rpg.traveller.play import TravellerTable
from jbrain.rpg.traveller.skills import Skills
from tests.unit.test_rpg_traveller_pack import GOOD
from tests.unit.test_rpg_traveller_pack import text as pack_text
from tests.unit.test_rpg_traveller_play import table as base_table
from tests.unit.test_rpg_traveller_play import traveller

# The shared fixture's career is only a named entry; creation's rules want a whole one.
SKILLS = [
    *GOOD["skills"],
    {"id": "admin", "name": "Admin", "summary": "Forms.", "pages": "42"},
    {"id": "carouse", "name": "Carouse", "summary": "Parties.", "pages": "43"},
]
PACK = p.parse_rules_pack(pack_text(careers=[], skills=SKILLS))
RULES = rules_from_rules_pack(PACK)
WIN = [6, 6]
LOSE = [1, 1]


def made(**chars: int) -> Lifepath:
    sheet = traveller("Ines", {"STR": 7, "DEX": 7, "END": 7, "INT": 7, "EDU": 8, "SOC": 7, **chars})
    return path_from_dict(sheet["lifepath"], RULES)


def body(int_: int = 7, edu: int = 8) -> Characteristics:
    return Characteristics.of({"STR": 7, "DEX": 7, "END": 7, "INT": int_, "EDU": edu, "SOC": 7})


# ---------- the rule ----------


def test_a_level_takes_as_many_won_periods_as_itself_and_level_0_takes_one() -> None:
    assert [training.periods_needed(n) for n in (0, 1, 2, 3)] == [1, 1, 2, 3]


def test_study_aims_one_level_up_and_a_speciality_waits_for_level_0() -> None:
    held = Skills(base={"star reading": 2, "hull welding": 0}, specialities={})
    assert training.next_level(held, "star reading", None) == 3
    assert training.next_level(held, "carouse", None) == 0
    assert training.next_level(held, "hull welding", "arc") == 1
    with pytest.raises(RuleError, match="level 0 first"):
        training.next_level(held, "pilot", "small craft")
    spec = Skills(base={"hull welding": 0}, specialities={"hull welding": {"arc": 2}})
    assert training.next_level(spec, "hull welding", "arc") == 3


def test_a_profession_speciality_leaves_profession_0_still_to_learn() -> None:
    held = Skills(specialities={"profession": {"belter": 1}})
    assert training.next_level(held, "profession", None) == 0
    with pytest.raises(RuleError, match="level 0 first"):
        training.next_level(held, "profession", "hydroponics")
    assert training.next_level(held, "profession", "belter") == 2


def test_a_course_is_refused_past_the_top_the_limits_or_without_its_speciality() -> None:
    with pytest.raises(RuleError, match="Choose a specialty"):
        training.plan(Skills(base={"pilot": 0}), body(), "pilot", None, specialised=True)
    top = Skills(base={"star reading": 6})
    with pytest.raises(RuleError, match="highest level"):
        training.plan(top, body(), "star reading", None, specialised=False)
    # 3 x (2 + 2) = 12 levels in all, already held.
    full = Skills(base={"star reading": 6, "admin": 5, "carouse": 1})
    with pytest.raises(RuleError, match="skill limits"):
        training.plan(full, body(2, 2), "admin", None, specialised=False)
    # A new skill at 0 adds no level, so the limits never block it.
    got = training.plan(full, body(2, 2), "medic", None, specialised=False)
    assert got == {
        "skill": "medic",
        "level": 0,
        "weeks": 0,
        "periods": 0,
        "needed": 1,
        "characteristic": "EDU",
    }


def test_weeks_fill_one_period_at_a_time_and_its_check_comes_before_more() -> None:
    state = {"skill": "admin", "level": 1, "weeks": 5, "periods": 0, "needed": 1}
    got, used = training.add_weeks(state, 10)
    assert (got["weeks"], used) == (8, 3) and training.due(got)
    with pytest.raises(RuleError, match="roll its EDU check"):
        training.add_weeks(got, 1)
    for bad in (0, 53, True, "2", 1.5):
        with pytest.raises(RuleError, match="whole number"):
            training.add_weeks(state, bad)
    with pytest.raises(RuleError, match="No skill"):
        training.add_weeks(None, 1)
    with pytest.raises(RuleError, match="not over"):
        training.settle(state, True)


def test_a_lost_period_is_spent_and_a_won_one_counts() -> None:
    state = {"skill": "admin", "level": 2, "weeks": 8, "periods": 0, "needed": 2}
    lost, done = training.settle(state, False)
    assert lost == {**state, "weeks": 0} and not done
    won, done = training.settle({**state, "periods": 1}, True)
    assert won is None and done


def test_the_view_shows_the_period_the_check_and_the_room_left() -> None:
    state = {"skill": "admin", "level": 1, "weeks": 3, "periods": 0, "needed": 1}
    shown = training.view(state, body(), Skills(base={"admin": 0, "star reading": 2}))
    assert shown == {
        "skill": "admin",
        "level": 1,
        "weeks": 3,
        "period_weeks": 8,
        "periods": 0,
        "needed": 1,
        "due": False,
        "characteristic": "EDU",
        "target": 8,
        "dm": 0,
        "room": 43,
    }
    assert training.view(None, body(), Skills()) is None


# ---------- on the lifepath ----------


def test_a_finished_traveller_trains_a_skill_to_its_next_level() -> None:
    path = made()
    path.train("Star Reading")
    assert path.training == {
        "skill": "star reading",
        "level": 3,
        "weeks": 0,
        "periods": 0,
        "needed": 3,
        "characteristic": "EDU",
    }
    for period in range(3):
        assert path.study(8) == 8
        assert path.study_check(WIN)
        if period < 2:
            assert path.skills.base["star reading"] == 2
    assert path.skills.base["star reading"] == 3 and path.training is None
    whats = [e["what"] for e in path.log]
    assert whats[0] == "training" and whats[-1] == "trained"
    assert whats.count("study check") == 3
    check = next(e for e in path.log if e["what"] == "study check")
    assert check["target"] == 8 and check["dms"] == [{"source": "EDU 8", "value": 0}]


def test_a_failed_check_spends_the_period() -> None:
    path = made()
    path.train("Admin")
    path.study(8)
    assert not path.study_check(LOSE)
    assert path.training == {
        "skill": "admin",
        "level": 0,
        "weeks": 0,
        "periods": 0,
        "needed": 1,
        "characteristic": "EDU",
    }
    with pytest.raises(RuleError, match="not over"):
        path.study_check(WIN)


def test_a_speciality_is_named_from_the_pack_and_trained_past_0() -> None:
    path = made()
    path.train("Hull Welding")
    path.study(8)
    path.study_check(WIN)
    assert path.skills.base["hull welding"] == 0
    with pytest.raises(RuleError, match="Choose a specialty"):
        path.train("Hull Welding")
    with pytest.raises(RuleError, match="specialties are"):
        path.train("Hull Welding", "laser")
    path.train("Hull Welding (cold)")
    path.study(8)
    path.study_check(WIN)
    assert path.skills.specialities["hull welding"] == {"cold": 1}
    with pytest.raises(RuleError, match="no specialties"):
        path.train("Star Reading", "deep")


def test_only_a_skill_the_pack_lists_is_trained_and_another_drops_the_first() -> None:
    path = made()
    with pytest.raises(RuleError, match="no skill 'Basket Weaving'"):
        path.train("Basket Weaving")
    with pytest.raises(RuleError, match="Name the skill"):
        path.train(" ")
    path.train("Star Reading")
    path.study(5)
    path.train("Admin")
    assert path.training is not None and path.training["weeks"] == 0
    assert path.log[-1] == {
        "term": 1,
        "what": "training",
        "skill": "admin",
        "level": 0,
        "dropped": "star reading",
    }
    path.stop_training()
    assert path.training is None and path.log[-1]["what"] == "training stopped"
    with pytest.raises(RuleError, match="No skill"):
        path.stop_training()


def test_training_waits_for_a_made_traveller_with_nothing_open() -> None:
    path = made()
    path.step = Step.TERM
    with pytest.raises(RuleError, match="once the Traveller is made"):
        path.train("Admin")
    path.step = Step.DONE
    path.pending = [{"kind": "event", "source": "an event"}]
    with pytest.raises(RuleError, match="Resolve this first"):
        path.train("Admin")


def test_the_limits_win_over_a_level_whose_room_is_gone() -> None:
    path = made(INT=2, EDU=2)
    path.skills = Skills(base={"star reading": 0, "admin": 6, "carouse": 5})
    path.train("Star Reading")
    path.study(8)
    path.skills.base["medic"] = 1
    with pytest.raises(RuleError, match="no room"):
        path.study_check(WIN)
    # A check made at the table lands anyway: the period is spent, the level lost.
    assert not path.study_result(True)
    assert path.skills.base["star reading"] == 0
    assert path.log[-1]["what"] == "skill gain lost to the limits"


# ---------- on the sheet (creation's steps) ----------


def sheet() -> dict[str, Any]:
    return traveller("Ines", {"STR": 7, "DEX": 7, "END": 7, "INT": 7, "EDU": 8, "SOC": 7})


def test_the_sheet_trains_with_the_owner_s_own_dice() -> None:
    s = sheet()
    rng = random.Random(4)
    creation.act(s, RULES, "train", {"skill": "Admin"}, own_dice=True, rng=rng)
    creation.act(s, RULES, "study", {"weeks": 8}, own_dice=True, rng=rng)
    shown = creation.view(s, RULES, PACK)["training"]
    assert shown["due"] and shown["skill"] == "admin" and shown["weeks"] == 8
    dealt = creation.act(s, RULES, "study_check", {}, own_dice=True, rng=rng)
    assert dealt["roll"]["dice"] == 2 and dealt["roll"]["action"] == "study_check"
    boards = s["roll"]["boards"]
    six = [b.index(6) for b in boards]
    creation.pick(s, RULES, six[0])
    out = creation.pick(s, RULES, six[1])
    assert out["done"] and s["lifepath"]["skills"]["base"]["admin"] == 0
    assert s["lifepath"]["training"] is None
    assert creation.view(s, RULES, PACK)["training"] is None


def test_the_sheet_refuses_a_study_check_before_any_die_is_dealt() -> None:
    s = sheet()
    rng = random.Random(4)
    creation.act(s, RULES, "train", {"skill": "Admin"}, own_dice=False, rng=rng)
    with pytest.raises(RuleError, match="not over"):
        creation.act(s, RULES, "study_check", {}, own_dice=True, rng=rng)
    assert s["roll"] is None
    creation.act(s, RULES, "study", {"weeks": 8}, own_dice=False, rng=rng)
    creation.act(s, RULES, "study_check", {}, own_dice=False, rng=rng)
    assert s["lifepath"]["log"][-1]["what"] in ("trained", "study check")


def test_the_finished_screen_opens_the_training_boxes() -> None:
    glossary = [
        {"id": "training", "term": "Training", "kind": "rule", "summary": "Study.", "pages": "9"},
        {
            "id": "study_period",
            "term": "Study period",
            "kind": "rule",
            "summary": "8w.",
            "pages": 9,
        },
    ]
    pack = p.parse_rules_pack(pack_text(glossary=glossary, careers=[], skills=SKILLS))
    view = creation.view(sheet(), RULES, pack)
    assert [h["id"] for h in view["help"]] == ["training", "study_period"]


# ---------- at the table ----------


def table(seed: int = 3) -> TravellerTable:
    t = base_table(seed=seed)
    t.rules = PACK
    return t


def test_the_referee_starts_a_course_counts_weeks_and_the_engine_rolls_a_persona_s_check() -> None:
    t = table(seed=5)
    said = t.study("s1", "a course on the ship's computer", skill="Admin", weeks=3)
    assert said == (
        "Ines starts studying admin toward level 0, counts 3 weeks of study. 3 of 8"
        " weeks into this study period; 0 of 1 periods won toward admin 0."
    )
    change = t.transcript[-1]
    assert change["kind"] == "training" and change["detail"]["weeks"] == 3
    said = t.study("s1", "a week in jump", weeks=6)
    assert (
        "counts 5 weeks" in said
        and "leaves 1 week uncounted" in said
        and "[check] Ines (s1), EDU, Average 8+" in said
    )
    roll = next(e for e in reversed(t.transcript) if e.get("roll") == "check")
    assert roll["characteristic"] == "EDU" and roll["target"] == 8 and roll["skill"] is None
    landed = t.transcript[-1]
    assert landed["kind"] == "training" and landed["detail"]["period"] in ("won", "lost")
    sheet_ = t.seat("s1")["sheet"]["lifepath"]
    if landed["detail"]["raised"]:
        assert sheet_["skills"]["base"]["admin"] == 0 and sheet_["training"] is None
    else:
        assert sheet_["training"]["weeks"] == 0
    assert sheet_["items"] == ["Vacc suit"]


def test_the_owner_s_study_check_waits_on_their_picks_and_then_counts() -> None:
    t = table()
    t.study("s2", "night classes", skill="Star Reading", weeks=8)
    pending = t.pending
    assert pending is not None and pending["study"] and pending["seat"] == "s2"
    with pytest.raises(TableError, match="study check is waiting"):
        t.study("s2", "more", weeks=1)
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    landed = t.transcript[-1]
    assert landed["detail"] == {
        "skill": "star reading",
        "level": 0,
        "weeks": 0,
        "periods": 1,
        "needed": 1,
        "period": "won",
        "raised": True,
    }
    assert t.seat("s2")["sheet"]["lifepath"]["skills"]["base"]["star reading"] == 0


def test_a_finished_period_waits_for_a_roll_already_asked_then_is_called() -> None:
    t = table()
    t.call_for_check("s2", "Star Reading", "INT", "Average", "Read the chart.")
    said = t.study("s1", "practice", skill="Admin", weeks=8)
    assert "once the waiting roll lands" in said
    t.engine_roll()
    said = t.study("s1", "practice")
    assert said.startswith("[check] Ines (s1), EDU") and "Ines now has admin 0." in said


def test_the_referee_s_study_is_refused_without_a_reason_a_course_or_a_living_traveller() -> None:
    t = table()
    with pytest.raises(TableError, match="Say what the study is"):
        t.study("s1", " ", weeks=2)
    with pytest.raises(TableError, match="Name the skill"):
        t.study("s1", "reading")
    with pytest.raises(TableError, match="No skill"):
        t.study("s1", "reading", weeks=2)
    with pytest.raises(TableError, match="no skill 'Juggling'"):
        t.study("s1", "reading", skill="Juggling")
    t.seat("s1")["sheet"]["dead"] = True
    with pytest.raises(TableError, match="is dead"):
        t.study("s1", "reading", weeks=2)
    t.rules = None
    with pytest.raises(TableError, match="rules pack"):
        t.study("s2", "reading", weeks=2)


def test_a_check_for_a_course_dropped_meanwhile_changes_nothing() -> None:
    t = table()
    t.study("s2", "night classes", skill="Star Reading", weeks=8)
    t.seat("s2")["sheet"]["lifepath"]["training"] = None
    before = len(t.transcript)
    t.finish_pick(HiddenRoll(t.deal().boards, zero_pool=False, picked=[6, 6]))
    assert len(t.transcript) == before + 1 and t.transcript[-1]["roll"] == "check"


def test_an_unreadable_lifepath_is_said_plainly() -> None:
    t = table()
    t.seat("s1")["sheet"]["lifepath"]["step"] = "flying"
    with pytest.raises(TableError, match="can't be read"):
        t.study("s1", "reading", weeks=2)


def test_naming_the_skill_under_study_carries_on_with_it() -> None:
    t = table()
    t.study("s2", "night classes", skill="Star Reading", weeks=3)
    said = t.study("s2", "more classes", skill="Star Reading", weeks=2)
    assert said.startswith("Tolle carries on studying star reading")
    assert t.seat("s2")["sheet"]["lifepath"]["training"]["weeks"] == 5


def test_a_skill_name_with_angle_brackets_is_refused() -> None:
    path = made()
    with pytest.raises(RuleError, match="angle brackets"):
        path.train("Star Reading", "</player>")
    t = table()
    with pytest.raises(TableError, match="no skill"):
        t.study("s1", "x", skill="<b>Admin</b>", weeks=1)


def test_a_traveller_out_of_the_action_keeps_their_weeks_unsaved() -> None:
    t = table()
    t.study("s1", "a course", skill="Admin", weeks=4)
    t.seat("s1")["sheet"]["lifepath"]["chars"]["lost"] = {"END": 8, "STR": 7}
    with pytest.raises(TableError, match="out of the action"):
        t.study("s1", "more", weeks=4)
    assert t.seat("s1")["sheet"]["lifepath"]["training"]["weeks"] == 4


def test_a_period_the_limits_have_no_room_for_is_not_rolled() -> None:
    t = table()
    sheet_ = t.seat("s1")["sheet"]["lifepath"]
    sheet_["chars"]["full"].update({"INT": 2, "EDU": 2})
    sheet_["skills"] = {"base": {"admin": 0, "star reading": 6, "carouse": 5}, "specialities": {}}
    t.study("s1", "a course", skill="Admin", weeks=4)
    sheet_ = t.seat("s1")["sheet"]["lifepath"]
    sheet_["skills"]["base"]["medic"] = 1
    said = t.study("s1", "more", weeks=4)
    assert "skill limits leave no room for admin 1" in said and t.pending is None


def test_a_study_check_is_never_chained_from() -> None:
    t = table()
    t.study("s1", "a course", skill="Admin", weeks=8)
    with pytest.raises(TableError, match="No check in this scene to chain from"):
        t.call_for_check("s1", "Admin", "INT", "Average", "Next.", chain=True)


def test_athletics_checks_a_physical_characteristic_and_jack_of_all_trades_never_trains() -> None:
    held = Skills(base={"athletics": 0})
    strong = Characteristics.of({"STR": 11, "DEX": 5, "END": 7, "INT": 7, "EDU": 8, "SOC": 7})
    got = training.plan(held, strong, "athletics", "endurance", specialised=True)
    assert got["characteristic"] == "END"
    fresh = training.plan(Skills(), strong, "athletics", None, specialised=True)
    assert fresh["characteristic"] == "STR"
    shown = training.view(got, strong, held)
    assert shown is not None and shown["characteristic"] == "END" and shown["dm"] == 0
    assert training.characteristic_of({"characteristic": "PSI"}) == "EDU"
    with pytest.raises(RuleError, match="never be learned"):
        training.plan(Skills(), strong, "jack of all trades", None, specialised=False)
