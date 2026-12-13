"""Character creation as the owner plays it: steps on a stored sheet, the engine's dice or his own
picks bound to a step before any die shows, and boards that never leave the box. Invented
rules only (the lifepath tests' pack, written out as a rules pack)."""

from __future__ import annotations

import copy
import json
import random
import re
from typing import Any

import pytest
import yaml

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import creation as cr
from jbrain.rpg.traveller.careers import rules_from_pack, rules_from_rules_pack
from jbrain.rpg.traveller.lifepath import CareerRecord, Step
from jbrain.rpg.traveller.lifepath import to_dict as path_to_dict
from jbrain.rpg.traveller.pack import parse_rules_pack
from tests.unit.test_traveller_lifepath import PACK

ORDER = {"STR": 0, "DEX": 1, "END": 2, "INT": 3, "EDU": 4, "SOC": 5}


def _id(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")


def pack_text() -> str:
    """The lifepath tests' invented pack in the rules pack's own format (`pack.py`)."""
    raw: dict[str, Any] = {
        "kind": "rules",
        "ruleset": "traveller",
        "id": "invented_rules",
        "name": "Invented Rules",
        "glossary": [
            {"id": "qualification", "term": "Qualification", "kind": "rule",
             "summary": "Rolled to join a career.", "pages": "1"},
            {"id": "characteristics", "term": "Characteristics", "kind": "rule",
             "summary": "Six numbers for body and mind.", "pages": "1"},
            {"id": "strength", "term": "Strength (STR)", "aka": ["STR"],
             "kind": "characteristic", "summary": "Lifting and hitting.", "pages": "1"},
        ],
        "skills": [
            {"id": _id(s["name"]), "name": s["name"], "summary": "A skill.", "pages": "1",
             "specialities": [{"id": _id(x["name"]), "name": x["name"],
                               "summary": f"Flying {x['name']}."}
                              for x in s["specialities"]]}
            for s in PACK["skills"]
        ],
        "careers": copy.deepcopy(PACK["careers"]),
        "education": copy.deepcopy(PACK["education"]),
        "packages": [{**p, "name": p["id"].title()} for p in PACK["packages"]],
        "tables": [{**t, "name": t["id"], "pages": "1"} for t in copy.deepcopy(PACK["tables"])],
    }  # fmt: skip
    return yaml.safe_dump(json.loads(json.dumps(raw)))


PACK_OBJ = parse_rules_pack(pack_text())
RULES = rules_from_rules_pack(PACK_OBJ)


class Dice(random.Random):
    """An RNG whose throws come from a list, and whose shuffles are the identity, so a board's
    section n hides face n + 1."""

    def __init__(self, *faces: int) -> None:
        super().__init__(0)
        self.faces = list(faces)

    def randint(self, a: int, b: int) -> int:
        return self.faces.pop(0)

    def shuffle(self, x: Any) -> None:
        return None


def test_a_loaded_pack_gives_the_same_rules_as_its_source() -> None:
    plain = rules_from_pack(PACK)
    assert RULES.careers.keys() == plain.careers.keys()
    assert RULES.tables == plain.tables and RULES.packages == plain.packages
    assert RULES.specialities == plain.specialities


def test_a_new_sheet_starts_at_the_characteristics() -> None:
    sheet = cr.new_sheet("  Ash   Vey ", "invented_rules", RULES)
    assert sheet["name"] == "Ash Vey" and sheet["pack"] == "invented_rules"
    assert sheet["roll"] is None and sheet["lifepath"]["step"] == "characteristics"
    with pytest.raises(RuleError):
        cr.new_sheet("   ", "invented_rules", RULES)
    shown = cr.view(sheet, RULES, PACK_OBJ)
    assert shown["step"] == "characteristics"
    assert [h["id"] for h in shown["help"]] == ["characteristics"]  # absent ids are skipped
    assert "roll_characteristics" in shown["rolls"] and "assign" not in shown["rolls"]


def test_engine_dice_run_a_step_at_once() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    faces = [3, 4, 4, 4, 4, 4, 4, 5, 4, 5, 3, 4]
    done = cr.act(sheet, RULES, "roll_characteristics", {}, own_dice=False, rng=Dice(*faces))
    assert done["dice"] == faces and done["result"] == [7, 8, 8, 9, 9, 7]
    cr.act(sheet, RULES, "assign", {"order": ORDER}, own_dice=False, rng=Dice())
    assert cr.view(sheet, RULES, PACK_OBJ)["lifepath"]["upp"] == "788997"


def test_the_owners_dice_are_bound_to_the_step_and_run_on_the_last_pick() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    dealt = cr.act(sheet, RULES, "roll_characteristics", {}, own_dice=True, rng=Dice())
    assert dealt == {
        "roll": {
            "action": "roll_characteristics",
            "args": {},
            "dice": 12,
            "sides": 6,
            "picked": [],
        }
    }
    assert sheet["lifepath"]["step"] == "characteristics"
    with pytest.raises(RuleError):
        cr.act(sheet, RULES, "roll_characteristics", {}, own_dice=False, rng=Dice())
    sections = [2, 3, 3, 3, 3, 3, 3, 4, 3, 4, 2, 3]  # faces one higher than the section
    shown: dict[str, Any] = {}
    for s in sections[:-1]:
        shown = cr.pick(sheet, RULES, s)
    assert shown["roll"]["picked"] == [s + 1 for s in sections[:-1]]
    with pytest.raises(RuleError):
        cr.cancel(sheet)  # a die is showing
    done = cr.pick(sheet, RULES, sections[-1])
    assert done["result"] == [7, 8, 8, 9, 9, 7] and sheet["roll"] is None
    assert sheet["lifepath"]["step"] == "assign"
    with pytest.raises(RuleError):
        cr.pick(sheet, RULES, 0)


def test_a_step_the_rules_refuse_deals_no_dice() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    with pytest.raises(RuleError):
        cr.act(sheet, RULES, "survival", {}, own_dice=True, rng=Dice())
    with pytest.raises(RuleError):
        cr.act(sheet, RULES, "warp", {}, own_dice=True, rng=Dice())
    assert sheet["roll"] is None


def test_dice_dealt_can_be_taken_back_before_a_pick_and_never_leave_the_box() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    cr.act(sheet, RULES, "roll_characteristics", {}, own_dice=True, rng=Dice())
    shown = cr.public(sheet)
    assert "boards" not in json.dumps(shown) and shown["roll"]["dice"] == 12
    assert "boards" not in json.dumps(cr.view(sheet, RULES, PACK_OBJ))
    cr.cancel(sheet)
    assert sheet["roll"] is None
    with pytest.raises(RuleError):
        cr.cancel(sheet)


def _ready(sheet: dict[str, Any], rules: Any = RULES) -> None:
    faces = [3, 4, 4, 4, 4, 4, 4, 5, 4, 5, 3, 4]
    cr.act(sheet, rules, "roll_characteristics", {}, own_dice=False, rng=Dice(*faces))
    cr.act(sheet, rules, "assign", {"order": ORDER}, own_dice=False, rng=Dice())
    picks = cr.view(sheet, rules, PACK_OBJ)["options"]
    cr.act(
        sheet,
        rules,
        "background",
        {"skills": picks["skills"][: picks["count"]]},
        own_dice=False,
        rng=Dice(),
    )


def test_a_roll_the_rules_skip_needs_no_dice() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    options = cr.view(sheet, RULES, PACK_OBJ)["options"]
    assert {c["id"] for c in options["careers"]} >= {"navy", "drifter"}
    done = cr.act(
        sheet,
        RULES,
        "qualify",
        {"career": "drifter", "assignment": "wanderer"},
        own_dice=True,
        rng=Dice(),
    )
    assert done["result"] is True and "roll" not in done
    assert sheet["lifepath"]["step"] == "basic training"


def test_a_whole_term_with_the_engines_dice() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)

    def step(action: str, *faces: int, **args: Any) -> Any:
        return cr.act(sheet, RULES, action, args, own_dice=False, rng=Dice(*faces))["result"]

    assert step("qualify", 4, 4, career="navy", assignment="long_haul") is True
    step("basic_training")
    assert step("survival", 4, 4) is True
    step("event", 3, 4)
    step("close_event")
    step("skip_commission")
    step("advancement", 3, 3)
    if sheet["lifepath"]["step"] == "skill roll":
        step("skill_roll", 1, table="personal_development")
    step("leave")
    while sheet["lifepath"]["step"] == "muster out":
        step("muster_roll", 2, column="cash")
    step("finish")
    shown = cr.view(sheet, RULES, PACK_OBJ)
    assert shown["step"] == "done" and shown["options"]["packages"]["crew"]
    step("package_skill", package="crew", index=1)
    crew = cr.view(sheet, RULES, PACK_OBJ)["options"]["packages"]["crew"]
    assert [e["taken"] for e in crew] == [False, True, False]
    assert shown["lifepath"]["careers"][0]["career"] == "navy"
    with pytest.raises(RuleError):
        step("adjust", kind="credits", args={"change": [1]})
    with pytest.raises(RuleError):
        step("background", skills="Admin")


def test_paying_for_an_ageing_crisis_rolls_and_refusing_does_not() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    held = copy.deepcopy(sheet)
    for s in (sheet, held):
        s["lifepath"].update(
            pending=[{"kind": "crisis", "source": "aging crisis", "aged": []}],
            careers=[{"career": "navy", "assignment": "long_haul", "terms": 3}],
            current=0,
            terms=3,
            term={"kind": "career"},
            step="ageing",
        )
    dealt = cr.act(sheet, RULES, "ageing_crisis", {"pay": True}, own_dice=True, rng=Dice())
    assert dealt["roll"]["dice"] == 1
    done = cr.pick(sheet, RULES, 2)
    assert sheet["lifepath"]["debt"] == 30000 and done["dice"] == [3]
    died = cr.act(held, RULES, "ageing_crisis", {"pay": False}, own_dice=True, rng=Dice())
    assert "roll" not in died and held["lifepath"]["step"] == "dead"


def test_dice_seen_by_a_refused_step_are_read_again_never_rolled_again() -> None:
    raw = copy.deepcopy(PACK)
    raw["careers"][0]["mustering_out"]["benefits"][0] = "Pilot (warp drive)"
    rules = rules_from_pack(raw)
    sheet = cr.new_sheet("Ash", "invented_rules", rules)
    _ready(sheet, rules)

    def step(action: str, *faces: int, **args: Any) -> Any:
        return cr.act(sheet, rules, action, args, own_dice=False, rng=Dice(*faces))

    step("qualify", 4, 4, career="navy", assignment="long_haul")
    step("basic_training")
    step("survival", 4, 4)
    step("event", 3, 4)
    step("close_event")
    step("skip_commission")
    step("advancement", 3, 3)
    if sheet["lifepath"]["step"] == "skill roll":
        step("skill_roll", 1, table="personal_development")
    step("leave")
    left = sheet["lifepath"]["muster"]["rolls"]
    # Only a 1 lands on the bad row, so the step is allowed and dealt; the 1 is refused.
    with pytest.raises(RuleError):
        step("muster_roll", 1, column="benefits")
    assert sheet["held"] == {
        "action": "muster_roll",
        "args": {"column": "benefits"},
        "faces": [1],
    }
    assert sheet["lifepath"]["muster"]["rolls"] == left
    # Another step in between does not free them.
    step("adjust", kind="dm", args={"which": "benefit", "value": 0})
    assert sheet["held"]["faces"] == [1]
    with pytest.raises(RuleError):
        step("muster_roll", column="benefits")
    assert cr.view(sheet, rules, PACK_OBJ)["held"]["faces"] == [1]
    # The retry reads the held 1 (an empty RNG would fail on any new throw).
    done = step("muster_roll", column="cash")
    assert done["dice"] == [1] and sheet["held"] is None
    assert sheet["lifepath"]["credits"] == 100


def test_a_step_argument_too_big_or_misnamed_is_refused() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    with pytest.raises(RuleError):
        cr.act(
            sheet,
            RULES,
            "adjust",
            {"kind": "dm", "args": {"kind": "x"}},
            own_dice=False,
            rng=Dice(),
        )
    with pytest.raises(RuleError):
        cr.act(sheet, RULES, "assign", {"order": "x" * 5000}, own_dice=False, rng=Dice())


def test_a_pick_shows_its_board_and_the_view_explains_what_is_pending() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    cr.act(sheet, RULES, "roll_characteristics", {}, own_dice=True, rng=Dice())
    first = cr.pick(sheet, RULES, 4)
    assert first["face"] == 5 and first["faces"] == [1, 2, 3, 4, 5, 6] and not first["done"]
    path_sheet = cr.new_sheet("Cy", "invented_rules", RULES)
    _ready(path_sheet)
    lifepath = cr.load(path_sheet, RULES)
    lifepath._entry("Electronics or Gambler 1", "test")
    path_sheet["lifepath"] = path_to_dict(lifepath)
    shown = cr.view(path_sheet, RULES, PACK_OBJ)
    options = shown["pending"][0]["options"]
    assert [o["label"] for o in options] == ["electronics", "gambler 1"]
    assert options[0]["specialities"] == ["comms", "computers", "sensors"]
    assert options[1]["specialities"] is None


def test_the_view_shows_a_roll_before_it_is_made() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    cr.act(
        sheet,
        RULES,
        "qualify",
        {"career": "navy", "assignment": "dock"},
        own_dice=False,
        rng=Dice(4, 4),
    )
    cr.act(sheet, RULES, "basic_training", {}, own_dice=False, rng=Dice())
    check = cr.view(sheet, RULES, PACK_OBJ)["check"]
    assert check["roll"] == "survival" and check["target"] == 5
    assert [c["name"] for c in check["characteristics"]] == ["DEX", "INT"]
    assert check["characteristics"][1]["dm"] == 1 and check["dms"] == []


def _shown_check(sheet: dict[str, Any], change: Any) -> Any:
    lifepath = cr.load(sheet, RULES)
    change(lifepath)
    sheet["lifepath"] = path_to_dict(lifepath)
    return cr.view(sheet, RULES, PACK_OBJ)["check"]


def test_the_commission_check_shows_every_dm_the_roll_applies() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)

    def to_commission(p: Any) -> None:
        p.step = Step.COMMISSION
        p.careers = [CareerRecord("navy", "dock", terms=2)]
        p.current = 0
        p.dms = {"advancement": 1, "commission": 2}

    check = _shown_check(sheet, to_commission)
    assert check["roll"] == "commission"
    assert check["dms"] == [
        {"label": "terms after the first", "value": -2},
        {"label": "advancement DM from an event", "value": 1},
        {"label": "commission DM from an event", "value": 2},
    ]


def test_no_check_is_shown_for_a_roll_that_will_not_be_made() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)

    def promoted(p: Any) -> None:
        p.step = Step.ADVANCEMENT
        p.careers = [CareerRecord("navy", "dock")]
        p.current = 0
        p.term["promoted"] = True

    assert _shown_check(sheet, promoted) is None


def test_an_event_promotion_taken_as_the_commission_needs_no_dice() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)

    def promoted(p: Any) -> None:
        p.step = Step.COMMISSION
        p.careers = [CareerRecord("navy", "dock")]
        p.current = 0
        p.term["promoted"] = True

    assert _shown_check(sheet, promoted) is None
    done = cr.act(sheet, RULES, "commission", {}, own_dice=True, rng=Dice())
    assert done["result"] is True and "roll" not in done
    # p16: a commission gained this term ends its rolls, with no advancement after it.
    assert sheet["lifepath"]["step"] == "term end"
    assert "promoted" not in sheet["lifepath"]["term"]


def test_an_academy_graduation_check_shows_its_end_and_soc_dms() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)  # END 8, SOC 7

    def graduating(p: Any) -> None:
        p.step = Step.GRADUATION
        p.education = {"id": "military_academy_navy", "academy": True}
        p.dms = {"graduation": 3}  # graduation takes no event DM, so the card shows none

    check = _shown_check(sheet, graduating)
    assert check["roll"] == "graduation"
    assert check["dms"] == [{"label": "END 8+", "value": 1}]


def test_basic_training_offers_each_rows_options_as_the_engine_reads_them() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    cr.act(
        sheet,
        RULES,
        "qualify",
        {"career": "navy", "assignment": "dock"},
        own_dice=False,
        rng=Dice(4, 4),
    )
    options = cr.view(sheet, RULES, PACK_OBJ)["options"]
    assert len(options["choices"]) == len(options["table"])
    row = options["table"].index("Drive or Flyer")
    assert options["choices"][row] == [
        {"label": "drive", "skill": True},
        {"label": "flyer", "skill": True},
    ]


def test_a_package_entry_without_a_speciality_asks_for_one() -> None:
    assert cr._package_specialities("Pilot (spacecraft) 1", RULES) is None
    assert cr._package_specialities("Medic 1", RULES) is None
    wanted = sorted(RULES.specialities["pilot"])
    assert wanted and cr._package_specialities("Pilot 1", RULES) == wanted
    assert cr._package_specialities("Pilot (any) 1", RULES) == wanted


# ---------- whole lifepaths at random ----------
# Any step a screen offers, in any order the rules allow, ends in a RuleError or a step:
# never another exception. The same walk ran over the owner's real pack before it was loaded.


def _candidates(v, rnd):
    step = v["step"]
    o = v["options"]
    out = []
    for p in v["pending"][:1]:
        k = p["kind"]
        if k == "choice":
            for i, opt in enumerate(p["options"]):
                sp = opt["specialities"]
                out.append(
                    (
                        "choose",
                        {
                            "option": i,
                            "speciality": (rnd.choice(sp) if sp else ("x" if sp == [] else None)),
                        },
                    )
                )
        elif k == "event":
            if p.get("rolls"):
                out.append(("event_roll", {}))
            out.append(("close_event", {}))
        elif k == "text":
            out.append(("acknowledge", {}))
        elif k == "shares":
            out.append(("roll_shares", {}))
        elif k == "parole":
            out.append(("roll_parole", {}))
        elif k == "ageing":
            p2, p1, m1 = p["effect"]
            phys = ["STR", "DEX", "END"]
            rnd.shuffle(phys)
            out.append(
                (
                    "age_picks",
                    {
                        "by_two": phys[:p2],
                        "by_one": phys[p2 : p2 + p1],
                        "mental": rnd.sample(["INT", "EDU"], m1),
                    },
                )
            )
        elif k == "crisis":
            out.append(("ageing_crisis", {"pay": rnd.random() < 0.5}))
        return out
    if step == "characteristics":
        return [("roll_characteristics", {})]
    if step == "assign":
        idx = list(range(6))
        rnd.shuffle(idx)
        return [
            (
                "assign",
                {"order": dict(zip(["STR", "DEX", "END", "INT", "EDU", "SOC"], idx, strict=True))},
            )
        ]
    if step == "background":
        return [("background", {"skills": rnd.sample(o["skills"], o["count"])})]
    if step == "term":
        if v["lifepath"]["terms"] >= rnd.randint(2, 7):
            out.append(("finish", {}))
        if o.get("forced"):
            f = o["forced"]
            c = next(
                c
                for c in o["careers"] + [{"id": f["career"], "assignments": []}]
                if c["id"] == f["career"]
            )
            names = (
                [f["assignment"]]
                if f.get("assignment")
                else [a["id"] for a in c["assignments"]]
                or [a.id for a in RULES.career(f["career"]).assignments]
            )
            out += [("take_forced", {"assignment": a}) for a in names]
        for c in o["careers"]:
            for a in c["assignments"]:
                out.append(("qualify", {"career": c["id"], "assignment": a["id"]}))
        out += [("draft", {}), ("continue_career", {})]
        if v["lifepath"]["terms"] == 0:
            for e in o["education"]:
                out.append(("enter_education", {"education": e["id"]}))
        return out
    if step == "education skills":
        s = [_with_speciality(x.replace("(any)", "").strip(), rnd) for x in o["skills"]]
        return [("education_skills", {"level_0": a, "level_1": b}) for a in s for b in s if a != b][
            :30
        ]
    if step == "basic training":
        if o.get("every_skill"):
            return [("basic_training", {})]
        return [
            ("basic_training", {"pick": i, "option": j})
            for i, row in enumerate(o["choices"])
            for j, x in enumerate(row)
            if x["skill"]
        ]
    if step == "academy skills":
        return [
            (
                "academy_skills",
                {"picks": [[i, None] for i in rnd.sample(range(len(o["table"])), 3)]},
            )
        ]
    if step == "skill roll":
        return [("skill_roll", {"table": rnd.choice(o["tables"])})]
    if step == "muster out":
        return [
            ("muster_roll", {"column": rnd.choice(o["columns"])}),
            ("muster_roll", {"column": "benefits"}),
        ]
    if step == "done":
        return []
    m = {
        "survival": "survival",
        "mishap": "mishap",
        "event": "event",
        "advancement": "advancement",
        "graduation": "graduate",
        "early commission": "early_commission",
        "commission": "commission",
        "ageing": "age_roll",
        "education event": "education_event",
        "leaving": "leave",
    }
    acts = [m[step]] if step in m else []
    acts += [a for a in cr.ACTIONS if step.replace(" ", "_") in a and a not in acts]
    acts += ["leave", "stay", "skip_commission", "skip_early_commission", "muster"]
    return [(a, {}) for a in acts]


def _with_speciality(skill: str, rnd: random.Random) -> str:
    specs = sorted(RULES.specialities.get(skill.casefold(), ()))
    return f"{skill} ({rnd.choice(specs)})" if specs and "(" not in skill else skill


@pytest.mark.parametrize("seed", range(40))
def test_random_lifepaths_never_crash(seed: int) -> None:
    rnd = random.Random(seed)
    sheet = cr.new_sheet("F", "invented_rules", RULES)
    for _ in range(300):
        shown = cr.view(sheet, RULES, PACK_OBJ)
        if shown["step"] in ("done", "dead"):
            return
        options = _candidates(shown, rnd)
        rnd.shuffle(options)
        for action, args in options:
            try:
                cr.act(sheet, RULES, action, args, own_dice=False, rng=random.Random(rnd.random()))
                break
            except RuleError:
                continue
        else:
            pytest.fail(f"seed {seed}: nothing the screens offer fits at {shown['step']}")
    pytest.fail(f"seed {seed}: never finished")


def test_university_offers_each_skill_as_it_can_be_taken() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    cr.act(
        sheet, RULES, "enter_education", {"education": "university"}, own_dice=False,
        rng=Dice(6, 6),
    )  # fmt: skip
    choices = cr.view(sheet, RULES, PACK_OBJ)["options"]["choices"]
    assert "Admin" in choices and "Science (physics)" in choices
    assert "Science" not in choices
    cr.act(
        sheet, RULES, "education_skills", {"level_0": choices[-1], "level_1": "Admin"},
        own_dice=False, rng=Dice(),
    )  # fmt: skip


def test_the_view_explains_each_characteristic_and_skill() -> None:
    shown = cr.view(cr.new_sheet("Ash", "invented_rules", RULES), RULES, PACK_OBJ)
    assert shown["characteristics"]["STR"]["summary"] == "Lifting and hitting."
    assert set(shown["characteristics"]) == {"STR"}  # only what the pack explains
    pilot = shown["skills"]["pilot"]
    assert pilot["term"] == "Pilot" and "Specialties:" in pilot["summary"]
    assert pilot["speciality_info"]["Small Craft"] == "Flying Small Craft."


def test_the_term_step_explains_each_career_with_this_travellers_odds() -> None:
    assert [cr._chance(n) for n in (2, 7, 12, 13)] == [100, 58, 3, 0]
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    guide = cr.view(sheet, RULES, PACK_OBJ)["guide"]
    navy = next(c for c in guide["careers"] if c["id"] == "navy")
    assert navy["qualify"]["chance"] is not None and navy["military"] is True
    dock = next(a for a in navy["assignments"] if a["id"] == "dock")
    # DEX or INT 5+: INT 9's +1 is the better DM, so 2D needs 4+.
    assert dock["survival"]["characteristic"] == "INT" and dock["survival"]["chance"] == 92
    assert guide["education"] and "entry" in guide["education"][0]
    cr.act(sheet, RULES, "qualify", {"career": "navy", "assignment": "dock"},
           own_dice=False, rng=Dice(4, 4))  # fmt: skip
    assert cr.view(sheet, RULES, PACK_OBJ)["guide"] is None


def test_qualify_odds_count_what_the_engine_counts() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    path = cr.load(sheet, RULES)
    noble = RULES.career("noble")
    plain = cr._qualify_odds(path, noble)
    assert plain is not None and plain["label"] != "automatic"
    assert noble.automatic_at is not None
    path.chars.full[noble.automatic_at[0]] = noble.automatic_at[1]  # type: ignore[union-attr]
    assert cr._qualify_odds(path, noble) == {"label": "automatic", "chance": 100}
    path.crisis = True
    assert cr._qualify_odds(path, noble)["chance"] == 0  # type: ignore[index]
    path.crisis = False
    navy = RULES.career("navy")
    before = cr._qualify_odds(path, navy)
    path.careers = [CareerRecord("scout", "courier", terms=1, mustered=True)]
    after = cr._qualify_odds(path, navy)
    assert before is not None and after is not None
    assert after["dm"] == before["dm"] + navy.previous_career_dm


def test_an_events_step_is_named_through_the_action_and_made_once() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)

    def step(action: str, *faces: int, **args: Any) -> Any:
        return cr.act(sheet, RULES, action, args, own_dice=False, rng=Dice(*faces))["result"]

    step("qualify", 4, 4, career="navy", assignment="long_haul")
    step("basic_training")
    step("survival", 4, 4)
    step("event", 3, 4)
    step("injury_roll", 2, characteristic="DEX", step=0)
    with pytest.raises(RuleError):
        step("injury_roll", 2, characteristic="DEX", step=0)
    step("event_check", 5, 5, target=8, step=1)
    held = sheet["lifepath"]["pending"][0]
    assert held["steps"]["0"]["injury"]["characteristic"] == "DEX"
    assert held["steps"]["1"] == {"check": "success", "total": 10, "target": 8}
    with pytest.raises(RuleError):
        step("adjust", kind="dm", args={"which": "benefit", "value": 1, "step": 2})


def test_a_budget_benefit_lists_its_gear_and_is_chosen_through_the_action() -> None:
    from jbrain.rpg.traveller.careers import rules_from_pack
    from tests.unit.test_traveller_lifepath import GEAR_PACK

    rules = rules_from_pack(GEAR_PACK)
    sheet = cr.new_sheet("Ash", "invented_rules", rules)
    _ready(sheet, rules)
    sheet["lifepath"]["pending"] = [{"kind": "item", "source": "navy benefit", "benefit": "Weapon"}]
    (item,) = cr.view(sheet, rules, PACK_OBJ)["pending"]
    assert (item["budget"], item["tl"], item["repeat_skills"]) == (500, 9, [])
    assert [g["id"] for g in item["gear"]] == ["weapons:club", "weapons:rifle"]
    assert item["gear"][0]["stats"] == {"damage": "2D"}
    sheet["lifepath"]["items"] = ["Weapon", "Trinket"]
    assert cr.view(sheet, rules, PACK_OBJ)["unchosen_items"] == [0]
    sheet["lifepath"]["items"] = []
    cr.act(sheet, rules, "pick_item", {"gear": "weapons:rifle"}, own_dice=False, rng=Dice())
    assert sheet["lifepath"]["items"][-1] == "Rifle" and not sheet["lifepath"]["pending"]
    sheet["lifepath"]["pending"] = [{"kind": "item", "source": "navy benefit", "benefit": "Weapon"}]
    (item,) = cr.view(sheet, rules, PACK_OBJ)["pending"]
    assert item["repeat_skills"] == [
        {"skill": "Gun Combat", "specialities": ["archaic", "energy", "slug"]}
    ]


def test_an_associate_is_described_through_the_action() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    sheet["lifepath"]["associates"] = [{"kind": "enemy", "note": "x"}]
    cr.act(
        sheet, RULES, "describe_associate", {"index": 0, "about": "A rival captain."},
        own_dice=False, rng=Dice(),
    )  # fmt: skip
    assert sheet["lifepath"]["associates"][0]["about"] == "A rival captain."
    with pytest.raises(RuleError):
        cr.act(
            sheet, RULES, "describe_associate", {"index": 0, "about": 5}, own_dice=False, rng=Dice()
        )


# ---------- the rulebook audit: creation ----------


def _held(sheet: dict[str, Any], text: str, effects: list[dict[str, Any]]) -> list[Any]:
    """The hints a screen gets for an event held now with these words and typed effects."""
    path = cr.load(sheet, RULES)
    path._hold("Spacers event 3", text, effects, Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    sheet["lifepath"] = path_to_dict(path)
    return cr.view(sheet, RULES, PACK_OBJ)["pending"][-1]["hints"]


def test_a_partly_typed_event_still_offers_its_untyped_words() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    hints = _held(
        sheet,
        "Frozen and revived badly. Reduce STR, DEX or END by 1. You are not ejected.",
        [{"ejected": False}],
    )
    assert [a["label"] for h in hints for a in h["actions"]] == ["STR -1", "DEX -1", "END -1"]
    # Typed in full: nothing is offered twice.
    assert _held(sheet, "Gain an Ally. Gain DM+2 to your next Advancement roll.",
                 [{"ally": 1}, {"dm_next": "advancement", "value": 2}]) == []  # fmt: skip
    assert _held(sheet, "Disaster! Roll on the Mishap Table, but you are not ejected.",
                 [{"roll": "mishap"}, {"ejected": False}]) == []  # fmt: skip
    # "Gain an Ally. Either gain Drive 1 or DM+4 ...": the Ally was typed, the choice was not.
    hints = _held(
        sheet,
        "Gain an Ally. Either gain Drive 1 or DM+4 to your next Advancement roll.",
        [{"ally": 1}],
    )
    assert [[a["label"] for a in h["actions"]] for h in hints] == [
        ["Gain Drive 1", "DM+4 on your next Advancement roll"]
    ]


def test_survival_odds_never_reach_certain_and_entry_odds_count_worded_dms() -> None:
    assert cr._chance(2, natural_two_fails=True) == 97
    assert cr._chance(-3, natural_two_fails=True) == 97
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    sheet["lifepath"]["chars"]["full"]["INT"] = 15
    guide = cr.view(sheet, RULES, PACK_OBJ)["guide"]
    navy = next(c for c in guide["careers"] if c["id"] == "navy")
    dock = next(a for a in navy["assignments"] if a["id"] == "dock")
    assert dock["survival"]["chance"] == 97  # DEX or INT 5+ with INT 15: a natural 2 fails
    sheet["lifepath"]["chars"]["full"]["SOC"] = 9
    sheet["lifepath"]["terms"] = 1
    guide = cr.view(sheet, RULES, PACK_OBJ)["guide"]
    uni = next(e for e in guide["education"] if e["id"] == "university")
    path = cr.load(sheet, RULES)
    assert uni["entry"]["dm"] == path.chars.dm("EDU") + 0  # type: ignore[union-attr]  # -1 +1


def test_qualify_odds_are_given_for_each_assignment() -> None:
    from tests.unit.test_traveller_lifepath import _civil

    citizen = _civil("citizen", "corporate")
    citizen["assignments"].append({**citizen["assignments"][0], "id": "worker", "name": "w"})
    citizen["skill_tables"]["worker"] = citizen["skill_tables"]["corporate"]
    citizen["ranks"]["worker"] = citizen["ranks"]["corporate"]
    pack = copy.deepcopy(PACK)
    pack["careers"].append(citizen)
    rules = rules_from_pack(pack)
    sheet = cr.new_sheet("Ash", "invented_rules", rules)
    _ready(sheet, rules)
    path = cr.load(sheet, rules)
    path.education = {"graduated": True, "entered": True}
    career = rules.career("citizen")
    corporate = cr._qualify_odds(path, career, "corporate")
    worker = cr._qualify_odds(path, career, "worker")
    assert corporate is not None and worker is not None
    assert corporate["dm"] == worker["dm"] + 1  # p14: the university DM names corporate


def test_a_parole_roll_and_a_war_draft_take_one_die() -> None:
    sheet = cr.new_sheet("Ash", "invented_rules", RULES)
    _ready(sheet)
    path = cr.load(sheet, RULES)
    path.careers = [CareerRecord("prisoner", "inmate")]
    path.current, path.parole = 0, 9
    path._hold("lawyer", "Reduce your Parole Threshold by 1D.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    sheet["lifepath"] = path_to_dict(path)
    (hint,) = cr.view(sheet, RULES, PACK_OBJ)["pending"][-1]["hints"]
    assert hint["actions"][0]["action"] == "parole_roll"
    done = cr.act(sheet, RULES, "parole_roll", {"how": "reduce", "step": 0},
                  own_dice=False, rng=Dice(4))  # fmt: skip
    assert done["result"] == 5 and sheet["lifepath"]["parole"] == 5
