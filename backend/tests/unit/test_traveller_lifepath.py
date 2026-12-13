"""Character creation against an invented rules pack: every rule of the lifepath, by hand."""

import copy
import json
from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.traveller import lifepath as lp
from jbrain.rpg.traveller.careers import (
    Associate,
    CharChange,
    Item,
    ShipShares,
    SkillGain,
    Target,
    Text,
    parse_career,
    parse_entry,
    parse_table,
    rules_from_pack,
    text_dm,
)
from jbrain.rpg.traveller.lifepath import STEP_MAX, Lifepath, Step

SIX = ["+1 STR", "+1 DEX", "+1 END", "+1 INT", "+1 EDU", "+1 SOC"]


def _events(**special: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for n in range(2, 13):
        effects = special.get(f"e{n}")
        out[str(n)] = {"text": f"Invented event {n}.", **({"effects": effects} if effects else {})}
    return out


def _ranks(bonuses: dict[int, str] | None = None) -> list[dict[str, Any]]:
    return [{"rank": r, "title": f"R{r}", "bonus": (bonuses or {}).get(r)} for r in range(7)]


NAVY = {
    "id": "navy",
    "name": "Spacers",
    "pages": "1",
    "qualification": {
        "characteristic": "END",
        "target": 6,
        "dm_per_previous_career": -1,
        "dms": ["DM-1 for every previous career", "DM-2 if you are aged 30 or more"],
    },
    "commission": {"characteristic": "SOC", "target": 8},
    "assignments": [
        {
            "id": "long_haul",
            "name": "Long haul",
            "survival": {"characteristic": "END", "target": 6},
            "advancement": {"characteristic": "EDU", "target": 7},
        },
        {
            "id": "dock",
            "name": "Dock",
            "survival": {"characteristic": "DEX or INT", "target": 5},
            "advancement": {"characteristic": "INT", "target": 6},
        },
    ],
    "skill_tables": {
        "personal_development": SIX,
        "service_skills": [
            "Pilot",
            "Vacc Suit",
            "Athletics",
            "Mechanic",
            "Gun Combat",
            "Drive or Flyer",
        ],
        "advanced_education": {
            "min_edu": 8,
            "entries": ["Electronics", "Astrogation", "Engineer", "Admin", "Medic", "Navigation"],
        },
        "officer": [
            "Leadership",
            "Admin",
            "Tactics (naval)",
            "Electronics (sensors)",
            "Pilot (small craft or spacecraft)",
            "Diplomat",
        ],
        "long_haul": ["Pilot (spacecraft)", "Vacc Suit", "Mechanic", "Gunner", "Steward", "Broker"],
        "dock": ["Mechanic", "Admin", "Broker", "Streetwise", "Steward", "Gambler 0"],
    },
    "ranks": {
        "enlisted": _ranks({1: "Mechanic 1", 3: "END +1"}),
        "officer": _ranks({1: "Leadership 1", 5: "SOC 10 or SOC +1, whichever is higher"}),
    },
    "mishaps": [
        {"roll": 1, "text": "Hurt.", "effects": [{"roll": "injury"}]},
        {"roll": 2, "text": "Bad luck, kept on.", "effects": [{"ejected": False}]},
        {"roll": 3, "text": "Made an enemy.", "effects": [{"enemy": 1}]},
        {"roll": 4, "text": "Words only."},
        {"roll": 5, "text": "Words only."},
        {"roll": 6, "text": "Words only."},
    ],
    "events": _events(
        e2=[{"roll": "mishap"}, {"ejected": False}],
        e4=[{"gain": "Gambler", "level": 1}],
        e5=[{"ally": 1}],
        e6=[{"dm_next": "advancement", "value": 2}],
        e8=[{"roll": "life_events"}],
        e9=[{"next_career": "prisoner"}],
        e10=[{"lose_benefit": "all"}],
        e11=[{"contact": "D3"}],
        e12=[{"promotion": True}],
    ),
    "mustering_out": {
        "cash": [100, 200, 300, 400, 500, 600, 700],
        "benefits": [
            "Ship Share",
            "Weapon",
            "EDU +1 or two Ship Shares",
            "Contact",
            "Gain Deception, Persuade or Stealth",
            "2D Ship Shares",
            "SOC +2",
        ],
    },
}


def _civil(cid: str, assignment: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": cid,
        "name": cid.title(),
        "qualification": {
            "characteristic": "INT",
            "target": 5,
            "dm_per_previous_career": -1,
            "dms": [],
        },
        "commission": None,
        "assignments": [
            {
                "id": assignment,
                "name": assignment,
                "survival": {"characteristic": "INT", "target": 5},
                "advancement": {"characteristic": "INT", "target": 9},
            }
        ],
        "skill_tables": {
            "personal_development": SIX,
            "service_skills": ["Admin", "Broker", "Medic", "Recon", "Survival", "Stealth"],
            "advanced_education": None,
            assignment: ["Admin", "Broker", "Medic", "Recon", "Survival", "Stealth"],
        },
        "ranks": {assignment: _ranks({2: "Admin 1"})},
        "mishaps": [{"roll": n, "text": f"Mishap {n}."} for n in range(1, 7)],
        "events": _events(),
        "mustering_out": {"cash": [1000] * 7, "benefits": ["Contact"] * 7},
        **extra,
    }


DRIFTER = _civil("drifter", "wanderer")
DRIFTER["qualification"] = {"characteristic": None, "target": None, "automatic": True, "dms": []}
PRISONER = _civil("prisoner", "inmate")
PRISONER["qualification"] = {
    "characteristic": None,
    "target": None,
    "dms": ["Sentenced, not hired."],
}
SCOUT = _civil("scout", "courier")
NOBLE = _civil("noble", "court")
# A career that cannot change assignment within (p18): a new one means leaving.
AGENT = _civil("agent", "law")
AGENT["assignments"].append({**AGENT["assignments"][0], "id": "intel", "name": "intel"})
AGENT["skill_tables"]["intel"] = AGENT["skill_tables"]["law"]
AGENT["ranks"]["intel"] = AGENT["ranks"]["law"]
NOBLE["qualification"]["dms"] = ["Automatic qualification if your SOC is 10 or higher"]


def _rows(n: int, first: int = 2, **special: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "roll": str(i),
            "text": f"Row {i}.",
            **({"effects": special[f"r{i}"]} if f"r{i}" in special else {}),
        }
        for i in range(first, first + n)
    ]


PACK = {
    "careers": [NAVY, DRIFTER, PRISONER, SCOUT, NOBLE, AGENT],
    "education": [
        {
            "id": "university",
            "name": "University",
            "entry": {
                "characteristic": "EDU",
                "target": 7,
                "dms": ["DM-1 if in Term Two", "DM+1 if SOC 9+"],
            },
            "skills": ["Admin", "Medic", "Science (any)", "Electronics (any)"],
            "graduation": {"characteristic": "INT", "target": 7, "honours_target": 11},
        },
        {
            "id": "military_academy_navy",
            "name": "Spacers' Academy",
            "entry": {"characteristic": "INT", "target": 9, "dms": ["DM-2 if in Term Two"]},
            "skills": [],
            "graduation": {"characteristic": "INT", "target": 8, "honours_target": 11},
        },
    ],
    "tables": [
        {
            "id": "draft",
            "dice": "1D",
            "rows": [
                {"roll": "1-3", "career": "navy", "assignment": "any", "text": "Spacers"},
                {"roll": "4-6", "career": "scout", "assignment": "courier", "text": "Scouts"},
            ],
        },
        {
            "id": "pre_career_education_events",
            "dice": "2D",
            "rows": _rows(11, r5=[{"ally": 2}], r12=[{"characteristic": "SOC", "change": 1}]),
        },
        {"id": "life_events", "dice": "2D", "rows": _rows(11, r8=[{"contact": 1}])},
        {"id": "injury", "dice": "1D", "rows": _rows(6, first=1)},
        {
            "id": "aging_shape",
            "dice": "2D",
            "rows": [{"roll": "-6-", "text": "worst"}, {"roll": "1+", "text": "none"}],
        },
    ],
    "skills": [
        {"name": n, "specialities": [{"name": x} for x in specs]}
        for n, specs in {
            "Pilot": ["Small Craft", "Spacecraft", "Capital Ships"],
            "Gun Combat": ["Archaic", "Energy", "Slug"],
            "Athletics": ["Dexterity", "Endurance", "Strength"],
            "Electronics": ["Comms", "Computers", "Sensors"],
            "Science": ["Physics", "Biology"],
            "Drive": ["Wheel", "Track"],
            "Flyer": ["Grav", "Rotor"],
            "Tactics": ["Military", "Naval"],
            "Gunner": ["Turret", "Screen"],
            "Engineer": ["J-drive", "Power"],
        }.items()
    ],
    "packages": [
        {"id": "crew", "skills": ["Pilot (spacecraft) 1", "Medic 1", "Steward 1"]},
        {"id": "other", "skills": ["Admin 1"]},
    ],
}

RULES = rules_from_pack(PACK)
ORDER = {"STR": 0, "DEX": 1, "END": 2, "INT": 3, "EDU": 4, "SOC": 5}


def start(*pairs: int, background: tuple[str, ...] | None = None) -> Lifepath:
    """A Traveller with characteristics from six pairs (default 7 8 8 9 9 7) ready for a term."""
    path = Lifepath("Ash", RULES)
    faces = list(pairs) or [3, 4, 4, 4, 4, 4, 4, 5, 4, 5, 3, 4]
    path.roll_characteristics(faces)
    path.assign(ORDER)
    picks = (
        background if background is not None else lp.BACKGROUND_SKILLS[: path.background_count()]
    )
    path.background(list(picks))
    return path


def navy_term(path: Lifepath, *, survival=(4, 4), event=(3, 4), advancement=(3, 3)) -> None:
    """One plain term after entry: survive, a words-only event, advancement."""
    path.survival(list(survival))
    path.event(list(event))
    path.close_event()
    if path.step is Step.COMMISSION:
        path.skip_commission()
    path.advancement(list(advancement))


# ---------- the pack's grammar ----------


def test_entries_parse_into_effects_and_choices() -> None:
    e = parse_entry("Pilot (small craft or spacecraft)")
    assert e.options == ((SkillGain("pilot", None, ("small craft", "spacecraft")),),)
    assert parse_entry("+1 DEX").options == ((CharChange("DEX", 1),),)
    assert parse_entry("SOC +1 and EDU +1").options[0] == (
        CharChange("SOC", 1),
        CharChange("EDU", 1),
    )
    assert parse_entry("Gambler 0").options == ((SkillGain("gambler", level=0),),)
    assert parse_entry("2D Ship Shares").options == ((ShipShares(dice="2D"),),)
    assert parse_entry("two Ship Shares").options == ((ShipShares(count=2),),)
    assert parse_entry("Ally").options == ((Associate("ally"),),)
    assert parse_entry("Weapon", items=frozenset({"weapon"})).options == ((Item("Weapon"),),)
    assert parse_entry("SOC 12 or SOC +1, whichever is higher").options == (
        (CharChange("SOC", 1, at_least=12),),
    )
    assert parse_entry("Gain Deception, Persuade or Stealth").needs_choice
    assert parse_entry("Something odd!").options == ((Text("Something odd!"),),)
    with pytest.raises(RuleError):
        parse_entry("  ")


def test_careers_and_tables_validate() -> None:
    navy = RULES.career("navy")
    assert navy.military and [d.value for d in navy.qualification_dms] == [-2]
    assert RULES.career("noble").automatic_at == ("SOC", 10)
    assert RULES.career("prisoner").forced_only and RULES.career("drifter").qualification is None
    assert navy.assignment("dock").survival.characteristics == ("DEX", "INT")
    assert text_dm("DM−3 if odd").value == -3
    with pytest.raises(RuleError):
        text_dm("no number")
    with pytest.raises(RuleError):
        navy.assignment("bridge")
    with pytest.raises(RuleError):
        parse_career({**NAVY, "events": {}})
    with pytest.raises(RuleError):
        parse_career({**NAVY, "mishaps": []})
    with pytest.raises(RuleError):
        parse_career({**NAVY, "assignments": []})
    with pytest.raises(RuleError):
        parse_career({**NAVY, "qualification": {"characteristic": "LUCK", "target": 6}})
    t = RULES.table("aging_shape")
    assert t.row(-9).text == "worst" and t.row(5).text == "none"
    with pytest.raises(RuleError):
        parse_table({"id": "x", "rows": [{"roll": "seven"}]})
    with pytest.raises(RuleError):
        RULES.table("nope")
    with pytest.raises(RuleError):
        RULES.career("pirate")
    assert RULES.speciality("pilot", "Spacecraft") == "spacecraft"
    assert RULES.speciality("language", "Anglic") == "anglic"
    with pytest.raises(RuleError):
        RULES.speciality("pilot", "submarine")


# ---------- characteristics and background ----------


def test_characteristics_are_rolled_then_assigned_and_background_follows_edu() -> None:
    path = Lifepath("Ash", RULES)
    assert path.roll_characteristics([6, 6, 1, 1, 3, 4, 4, 4, 2, 3, 5, 5]) == [12, 2, 7, 8, 5, 10]
    with pytest.raises(RuleError):
        path.assign({"STR": 0, "DEX": 0, "END": 1, "INT": 2, "EDU": 3, "SOC": 4})
    path.assign({"str": 1, "DEX": 0, "END": 2, "INT": 3, "EDU": 5, "SOC": 4})
    assert path.chars is not None and path.chars.upp() == "2C78A5"
    assert path.chars.full["EDU"] == 10 and path.background_count() == 4
    with pytest.raises(RuleError):
        path.background(["admin", "admin", "medic", "art"])
    with pytest.raises(RuleError):
        path.background(["admin", "pilot", "medic", "art"])
    with pytest.raises(RuleError):
        path.background(["admin"])
    path.background(["Admin", "Vacc Suit", "medic", "art"])
    assert path.skills.level("vacc suit") == 0 and path.step is Step.TERM


def test_steps_are_refused_out_of_turn() -> None:
    path = Lifepath("Ash", RULES)
    with pytest.raises(RuleError):
        path.background(["admin"])
    with pytest.raises(RuleError):
        path.roll_characteristics([1, 2])
    with pytest.raises(RuleError):
        path.background_count()


# ---------- skill limits and characteristic gains ----------


def test_skill_gains_follow_the_book_and_its_limits() -> None:
    path = start()
    assert path.gain("Admin") == 1 and path.gain("Admin") == 2
    assert path.gain("Admin", level=1) == 2
    assert path.gain("Gambler", level=0) == 0 and path.gain("Gambler", level=0) == 0
    for _ in range(5):
        path.gain("Admin")
    assert path.skills.level("admin") == 4
    with pytest.raises(RuleError):
        path.gain("Pilot")
    assert path.gain("Pilot", "spacecraft") == 1 and path.skills.level("pilot (small craft)") == 0
    with pytest.raises(RuleError):
        path.gain("Pilot", "submarine")


def test_total_skill_levels_are_capped_by_int_and_edu() -> None:
    path = start(1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1)
    assert path.chars is not None
    room = 3 * (path.chars.full["INT"] + path.chars.full["EDU"])
    names = ["admin", "broker", "medic", "recon", "stealth", "steward", "diplomat"]
    for n in names:
        for _ in range(4):
            path.gain(n)
    assert path._total_levels() == room


def test_characteristic_gains_cap_at_15_and_soc_spills_into_ship_shares() -> None:
    path = start()
    path.change("SOC", 10)
    assert path.chars is not None and path.chars.full["SOC"] == 15 and path.ship_shares == 2
    path.change("STR", 20)
    assert path.chars.full["STR"] == 15 and path.ship_shares == 2
    assert path.change("SOC", -1, at_least=15) == 15
    path.change("END", -3, injury=True)
    assert path.injuries == [{"characteristic": "END", "points": 3, "career": None, "rank": 0}]
    assert path.change("PSI", 1) == 0
    path.psi = 6
    assert path.change("PSI", 2) == 8


# ---------- education ----------


def test_university_entry_skills_event_and_honours() -> None:
    path = start()
    with pytest.raises(RuleError):
        path.enter_education("college", [6, 6])
    assert path.enter_education("university", [4, 4], applies=[]) is True
    assert path.chars is not None and path.chars.full["EDU"] == 10
    with pytest.raises(RuleError):
        path.education_skills("Admin", "Pilot")
    with pytest.raises(RuleError):
        path.education_skills("Admin", "Admin")
    with pytest.raises(RuleError, match="specialty of electronics"):
        # Graduation raises the level-0 skill to 1, which could not then pick a specialty.
        path.education_skills("Electronics", "Science (physics)")
    path.education_skills("Admin", "Science (physics)")
    assert path.skills.level("science (physics)") == 1
    path.education_event([2, 3])  # row 5: two allies, typed
    assert len(path.associates) == 2
    path.close_event()
    assert path.graduate([6, 6]) is True
    assert path.education["honours"] and path.chars.full["EDU"] == 12
    assert path.skills.level("admin") == 1 and path.skills.level("science (physics)") == 2
    assert path.step is Step.TERM and path.terms == 1 and path.age == 22
    with pytest.raises(RuleError):
        path.enter_education("university", [6, 6])
    path.qualify("scout", "courier", [1, 1])  # 2 + INT +1 + university honors +2 = 5
    assert path.careers[0].career == "scout"


def test_failed_entry_then_a_career_then_the_draft_once() -> None:
    path = start()
    assert path.enter_education("university", [1, 1]) is False
    assert path.qualify("navy", "dock", [1, 1]) is False
    with pytest.raises(RuleError):
        path.qualify("scout", "courier", [6, 6])
    with pytest.raises(RuleError):
        path.enter_education("university", [6, 6])
    assert path.draft(2) == "navy" and path.term.get("choose_assignment")
    with pytest.raises(RuleError):
        path.qualify("scout", "courier", [6, 6])
    path.take_forced("long_haul")
    assert path.careers[0].assignment == "long_haul" and path.step is Step.BASIC_TRAINING
    path2 = start()
    path2.qualify("navy", "dock", [1, 1])
    path2.drafted = True
    with pytest.raises(RuleError):
        path2.draft(5)
    path2.qualify("drifter", "wanderer")
    assert path2.careers[0].career == "drifter"
    path3 = start()
    with pytest.raises(RuleError):
        path3.draft(1)
    path3.qualify("navy", "dock", [1, 1])
    path3.draft(5)
    assert path3.careers[0].assignment == "courier"


def test_academy_graduate_enters_trains_and_is_commissioned_with_honours() -> None:
    path = start(4, 4, 4, 4, 4, 4, 5, 6, 4, 4, 5, 4)
    assert path.enter_education("military_academy_navy", [4, 5]) is True
    assert path.skills.level("vacc suit") == 0 and path.skills.level("pilot") == 0
    path.education_event([3, 4])
    path.close_event()
    assert path.graduate([6, 5]) is True and path.education["honours"]
    assert path.chars is not None and path.chars.full["SOC"] == 10
    assert path.qualify("navy", "long_haul") is True  # entry by academy, no roll
    path.basic_training()
    assert path.step is Step.ACADEMY_SKILLS
    with pytest.raises(RuleError):
        path.academy_skills([(0, None), (1, None), (3, None)])  # Pilot needs a specialty
    with pytest.raises(RuleError):
        path.academy_skills([(1, None), (1, None), (3, None)])
    path.academy_skills([(0, "spacecraft"), (1, None), (3, None)])
    assert path.skills.level("pilot (spacecraft)") == 1
    assert path.step is Step.EARLY_COMMISSION
    path.early_commission()
    assert path.careers[0].officer_rank == 1 and path.skills.level("leadership") == 1


def test_university_early_commission_rolls_and_a_failed_academy_bars_the_first_commission() -> None:
    path = start()
    path.enter_education("university", [4, 4])
    path.education_skills("Admin", "Medic")
    path.education_event([3, 4])
    path.close_event()
    path.graduate([4, 4])
    path.qualify("navy", "dock", [4, 4])
    path.basic_training()
    assert path.step is Step.EARLY_COMMISSION
    assert path.early_commission([1, 2]) is False
    path.survival([4, 4])
    path.event([3, 4])
    path.close_event()
    assert path.step is Step.COMMISSION
    flunk = start(4, 4, 4, 4, 4, 4, 5, 6, 4, 4, 5, 4)
    flunk.enter_education("military_academy_navy", [4, 5])
    flunk.education_event([3, 4])
    flunk.close_event()
    assert flunk.graduate([1, 2]) is False
    flunk.qualify("navy", "long_haul")
    flunk.basic_training()
    assert flunk.step is Step.SURVIVAL
    flunk.survival([4, 4])
    flunk.event([3, 4])
    flunk.close_event()
    assert flunk.step is Step.ADVANCEMENT


def test_an_education_event_can_stop_graduation() -> None:
    path = start()
    path.enter_education("university", [4, 4])
    path.education_skills("Admin", "Medic")
    path.education_event([3, 4])
    path.adjust("no_graduation")
    path.close_event()
    assert path.graduate([6, 6]) is False and path.step is Step.TERM


# ---------- career terms ----------


def test_first_career_trains_in_every_service_skill_later_ones_in_one() -> None:
    path = start()
    path.qualify("navy", "dock", [4, 4])
    with pytest.raises(RuleError):
        path.basic_training(pick=2)
    path.basic_training()
    assert path.skills.level("drive") == 0 and path.skills.level("flyer") == 0
    assert path.skills.level("gun combat") == 0
    navy_term(path, advancement=(1, 1))
    path.leave()
    assert path.step is Step.MUSTER
    for _ in range(path.muster["rolls"]):
        path.muster_roll("cash", 1)
    with pytest.raises(RuleError):
        path.qualify("navy", "dock", [6, 6])
    path.qualify("scout", "courier", [4, 4])
    with pytest.raises(RuleError):
        path.basic_training()
    path.basic_training(pick=3)
    assert path.skills.level("recon") == 0 and path.skills.level("survival") is None


def test_drifter_and_citizen_style_careers_train_from_their_assignment() -> None:
    path = start()
    path.qualify("drifter", "wanderer")
    path.basic_training()
    assert path.skills.level("broker") == 0


def test_qualification_dms_previous_careers_and_worded_ones() -> None:
    path = start()
    path.careers.append(lp.CareerRecord("scout", "courier", terms=1, mustered=True))
    # p22, p34: the age DM is the sheet's to decide, never the player's to name.
    with pytest.raises(RuleError):
        path.qualify("navy", "dock", [3, 3], applies=[0])
    path.age = 30
    assert path.qualify("navy", "dock", [3, 3]) is False  # 6 + END 0 - 1 - 2
    assert path.log[-1]["dms"] == [
        {"source": "END", "value": 0},
        {"source": "DM-2 if you are aged 30 or more", "value": -2},
        {"source": "previous careers", "value": -1},
    ]
    young = start()
    assert young.qualify("navy", "dock", [3, 3]) is True  # aged 18: no age DM
    roll = next(e for e in young.log if e["what"] == "Spacers qualification")
    assert [d["source"] for d in roll["dms"]] == ["END"]
    with pytest.raises(RuleError):
        start().qualify("navy", "dock", [3, 3], applies=[4])
    noble = start(4, 4, 4, 4, 4, 4, 5, 6, 4, 4, 5, 6)
    assert noble.qualify("noble", "court") is True
    with pytest.raises(RuleError):
        start().qualify("prisoner", "inmate")


def test_skill_tables_respect_education_and_rank() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    assert "advanced_education" in path.tables() and "officer" not in path.tables()
    path.careers[0].officer_rank = 1
    assert "officer" in path.tables()
    navy_term(path, advancement=(6, 5))
    assert path.step is Step.SKILL_ROLL
    with pytest.raises(RuleError):
        path.skill_roll("dock", 1)
    path.skill_roll("officer", 5)  # Pilot (small craft or spacecraft): a choice
    assert path.pending[0]["kind"] == "choice"
    with pytest.raises(RuleError):
        path.choose(0, "capital ships")
    with pytest.raises(RuleError):
        path.choose(3)
    path.choose(0, "small craft")
    assert path.skills.level("pilot (small craft)") == 1 and path.step is Step.TERM_END


def test_survival_mishap_ejection_loses_the_term_benefit() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    assert path.survival([1, 1]) is False and path.step is Step.MISHAP
    path.mishap(3)
    assert [a["kind"] for a in path.associates] == ["enemy"]
    path.close_event()
    assert path.step is Step.TERM  # no benefit rolls: the mishap's term earns none
    assert path.careers[0].mustered and path.terms == 1


def test_natural_two_always_fails_survival() -> None:
    path = start(6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6, 6)
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    assert path.survival([1, 1]) is False


def test_a_mishap_that_keeps_you_on_goes_on_to_the_event() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([1, 2])
    path.mishap(2)
    path.close_event()
    # p16: still in the career after the survival roll, roll on the Events table.
    assert path.step is Step.EVENT and path.careers[0].lost_benefits == 1
    path.event([3, 4])
    path.close_event()
    assert path.step is Step.COMMISSION


def test_event_effects_typed_and_by_hand() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([4, 4])  # 8: roll on life events
    held = path.pending[0]
    assert held["rolls"] == [{"table": "life_events"}]
    with pytest.raises(RuleError):
        path.close_event()
    path.event_roll([4, 4])  # row 8: a contact
    assert [a["kind"] for a in path.associates] == ["contact"]
    path.adjust("rival", note="A dockside rival")
    path.adjust("dm", which="qualification", value=2)
    with pytest.raises(RuleError):
        path.adjust("dm", which="luck", value=2)
    with pytest.raises(RuleError):
        path.adjust("dance")
    path.close_event()
    assert path.dms == {"qualification": 2} and path.step is Step.COMMISSION
    with pytest.raises(RuleError):
        path.event_roll([1, 1])


def test_gain_rank_dm_and_counts_from_events() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([2, 2])  # 4: Gambler 1
    assert path.skills.level("gambler") == 1
    path.close_event()
    path.skip_commission()
    path.term.clear()
    path.term.update(kind="career")
    path.step = Step.EVENT
    path.event([5, 6])  # 11: D3 contacts, by hand
    assert path.pending[0]["applied"] == [{"by_hand": {"contact": "D3"}}]
    path.adjust("contact")
    path.close_event()


def test_promotion_event_skips_the_roll_and_a_benefit_dm_lands_on_muster() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([6, 6])  # 12: promoted
    path.close_event()
    path.skip_commission()
    assert path.advancement() is True and path.careers[0].rank == 1
    assert path.skills.level("mechanic") == 1  # rank 1 bonus
    path.skill_roll("personal_development", 1)
    assert path.step is Step.TERM_END
    path.dms["benefit"] = 1
    path.leave()
    rolls = path.muster["rolls"]
    assert rolls == 2  # one term, rank 1
    path.muster_roll("cash", 6)  # 6 + 1 = row 7
    assert path.credits == 700


def test_an_event_promotion_can_be_taken_as_the_commission_without_a_roll() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([6, 6])  # 12: promoted
    path.close_event()
    assert path.step is Step.COMMISSION
    assert path.commission([]) is True
    record = path.careers[0]
    assert record.officer and record.officer_rank == 1
    # p16 errata: advancement is still rolled, and with the promotion spent it is a real roll.
    assert "promoted" not in path.term and path.step is Step.ADVANCEMENT
    assert path.advancement([6, 6]) is True
    assert record.officer_rank == 2


def test_commission_rules_first_term_or_soc_nine() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([1, 5])  # 6: advancement DM +2, also usable on commission
    path.close_event()
    assert path.commission([3, 3]) is True  # 6 + SOC 0 + 2
    assert path.careers[0].officer_rank == 1 and path.skills.level("leadership") == 1
    assert path.step is Step.ADVANCEMENT  # p16 errata: advancement follows any commission roll
    # p16 "also": the event's DM helped the commission and still counts on this advancement.
    assert path.dms.get("advancement") == 2
    assert path.advancement([3, 2]) is True  # 5 + EDU 0 + 2 makes Long haul's EDU 7+
    assert "advancement" not in path.dms  # spent there

    failed = start()
    failed.qualify("navy", "long_haul", [4, 4])
    failed.basic_training()
    failed.survival([4, 4])
    failed.event([3, 4])
    failed.close_event()
    assert failed.commission([1, 2]) is False
    assert failed.step is Step.ADVANCEMENT  # p16: advancement whatever a commission's outcome
    low = start()
    low.qualify("navy", "long_haul", [4, 4])
    low.basic_training()
    navy_term(low, advancement=(4, 4))
    low.skill_roll("service_skills", 2)
    low.stay()
    low.continue_career()
    low.skill_roll("service_skills", 2)
    low.survival([4, 4])
    low.event([3, 4])
    low.close_event()
    assert low.step is Step.ADVANCEMENT  # SOC 7, second term: no commission


def test_commission_penalty_per_term_and_the_benefit_rank_sum() -> None:
    path = start(4, 4, 4, 4, 4, 4, 5, 6, 4, 4, 5, 6)  # SOC 11
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(4, 4))
    path.skill_roll("service_skills", 2)
    path.stay()
    path.continue_career()
    path.skill_roll("service_skills", 2)
    path.survival([4, 4])
    path.event([3, 4])
    path.close_event()
    assert path.step is Step.COMMISSION
    path.commission([5, 5])
    roll = next(e for e in reversed(path.log) if e["what"] == "commission")
    assert roll["dms"][1] == {"source": "terms after the first", "value": -1}
    record = path.careers[0]
    assert record.enlisted_rank == 1 and record.benefit_rank == 2


def test_advancement_natural_twelve_keeps_you_in() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(6, 6))
    path.skill_roll("personal_development", 1)
    with pytest.raises(RuleError):
        path.leave()
    path.stay()
    path.continue_career()
    assert path.step is Step.SKILL_ROLL


def test_rank_bonus_floors_soc_for_officers() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    record = path.careers[0]
    record.officer_rank = 4
    path.term["promoted"] = True
    path.survival([4, 4])
    path.event([3, 4])
    path.close_event()
    path.advancement()
    assert path.chars is not None and path.chars.full["SOC"] == 10
    record.officer_rank = 6
    path.term["promoted"] = True
    path.skill_roll("personal_development", 1)
    path.stay()
    path.continue_career()
    path.skill_roll("personal_development", 1)
    path.survival([4, 4])
    path.event([6, 6])
    path.close_event()
    path.advancement()
    assert record.officer_rank == 6


def test_an_event_sends_you_to_prison_with_parole() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([4, 5])  # 9: next career prisoner
    path.close_event()
    path.skip_commission()
    path.advancement([3, 3])
    path.skill_roll("personal_development", 1)
    assert path.step is Step.MUSTER  # forced out by the sentence
    while path.step is Step.MUSTER:
        path.muster_roll("benefits", 4)
    assert [a["kind"] for a in path.associates].count("contact") >= 1
    with pytest.raises(RuleError):
        path.qualify("scout", "courier", [6, 6])
    with pytest.raises(RuleError):
        path.finish()
    path.take_forced("inmate")
    assert path.pending[0]["kind"] == "parole"
    path.roll_parole([6])
    assert path.parole == 10
    path.basic_training(pick=0)
    path.survival([1, 1])
    path.mishap(4)
    path.close_event()
    path.event([3, 4])  # p53: a prisoner's mishap never ejects, so the event follows
    path.close_event()
    path.advancement([4, 4])  # 8 + INT DM +1 = 9, not above 10
    assert path.term["must_stay"]
    path.skill_roll("personal_development", 1)
    path.stay()
    assert path.qualify("prisoner", "inmate") is True  # a new assignment, freely
    path.term.clear()


def test_ageing_from_the_fourth_term_with_a_crisis() -> None:
    path = start(1, 1, 4, 4, 4, 4, 5, 6, 4, 4, 5, 4)  # STR 2
    path.terms = 3
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(4, 4))
    path.skill_roll("service_skills", 2)
    assert path.step is Step.AGEING
    path.age_roll([1, 1])  # 2 - 4 terms = -2: three physical by 1
    with pytest.raises(RuleError):
        path.age_picks(by_one=["STR", "STR", "DEX"])
    assert path.age_picks(by_one=["STR", "DEX", "END"]) is False
    path2 = start(1, 1, 4, 4, 4, 4, 5, 6, 4, 4, 5, 4)
    path2.terms = 3
    path2.qualify("navy", "long_haul", [4, 4])
    path2.basic_training()
    navy_term(path2, advancement=(4, 4))
    path2.skill_roll("service_skills", 2)
    path2.age_roll([1, 1])
    assert path2.age_picks(by_one=["STR", "DEX", "END"]) is False
    path3 = start(1, 1, 4, 4, 4, 4, 5, 6, 4, 4, 5, 4)
    path3.terms = 5
    path3.qualify("navy", "long_haul", [4, 4])
    path3.basic_training()
    navy_term(path3, advancement=(4, 4))
    path3.skill_roll("service_skills", 2)
    path3.age_roll([1, 1])  # 2 - 6 = -4: two by 2, one by 1
    assert path3.age_picks(by_two=["STR", "DEX"], by_one=["END"]) is True
    path3.ageing_crisis(3)
    assert path3.debt == 30_000 and path3.crisis and path3.chars and path3.chars.full["STR"] == 1
    path3.leave()
    while path3.step is Step.MUSTER:
        path3.muster_roll("cash", 1)
    path3.qualify("scout", "courier", [6, 6])
    assert path3.careers[-1].career == "navy" and path3.term["failed_qualification"]


def test_an_ageing_crisis_unpaid_is_death() -> None:
    path = start(1, 1, 4, 4, 4, 4, 5, 6, 4, 4, 5, 4)
    path.terms = 5
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(4, 4))
    path.skill_roll("service_skills", 2)
    path.age_roll([1, 1])
    path.age_picks(by_two=["STR", "DEX"], by_one=["END"])
    path.ageing_crisis(None)
    assert path.step is Step.DEAD
    with pytest.raises(RuleError):
        path.ageing_crisis(1)
    with pytest.raises(RuleError):
        path.age_picks()


def test_mustering_out_cash_limits_gambler_and_pension() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    record = path.careers[0]
    record.terms = 4
    record.rank = 5
    navy_term(path, advancement=(1, 2))
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    if path.step is Step.AGEING:
        path.age_roll([6, 6])
    assert path.step is Step.MUSTER
    assert path.muster == {"rolls": 5 + 3, "dm": 1}
    assert path.pension == 10_000
    path.skills.set("Gambler", 0)
    path.muster_roll("cash", 1)
    assert path.credits == 300  # 1 + rank 5 + Gambler
    path.muster_roll("cash", 1)
    path.muster_roll("cash", 1)
    with pytest.raises(RuleError):
        path.muster_roll("cash", 1)
    with pytest.raises(RuleError):
        path.muster_roll("loot", 1)
    path.muster_roll("benefits", 5)  # 6: 2D ship shares
    path.roll_shares([3, 4])
    assert path.ship_shares == 7
    path.muster_roll("benefits", 1)  # 2: Weapon
    path.muster_roll("benefits", 2)  # 3: a choice
    path.choose(1)
    assert path.ship_shares == 9
    path.muster_roll("benefits", 3)  # 4: contact
    path.muster_roll("benefits", 4)  # 5: one of three skills
    path.choose(2)
    assert path.skills.level("stealth") == 1 and path.items == ["Weapon"]
    assert path.step is Step.TERM and record.mustered


def test_finishing_musters_out_and_the_group_steps() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(4, 4))
    path.skill_roll("personal_development", 1)
    path.stay()
    path.continue_career()
    path.skill_roll("personal_development", 1)
    path.survival([4, 4])
    path.event([3, 4])
    path.close_event()
    path.advancement([1, 2])
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    path.finishing = True
    path.leave()
    while path.step is Step.MUSTER:
        path.muster_roll("cash", 6)
    assert path.step is Step.DONE
    assert path.connection("Pilot (spacecraft)", "Bryn") == 1
    with pytest.raises(RuleError):
        path.connection("Medic", "Bryn")
    with pytest.raises(RuleError):
        path.connection("Jack-of-all-Trades", "Cass")
    path.skills.set("Medic", 3)
    with pytest.raises(RuleError):
        path.connection("Medic", "Cass")  # never above 3, and the refusal costs no slot
    path.skills.set("Medic", 2)
    assert path.connection("Medic", "Cass") == 3
    with pytest.raises(RuleError):
        path.connection("Admin", "Dee")
    assert path.package_skill("crew", 2) == 1 and path.package_skills == ["crew:2"]
    with pytest.raises(RuleError):
        path.package_skill("crew", 2)
    with pytest.raises(RuleError):
        path.package_skill("nobody", 0)
    with pytest.raises(RuleError):
        path.package_skill("crew", 9)
    with pytest.raises(RuleError):
        path.package_skill("other", 0)
    path.change("END", -2, injury=True)
    path.injuries[0]["career"] = "navy"
    with pytest.raises(RuleError):
        path.medical_care(0, [9, 9])
    with pytest.raises(RuleError):
        path.medical_care(0.0, [4, 4])  # type: ignore[arg-type]
    assert len(path.injuries) == 1
    owed = path.medical_care(0, [4, 4])  # 8 + rank 0: 100% for this group
    assert owed == 0 and path.chars is not None and path.chars.full["END"] == 8
    with pytest.raises(RuleError):
        path.medical_care(0, [4, 4])
    path.debt = path.credits + 500
    assert path.settle_debt() == 500 and path.credits == 0


def test_finish_straight_from_a_term_start() -> None:
    path = start()
    path.finish()
    assert path.step is Step.DONE


def test_medical_cover_bands() -> None:
    assert lp.medical_cover("navy", 4) == 75 and lp.medical_cover("navy", 3) == 0
    assert lp.medical_cover("scout", 8) == 50 and lp.medical_cover("drifter", 12) == 75
    assert lp.medical_cover("merchant", 12) == 100
    assert [lp.rank_bonus_rolls(r) for r in range(7)] == [0, 1, 1, 2, 2, 3, 3]


def test_change_assignment_within_a_career_keeps_rank() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path, advancement=(5, 5))
    path.skill_roll("personal_development", 1)
    path.term = {}
    path.step = Step.TERM
    assert path.qualify("navy", "dock", [5, 5]) is True
    assert path.careers[0].assignment == "dock" and path.careers[0].rank == 1
    path.term = {}
    path.step = Step.TERM
    assert path.qualify("navy", "long_haul", [1, 1]) is False
    assert path.careers[0].assignment == "dock" and path.step is Step.SKILL_ROLL
    with pytest.raises(RuleError):
        path.step = Step.TERM
        path.qualify("scout", "courier", [6, 6])


def test_a_lifepath_round_trips_through_json() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    again = lp.from_dict(lp.to_dict(path), RULES)
    assert lp.to_dict(again) == lp.to_dict(path)
    again.close_event()
    assert again.step is Step.COMMISSION


def test_by_hand_notes_and_choices_block_the_next_step() -> None:
    path = start()
    path.pending.append({"kind": "text", "source": "a note", "text": "Do a thing."})
    with pytest.raises(RuleError):
        path.qualify("navy", "long_haul", [4, 4])
    path.acknowledge()
    with pytest.raises(RuleError):
        path.acknowledge()
    with pytest.raises(RuleError):
        path.choose()
    with pytest.raises(RuleError):
        path.roll_shares([1])
    with pytest.raises(RuleError):
        path.roll_parole([1])
    with pytest.raises(RuleError):
        path.close_event()
    with pytest.raises(RuleError):
        path.adjust("ally")


def test_event_checks_and_more_adjustments() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([1, 2])  # 3: words only
    path.skills.set("Gambler", 1)
    path.parole = 5  # only a prisoner's threshold moves
    assert path.event_check([4, 3], 8, skill="Gambler") is True
    assert path.event_check([1, 1], 8, characteristic="SOC") is False
    for kind, args in [
        ("skill", {"skill": "Melee (unarmed)"}),
        ("characteristic", {"characteristic": "STR", "change": -1, "injury": True}),
        ("convert_associate", {"index": 0, "to": "enemy"}),
        ("benefit_rolls", {"change": 1}),
        ("benefit_rolls", {"change": -1}),
        ("credits", {"change": 500}),
        ("debt", {"change": 100}),
        ("ship_shares", {"change": 1}),
        ("item", {"name": "A keepsake"}),
        ("parole", {"change": 2}),
        ("psi", {"value": 7}),
        ("table", {"table": "injury"}),
        ("must_continue", {}),
        ("promotion", {}),
        ("eject", {}),
        ("stay", {}),
        ("next_career", {"career": "scout"}),
    ]:
        if kind == "convert_associate":
            path.associates.append({"kind": "ally", "note": "x"})
        path.adjust(kind, **args)
    assert path.skills.level("melee (unarmed)") == 1 and path.injuries[0]["career"] == "navy"
    assert path.credits == 500 and path.debt == 100 and path.psi == 7
    with pytest.raises(RuleError):
        path.adjust("convert_associate", index=9, to="enemy")
    path.event_roll([2])
    path.close_event()


# ---------- review: retries, references and JSON ----------


def test_bad_dice_spend_no_event_dm_and_a_promotion_spends_it() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 3])  # 6: advancement DM+2
    path.close_event()
    path.skip_commission()
    with pytest.raises(RuleError):
        path.advancement([9, 1])
    assert path.dms == {"advancement": 2} and path.step is Step.ADVANCEMENT
    path.advancement([3, 3])
    assert path.dms == {}
    promoted = start()
    promoted.qualify("navy", "long_haul", [4, 4])
    promoted.basic_training()
    promoted.survival([4, 4])
    promoted.dms["advancement"] = 2
    promoted.event([6, 6])  # 12: promotion
    promoted.close_event()
    promoted.skip_commission()
    promoted.advancement()
    assert promoted.dms == {} and promoted.careers[0].rank == 1


def test_a_refused_choice_changes_nothing_and_can_be_retried() -> None:
    path = start()
    path._entry("Electronics and Gambler 1", "test")
    assert path.pending[0]["kind"] == "choice"
    with pytest.raises(RuleError):
        path.choose(0, "telepathy")
    with pytest.raises(RuleError):
        path.choose(True)  # type: ignore[arg-type]
    assert path.skills.level("gambler") is None and path.pending
    path.choose(0, "comms")
    assert path.skills.level("gambler") == 1 and path.skills.level("electronics (comms)") == 1
    assert not path.pending
    path._entry("Vacc Suit and Pilot", "test")
    path.choose(0, "small craft")  # the specialty is Pilot's; Vacc Suit takes none
    assert path.skills.level("vacc suit") == 1 and path.skills.level("pilot (small craft)") == 1


def test_bad_dice_leave_parole_ageing_crisis_and_event_rolls_open() -> None:
    path = start()
    path.forced_next = {"career": "prisoner", "why": "test"}
    path.take_forced("inmate")
    with pytest.raises(RuleError):
        path.roll_parole([7])
    assert path.pending[0]["kind"] == "parole"
    path.roll_parole([6])
    navy = start()
    navy.qualify("navy", "long_haul", [4, 4])
    navy.basic_training()
    navy.survival([4, 4])
    navy.event([1, 1])  # 2: a mishap roll, kept on
    with pytest.raises(RuleError):
        navy.event_roll([9])
    assert navy.pending[0]["rolls"] == [{"table": "mishap"}]
    navy.event_roll([3])  # made an enemy
    assert [a["kind"] for a in navy.associates] == ["enemy"]
    crisis = start()
    crisis.pending.append({"kind": "crisis", "source": "aging crisis", "aged": ["STR"]})
    with pytest.raises(RuleError):
        crisis.ageing_crisis(0)
    assert crisis.pending[0]["kind"] == "crisis" and crisis.debt == 0


def test_a_paroled_prisoner_is_released() -> None:
    path = start()
    path.forced_next = {"career": "prisoner", "why": "test"}
    path.take_forced("inmate")
    path.roll_parole([1])  # threshold 5
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    path.close_event()
    assert path.advancement([3, 3]) is False  # 6 + INT DM +1 = 7: short of 9, above 5
    assert path.step is Step.MUSTER
    assert path.last_left is not None and path.last_left["career"] == "prisoner"


def test_an_event_draft_holds_the_row_assignment() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    path.adjust("table", table="draft")
    path.event_roll([5])  # scouts, as couriers
    assert path.forced_next == {"career": "scout", "why": "draft", "assignment": "courier"}
    assert path.drafted
    with pytest.raises(RuleError):
        path.adjust("table", table="nowhere")


def test_event_effects_lose_benefits_by_hand_and_change_characteristics() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([5, 5])  # 10: lose every benefit, typed
    assert path.pending[0]["applied"] == [{"lose_benefit": "all"}]
    assert path.careers[0].no_benefits
    student = start()
    student.enter_education("university", [4, 4], applies=[])
    student.education_skills("Admin", "Medic")
    soc = student._body().full["SOC"]
    student.education_event([6, 6])  # row 12: SOC +1, typed
    assert student._body().full["SOC"] == soc + 1


def test_previous_career_dm_counts_other_careers_only() -> None:
    path = start()
    path.careers = [lp.CareerRecord("navy", "long_haul", terms=1)]
    path.current = 0
    assert path._qualify_dms(RULES.career("navy"), "dock", ()) == []
    assert [d.value for d in path._qualify_dms(RULES.career("scout"), "courier", ())] == [-1]


def test_a_new_assignment_of_the_career_just_left_may_be_tried() -> None:
    path = start()
    path.qualify("agent", "law", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    path.close_event()
    path.advancement([3, 3])
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    path.leave()
    while path.step is Step.MUSTER:
        path.muster_roll("cash", 1)
    assert path.last_left is not None and path.last_left["assignment"] == "law"
    with pytest.raises(RuleError):
        path.qualify("agent", "law", [6, 6])
    assert path.qualify("agent", "intel", [6, 6]) is True


def test_no_quick_return_when_thrown_out_or_where_assignments_change_within() -> None:
    thrown = start()
    thrown.qualify("agent", "law", [4, 4])
    thrown.basic_training()
    thrown.survival([1, 1])
    thrown.mishap(4)
    thrown.close_event()
    assert thrown.step is Step.TERM and thrown.last_left is not None
    with pytest.raises(RuleError):
        thrown.qualify("agent", "intel", [6, 6])
    navy = start()
    navy.qualify("navy", "long_haul", [4, 4])
    navy.basic_training()
    navy.survival([1, 1])
    navy.mishap(4)
    navy.close_event()
    with pytest.raises(RuleError):
        navy.qualify("navy", "dock", [6, 6])


def test_medical_cover_only_for_the_careers_the_table_lists() -> None:
    assert lp.medical_cover("prisoner", 12) == 0 and lp.medical_cover("psion", 12) == 0
    assert lp.medical_cover("navy", 8) == 100


def test_a_pack_naming_missing_careers_or_tables_is_refused() -> None:
    def broken(**change: Any) -> dict[str, Any]:
        navy = copy.deepcopy(NAVY)
        navy["events"]["9"]["effects"] = [change]
        return {**PACK, "careers": [navy, DRIFTER, PRISONER, SCOUT, NOBLE]}

    with pytest.raises(RuleError, match="no career"):
        rules_from_pack(broken(next_career="pirate"))
    with pytest.raises(RuleError, match="no table"):
        rules_from_pack(broken(roll="nowhere"))
    draft = copy.deepcopy(PACK)
    draft["tables"][0]["rows"][0]["career"] = "pirate"
    with pytest.raises(RuleError, match="no career"):
        rules_from_pack(draft)
    academy = copy.deepcopy(PACK)
    academy["education"][1]["id"] = "military_academy_army"
    with pytest.raises(RuleError, match="academy"):
        rules_from_pack(academy)


def test_adjustments_take_whole_numbers_and_move_rolls_left_at_muster() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path)
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    path.leave()
    left = path.muster["rolls"]
    path.adjust("benefit_rolls", change=1)
    assert path.muster["rolls"] == left + 1
    path.adjust("benefit_rolls", change=-1)
    assert path.muster["rolls"] == left
    with pytest.raises(RuleError):
        path.adjust("skill", skill="Admin", speciality=5)
    path.adjust("benefit_rolls", change=-left)
    assert path.step is Step.TERM and path.careers[0].mustered  # nothing left to roll
    with pytest.raises(RuleError):
        path.adjust("credits", change="500")
    with pytest.raises(RuleError):
        path.adjust("credits")
    with pytest.raises(RuleError):
        path.adjust("item", name="")


def test_a_later_career_trains_only_in_a_skill() -> None:
    scout = copy.deepcopy(SCOUT)
    scout["skill_tables"]["service_skills"][5] = "+1 END"
    rules = rules_from_pack({**PACK, "careers": [NAVY, DRIFTER, PRISONER, scout, NOBLE]})
    path = Lifepath("Ash", rules)
    path.roll_characteristics([3, 4, 4, 4, 4, 4, 4, 5, 4, 5, 3, 4])
    path.assign(ORDER)
    path.careers = [
        lp.CareerRecord("navy", "long_haul", terms=1, mustered=True),
        lp.CareerRecord("scout", "courier"),
    ]
    path.current = 1
    path.term = {"kind": "career", "first_ever": False}
    path.step = Step.BASIC_TRAINING
    with pytest.raises(RuleError):
        path.basic_training(5)
    path.basic_training(0)
    assert path.skills.level("admin") == 0


def test_ageing_with_no_effect_ends_the_term() -> None:
    path = start()
    path.careers = [lp.CareerRecord("navy", "long_haul", terms=3)]
    path.current = 0
    path.terms = 3
    path.term = {"kind": "career"}
    path.step = Step.AGEING
    path.age_roll([6, 6])  # 12 - 4 terms: no effect
    assert path.step is Step.TERM_END and path.terms == 4 and not path.pending


def test_connections_wait_for_the_end_and_saved_data_is_its_own_copy() -> None:
    path = start()
    with pytest.raises(RuleError):
        path.connection("Medic", "Bryn")
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    saved = lp.to_dict(path)
    again = lp.from_dict(json.loads(json.dumps(saved)), RULES)
    assert lp.to_dict(again) == saved
    path.close_event()
    assert saved["pending"] and saved["step"] == "event"
    path.finish() if path.step is Step.TERM else None
    path.skip_commission()
    path.advancement([3, 3])
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    path.leave()
    path.finishing = True
    while path.step is Step.MUSTER:
        path.muster_roll("cash", 1)
    assert path.step is Step.DONE


def test_a_connection_with_no_room_under_the_limits_keeps_its_slot() -> None:
    path = start()
    path.finish()
    path._body().full.update(INT=1, EDU=1)  # room for 6 levels in all
    path.skills.set("Admin", 3)
    path.skills.set("Broker", 3)
    assert path._total_levels() >= 6
    with pytest.raises(RuleError):
        path.connection("Pilot (spacecraft)", "Bryn")
    assert path.connections == []


def test_a_forced_career_already_being_served_is_cleared_at_term_end() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    path.forced_next = {"career": "navy", "why": "test"}
    path.close_event()
    path.skip_commission()
    path.advancement([3, 3])
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    assert path.forced_next is None and path.step is Step.TERM_END


def test_a_later_career_trains_in_one_side_of_an_or() -> None:
    path = start()
    path.careers = [
        lp.CareerRecord("scout", "courier", terms=1, mustered=True),
        lp.CareerRecord("navy", "long_haul"),
    ]
    path.current = 1
    path.term = {"kind": "career", "first_ever": False}
    path.step = Step.BASIC_TRAINING
    with pytest.raises(RuleError):
        path.basic_training(5)  # Drive or Flyer: which?
    with pytest.raises(RuleError):
        path.basic_training(0, option=3)
    path.basic_training(5, option=1)
    assert path.skills.level("flyer") == 0 and path.skills.level("drive") is None


def test_a_refused_benefit_spends_no_roll() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    navy_term(path)
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    path.leave()
    left = path.muster["rolls"]
    path.dms["benefit"] = 1
    with pytest.raises(RuleError):
        path.muster_roll("benefits", 9)
    assert path.muster["rolls"] == left and path.dms == {"benefit": 1}


def test_an_event_naming_the_current_career_keeps_the_traveller_on() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    path.adjust("next_career", career="navy")
    path.close_event()
    path.skip_commission()
    path.advancement([3, 3])
    path.skill_roll("personal_development", 1) if path.step is Step.SKILL_ROLL else None
    assert path.forced_next is None and path.term["must_stay"]
    with pytest.raises(RuleError):
        path.leave()
    first = start()
    first.qualify("navy", "long_haul", [4, 4])
    with pytest.raises(RuleError):
        first.basic_training(option=0)


def test_an_either_characteristic_roll_takes_the_better_dm_unless_one_is_named() -> None:
    path = start()  # DEX 8 (DM+0), INT 9 (DM+1); dock survival is DEX or INT 5+
    path.qualify("navy", "dock", [4, 4])
    path.basic_training()
    snap = lp.to_dict(path)
    assert path.survival([1, 3]) is True  # 4 + INT's +1
    named = lp.from_dict(snap, RULES)
    assert named.survival([1, 3], characteristic="DEX") is False


def test_an_untested_psi_is_passed_over_in_an_either_roll() -> None:
    path = start()  # INT 9, DM+1; PSI never tested
    ok, total, _ = path._roll("test", [3, 4], Target(("PSI", "INT"), 8))
    assert ok and total == 8
    with pytest.raises(RuleError):
        path._roll("test", [3, 4], Target(("PSI",), 8))


def test_an_event_keeps_the_words_its_pack_left_untyped_and_an_injury_rolls_1d() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path._hold("words", "Something in words.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    path._hold("typed", "Gain a Contact.", [{"contact": 1}], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    words, typed = path.pending[-2:]
    assert words["untyped"] == [{"text": "Something in words.", "table": None, "covered": []}]
    # The words stay beside what was typed from them, so a part left untyped is offered.
    assert typed["untyped"] == [
        {"text": "Gain a Contact.", "table": None, "covered": [{"contact": 1}]}
    ]
    path.pending[:] = [words]
    dex = path._body().full["DEX"]  # pyright: ignore[reportPrivateUsage]
    assert path.injury_roll("dex", [3]) == 3
    assert path._body().full["DEX"] == max(0, dex - 3)  # pyright: ignore[reportPrivateUsage]
    assert path.injuries[-1]["characteristic"] == "DEX"
    with pytest.raises(RuleError):
        path.injury_roll("INT", [3])


def test_an_event_can_send_the_traveller_to_the_careers_mishaps() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path._hold("words", "If you fail, roll on the Mishap Table.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    path.adjust("table", table="mishap")
    assert path.pending[0]["rolls"] == [{"table": "mishap"}]
    path.event_roll([1])
    assert "\nmishap: " in path.pending[0]["text"]


def test_a_worded_events_steps_keep_what_they_did_and_roll_once() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path._hold("words", "Roll SOC 8+. If you succeed, gain a Contact.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    held = path.pending[0]
    assert path.event_check([6, 6], 8, characteristic="SOC", step=0) is True
    assert held["outcome"] == "success"
    assert held["steps"]["0"]["check"] == "success"
    with pytest.raises(RuleError):
        path.event_check([1, 1], 8, characteristic="SOC", step=0)
    path.adjust("contact", 1)
    assert held["steps"]["1"]["applied"] == [{"kind": "contact", "args": {}}]
    path.injury_roll("STR", [2], step=2)
    with pytest.raises(RuleError):
        path.injury_roll("STR", [2], step=2)
    with pytest.raises(RuleError):
        path.adjust("contact", STEP_MAX)
    with pytest.raises(RuleError):
        path.event_check([1, 1], 8, characteristic="PSI", step=3)  # untested PSI has no DM
    path.psi = 9
    path.event_check([4, 4], 8, characteristic="PSI", step=3)


def test_an_event_held_before_words_were_kept_keeps_its_own_words_after_a_table_roll() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path._hold("old", "Roll on the Mishap Table.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    held = path.pending[0]
    del held["untyped"]
    held["rolls"].append({"table": "mishap"})
    path.event_roll([2])
    assert held["untyped"][0] == {"text": "Roll on the Mishap Table.", "table": None}


GEAR_PACK = {
    **PACK,
    "benefit_items": [
        {"id": "weapon", "name": "Weapon", "budget": 500, "tl": 9,
         "from": ["weapons:melee", "weapons:slug"], "repeat_skills": ["Gun Combat"]},
        {"id": "trinket", "name": "Trinket"},
    ],
    "weapons": [
        {"id": "club", "name": "Club", "category": "melee", "cost": 10, "tl": 1, "damage": "2D"},
        {"id": "rifle", "name": "Rifle", "category": "slug", "cost": 400, "tl": 8},
        {"id": "laser", "name": "Laser", "category": "energy", "cost": 300, "tl": 9},
        {"id": "railgun", "name": "Railgun", "category": "slug", "cost": 9000, "tl": 9},
        {"id": "smart", "name": "Smart Gun", "category": "slug", "cost": 100, "tl": 14},
        {"id": "free", "name": "Unpriced", "category": "slug", "tl": 1},
    ],
}  # fmt: skip


def test_a_budget_benefit_waits_for_the_thing_it_buys() -> None:
    from jbrain.rpg.traveller.careers import Item

    rules = rules_from_pack(GEAR_PACK)
    assert [g.name for g in rules.gear_for("Weapon")] == ["Club", "Rifle"]
    path = start()
    path.rules = rules
    path._apply(Item("Weapon"), source="navy benefit")  # pyright: ignore[reportPrivateUsage]
    path._apply(Item("Trinket"), source="navy benefit")  # pyright: ignore[reportPrivateUsage]
    assert path.items == ["Trinket"]
    assert path.pending[-1] == {"kind": "item", "source": "navy benefit", "benefit": "Weapon"}
    path.pending[:] = path.pending[-1:]
    with pytest.raises(RuleError):
        path.pick_item("weapons:railgun")
    with pytest.raises(RuleError):
        path.pick_item("weapons:laser")
    with pytest.raises(RuleError):
        path.pick_item(skill="Gun Combat")  # a first Weapon is a weapon
    assert path.pick_item("weapons:rifle") == "Rifle"
    assert path.items == ["Trinket", "Rifle"] and not path.pending
    path._apply(Item("Weapon"), source="navy benefit")  # pyright: ignore[reportPrivateUsage]
    assert path.repeats("Weapon")
    with pytest.raises(RuleError):
        path.pick_item(skill="Pilot")
    with pytest.raises(RuleError):
        path.pick_item("weapons:club", skill="Gun Combat")
    path.pick_item(skill="Gun Combat", speciality="slug")
    assert path.skills.specialities["gun combat"]["slug"] == 1
    with pytest.raises(RuleError):
        path.pick_item("weapons:club")


def test_a_benefit_item_needs_a_known_gear_section() -> None:
    bad = {**GEAR_PACK, "benefit_items": [{"name": "Weapon", "budget": 5, "from": ["ships"]}]}
    with pytest.raises(RuleError):
        rules_from_pack(bad)
    with pytest.raises(RuleError):
        rules_from_pack({**GEAR_PACK, "benefit_items": [{"name": "Weapon", "budget": 5}]})
    with pytest.raises(RuleError):
        rules_from_pack(
            {**GEAR_PACK, "benefit_items": [{"name": "W", "budget": -1, "from": ["armour"]}]}
        )


def test_an_associate_gets_the_players_own_line_about_them() -> None:
    path = start()
    path.associates.append({"kind": "ally", "note": "navy event 5"})
    path.describe_associate(0, "  My old flight instructor,\n who still owes me one. ")
    assert path.associates[0]["about"] == "My old flight instructor, who still owes me one."
    path.describe_associate(0, None)
    assert path.associates[0]["about"] == ""
    with pytest.raises(RuleError):
        path.describe_associate(1, "Nobody.")
    with pytest.raises(RuleError):
        path.describe_associate(0, "x" * (lp.ABOUT_MAX + 1))


def test_a_budget_with_nothing_to_buy_is_kept_by_name_and_the_books_items_stay() -> None:
    from jbrain.rpg.traveller.careers import Item

    pack = {
        **GEAR_PACK,
        "benefit_items": [{"id": "relic", "name": "Relic", "budget": 1, "from": ["armour"]}],
    }
    rules = rules_from_pack(pack)
    assert "yacht" in rules.items and rules.gear_for("Relic") == []
    path = start()
    path.rules = rules
    path._apply(Item("Relic"), source="x")  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    with pytest.raises(RuleError):
        path.pick_item("armour:anything")
    assert path.pick_item() == "Relic" and path.items[-1] == "Relic" and not path.pending
    # A repeat with nothing to buy still offers its skill.
    rules = rules_from_pack(
        {**GEAR_PACK, "benefit_items": [{"id": "r", "name": "Relic", "budget": 1,
                                         "from": ["armour"], "repeat_skills": ["Gambler"]}]}
    )  # fmt: skip
    path.rules = rules
    path._apply(Item("Relic"), source="x")  # pyright: ignore[reportPrivateUsage]
    path.pick_item(skill="Gambler")
    assert path.skills.level("gambler") is not None and not path.pending


def test_a_budget_benefit_kept_by_name_can_be_chosen_later() -> None:
    path = start()
    path.rules = rules_from_pack(GEAR_PACK)
    path.items[:] = ["Trinket", "Weapon"]
    with pytest.raises(RuleError):
        path.reopen_item(0)  # a plain item has nothing to choose
    with pytest.raises(RuleError):
        path.reopen_item(5)
    path.reopen_item(1)
    assert path.items == ["Trinket"] and path.pending[0]["benefit"] == "Weapon"
    assert path.pick_item("weapons:club") == "Club" and path.items == ["Trinket", "Club"]


def test_a_benefit_is_reopened_only_when_nothing_is_open_and_there_is_gear() -> None:
    path = start()
    path.rules = rules_from_pack(GEAR_PACK)
    path.items[:] = ["Weapon"]
    path.pending.append({"kind": "text", "source": "x", "text": "y"})
    with pytest.raises(RuleError):
        path.reopen_item(0)  # something else is open
    path.pending.clear()
    path.rules = rules_from_pack(
        {**GEAR_PACK, "benefit_items": [{"name": "Weapon", "budget": 0, "from": ["armour"]}]}
    )
    with pytest.raises(RuleError):
        path.reopen_item(0)


# ---------- the rulebook audit: creation ----------


def _rules_with(**careers: dict[str, Any]) -> Any:
    """The invented pack with some careers changed or added."""
    pack = copy.deepcopy(PACK)
    pack["careers"] = [careers.pop(c["id"], c) for c in pack["careers"]] + list(careers.values())
    return rules_from_pack(pack)


def _student(rules: Any = RULES) -> Lifepath:
    path = Lifepath("Ash", rules)
    path.roll_characteristics([3, 4, 4, 4, 4, 4, 4, 5, 4, 5, 3, 4])
    path.assign(ORDER)
    path.background(list(lp.BACKGROUND_SKILLS[: path.background_count()]))
    path.enter_education("university", [4, 4])
    path.education_skills("Admin", "Medic")
    return path


def test_an_education_event_that_fails_graduation_stops_it() -> None:
    path = _student()
    path.pending.clear()
    path._hold("pre career 3", "You crash.", [{"fail_graduation": True}], Step.GRADUATION)  # pyright: ignore[reportPrivateUsage]
    path.close_event()
    assert path.graduate([6, 6]) is False  # p15: "You crash and fail to graduate."
    assert path.education["graduated"] is False and path.step is Step.TERM


WAR = (
    "War comes. You can either flee and join the Drifter career next term or be drafted "
    "(roll 1D: 1-3 Navy, 4-6 Scout). Either way, you do not graduate this term. However, if "
    "you roll SOC 9+, you avoid the draft."
)


def test_the_war_event_drafts_on_its_own_list_and_ends_the_course() -> None:
    path = _student()
    path._hold("pre career 11", WAR, [], Step.GRADUATION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    assert path.event_check([1, 2], 9, characteristic="SOC", step=0) is False
    path.adjust("table", step=1, table="war_draft")
    assert path.event_roll([5]) == "Drafted into the Scout."
    assert path.forced_next is not None and path.forced_next["career"] == "scout"
    assert path.term["no_graduation"] and not path.drafted  # not the once-a-life Draft
    path.close_event()
    assert path.graduate([6, 6]) is False
    path.take_forced("courier")
    assert path.careers[0].career == "scout"
    with pytest.raises(RuleError):
        path.adjust("table", table="war_draft")  # no event open


def test_fleeing_the_war_draft_is_drifter_next_term_without_graduating() -> None:
    path = _student()
    path._hold("pre career 11", WAR, [], Step.GRADUATION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    path.adjust("next_career", career="drifter")
    assert path.term["no_graduation"]
    path.close_event()
    assert path.graduate([6, 6]) is False
    assert path.forced_next is not None and path.forced_next["career"] == "drifter"


def test_a_draft_roll_needs_an_event_that_drafts() -> None:
    path = _student()
    path._hold("x", "Nothing about a war.", [], Step.GRADUATION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    with pytest.raises(RuleError):
        path.adjust("table", table="war_draft")


def test_education_entry_dms_follow_the_term_and_soc() -> None:
    path = start()
    path.terms, path.age = 1, 22
    path.chars.full["SOC"] = 9  # type: ignore[union-attr]
    path.enter_education("university", [3, 3])
    roll = next(e for e in path.log if e["what"] == "University entry")
    assert roll["dms"][1:] == [
        {"source": "DM-1 if in Term Two", "value": -1},
        {"source": "DM+1 if SOC 9+", "value": 1},
    ]
    first = start()
    first.enter_education("university", [3, 3])
    roll = next(e for e in first.log if e["what"] == "University entry")
    assert len(roll["dms"]) == 1  # term one, SOC 7: neither
    with pytest.raises(RuleError):
        start().enter_education("university", [3, 3], applies=[0])


def test_the_rank_zero_bonus_comes_with_basic_training() -> None:
    navy = copy.deepcopy(NAVY)
    navy["ranks"]["enlisted"] = _ranks({0: "Gun Combat 1", 1: "Mechanic 1"})
    path = Lifepath("Ash", _rules_with(navy=navy))
    path.roll_characteristics([3, 4, 4, 4, 4, 4, 4, 5, 4, 5, 3, 4])
    path.assign(ORDER)
    path.background(list(lp.BACKGROUND_SKILLS[: path.background_count()]))
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    assert path.pending[0]["source"] == "Spacers rank 0 bonus"
    path.choose(0, "slug")
    assert path.skills.level("gun combat (slug)") == 1 and path.step is Step.SURVIVAL


def test_a_prisoners_parole_threshold_of_zero_is_beaten_by_any_total() -> None:
    path = start()
    path.careers = [lp.CareerRecord("prisoner", "inmate")]
    path.current, path.parole, path.step = 0, 0, Step.ADVANCEMENT
    path.advancement([1, 2])  # 3 + INT +1 = 4 > 0
    assert path.step is Step.MUSTER  # released, not held for another term


def test_an_academy_after_a_career_term_still_opens_its_career() -> None:
    path = start()
    path.careers = [lp.CareerRecord("scout", "courier", terms=1, mustered=True)]
    path.current, path.terms, path.age = 0, 1, 22
    assert path.enter_education("military_academy_navy", [6, 6]) is True  # 12 + 1 - 2
    path.education_event([3, 4])
    path.close_event()
    assert path.graduate([6, 6]) is True and path.education["honours"]
    assert path.qualify("navy", "long_haul") is True  # p15: the first career after it
    path.basic_training(pick=0)
    assert path.step is Step.ACADEMY_SKILLS
    path.academy_skills([(0, "spacecraft"), (1, None), (2, "dexterity")])
    assert path.step is Step.EARLY_COMMISSION
    assert path.early_commission() is True and path.careers[1].officer


def test_education_is_shut_after_a_failed_qualification() -> None:
    path = start()
    assert path.qualify("navy", "dock", [1, 1]) is False
    with pytest.raises(RuleError):
        path.enter_education("university", [6, 6])  # p17: the draft or Drifter


def test_losing_all_benefit_rolls_takes_the_rank_rolls_too() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    path.adjust("benefit_rolls", all=True)
    path.close_event()
    path.skip_commission()
    path.advancement([6, 5])
    path.skill_roll("personal_development", 1)
    path.leave()
    assert path.careers[0].rank == 1 and path.step is Step.TERM  # no rolls at all


def test_a_lasting_survival_dm_is_kept_for_the_career() -> None:
    path = start()
    path.qualify("navy", "long_haul", [4, 4])
    path.basic_training()
    path.survival([4, 4])
    path.event([3, 4])
    path.adjust("dm", which="survival", value=1, lasting=True)
    with pytest.raises(RuleError):
        path.adjust("dm", which="benefit", value=1, lasting=True)
    path.close_event()
    path.skip_commission()
    path.advancement([3, 3])
    path.skill_roll("personal_development", 1)
    path.stay()
    path.continue_career()
    path.skill_roll("personal_development", 1)
    path.survival([2, 3])
    roll = [e for e in path.log if e["what"] == "survival"][-1]
    assert {"source": "for this career, from an event", "value": 1} in roll["dms"]
    assert path.careers[0].survival_dm == 1 and "survival" not in path.dms


def test_prison_parole_rolls_and_typed_threshold_changes() -> None:
    path = start()
    path.careers = [lp.CareerRecord("prisoner", "inmate")]
    path.current, path.parole = 0, 8
    path._hold("lawyer", "On an 8+, reduce your Parole Threshold by 1D.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    assert path.parole_roll([3], "reduce", step=0) == 5
    with pytest.raises(RuleError):
        path.parole_roll([3], "reduce", step=0)
    with pytest.raises(RuleError):
        path.parole_roll([3], "double")
    assert path.parole_roll([6], "reroll") == 10  # 1D+4
    path.pending.clear()
    path._hold("guard", "A guard.", [{"parole_threshold": 3}], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    assert path.parole == PAROLE_TOP
    outside = start()
    outside._hold("x", "Words.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(RuleError):
        outside.parole_roll([3], "reduce")


PAROLE_TOP = lp.PAROLE_MAX


def test_a_benefit_item_rolled_again_gives_its_repeat() -> None:
    path = start()
    path._apply(Item("TAS Membership"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    path._apply(Item("TAS Membership"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    assert path.items == ["TAS Membership"] and path.ship_shares == 2
    path._apply(Item("Ship's Boat"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    path._apply(Item("Ship's Boat"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    assert path.skills.level("pilot (small craft)") == 1
    path._apply(Item("Yacht"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    path._apply(Item("Yacht"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    assert path.items[-1] == "Yacht (a further 25% of the mortgage paid)"
    path._apply(Item("Personal Vehicle"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    path._apply(Item("Personal Vehicle"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    assert path.pending[0]["entry"] == "Drive or Flyer"
    path.pending.clear()
    path.step, path.muster = Step.MUSTER, {"rolls": 1, "dm": 0}
    path._apply(Item("Scout Ship"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    path._apply(Item("Scout Ship"), source="benefit")  # pyright: ignore[reportPrivateUsage]
    assert path.muster["rolls"] == 2  # re-rolled, not kept twice


def test_twice_on_a_table_keeping_the_higher() -> None:
    path = start()
    path._hold("x", "Roll on the Injury Table twice, taking the higher.", [], Step.COMMISSION)  # pyright: ignore[reportPrivateUsage]
    path.pending[:] = path.pending[-1:]
    path.adjust("table", table="injury", highest_of=2)
    assert lp.roll_ways(path.pending[0]["rolls"][0]) == ["highest"]
    assert path.event_roll([2, 5], how="highest") == "Row 5."
