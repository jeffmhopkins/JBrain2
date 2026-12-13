"""An event the pack left in words becomes ready actions: each sentence's checks, gains and
changes, so the owner taps instead of typing an effect. Invented event text only."""

from __future__ import annotations

from typing import Any

from jbrain.rpg.traveller.hints import event_hints, picker
from jbrain.rpg.traveller.skills import Skills
from tests.unit.test_traveller_creation import RULES

SKILLS = {
    "gambler": "Gambler",
    "streetwise": "Streetwise",
    "admin": "Admin",
    "pilot": "Pilot",
    "gun combat": "Gun Combat",
    "electronics": "Electronics",
    "jack of all trades": "Jack-of-All-Trades",
}


def _labels(text: str, have: dict[str, int] | None = None) -> list[list[str]]:
    return [
        [a["label"] for a in h["actions"]] for h in event_hints(text, RULES, SKILLS, have or {})
    ]


def test_a_check_names_each_skill_or_characteristic_it_may_use() -> None:
    assert _labels("A dice game turns sour. Roll Gambler 8+ or INT 9+.") == [
        ["Roll Gambler 8+", "Roll INT 9+"]
    ]
    assert _labels("Throw Gambler or Streetwise 7+.") == [["Roll Gambler 7+", "Roll Streetwise 7+"]]
    hint = event_hints("Roll Pilot (spacecraft) 8+.", RULES, SKILLS, {})[0]["actions"][0]
    assert hint["label"] == "Roll Pilot (spacecraft) 8+"
    assert hint["args"] == {"target": 8, "skill": "Pilot (spacecraft)"}


def test_a_list_of_skills_at_a_level_offers_each_and_a_speciality_list_when_open() -> None:
    hints = event_hints("Gain one of Gambler 1, Pilot 1 or a Contact.", RULES, SKILLS, {})
    actions = hints[0]["actions"]
    assert [a["label"] for a in actions] == ["Gain Gambler 1", "Gain Pilot 1", "Add a Contact"]
    assert actions[0]["specialities"] is None
    assert actions[1]["specialities"] == ["capital ships", "small craft", "spacecraft"]
    assert actions[0]["args"] == {"kind": "skill", "args": {"skill": "Gambler", "level": 1}}


def test_a_raise_names_what_the_skill_becomes() -> None:
    assert _labels("Increase Admin or Streetwise by one level.", {"admin": 2}) == [
        ["Raise Admin to 3", "Raise Streetwise to 1"]
    ]
    assert _labels("Gain one of Admin or Gambler.") == [["Raise Admin to 1", "Raise Gambler to 1"]]


def test_a_check_target_is_never_read_as_a_skill_level() -> None:
    assert _labels("Gain an Enemy and roll Gambler 8+.") == [["Roll Gambler 8+", "Add an Enemy"]]


def test_an_associate_counts_only_when_granted() -> None:
    assert _labels("One of your Contacts betrays you. You gain a Rival.") == [["Add a Rival"]]
    assert _labels("You take part in a feud with a rival gang.") == []


def test_dms_benefits_characteristics_and_parole() -> None:
    assert _labels("Gain DM+2 to your next Advancement roll.") == [
        ["DM+2 on your next Advancement roll"]
    ]
    assert _labels("Gain an extra Benefit roll or +1 SOC.") == [["One more Benefit roll", "SOC +1"]]
    assert _labels("Reduce your INT or SOC by 1.") == [["INT -1", "SOC -1"]]
    assert _labels("You gain Streetwise 1.") == [["Gain Streetwise 1"]]
    assert _labels("Raise your Parole Threshold by +2. Reduce Parole Threshold by 1D.") == [
        ["Parole threshold +2"],
        ["Parole threshold -1D"],
    ]


def test_tables_careers_and_promotion() -> None:
    assert _labels("If you fail, roll on the Injury Table.") == [["Roll on the Injury table"]]
    assert _labels("Roll on the Weather Table.") == []
    assert _labels("You must take the Scout career in your next term.") == [["Next term: Scout"]]
    assert _labels("You are ejected from the service.") == [["Leave this career"]]
    # Staying is what happens anyway; offering it would read as a choice.
    assert _labels("You are not ejected from this career.") == []
    assert _labels("You may continue in this career.") == [["Stay in this career"]]
    assert _labels("You are automatically promoted.") == [["Promotion"]]


def test_a_sentence_with_nothing_to_do_offers_nothing() -> None:
    assert event_hints("Something happened, but you do not know what.", RULES, SKILLS, {}) == []


def test_an_open_skill_pick_lists_the_travellers_own_skills_or_every_skill() -> None:
    own = event_hints("Increase any skill you already have by one level.", RULES, SKILLS, {})
    held = Skills(base={"admin": 1, "pilot": 0}, specialities={"pilot": {"spacecraft": 1}})
    picks = picker(own, RULES, SKILLS, held)
    assert [p["label"] for p in picks["own_skills"]] == [
        "Admin 1 → 2",
        "Pilot (Spacecraft) 1 → 2",
        "Pilot: a new specialty at 1",
    ]
    assert picks["own_skills"][2]["specialities"] == ["capital ships", "small craft"]
    assert "any_skills" not in picks

    anyone = event_hints("Gain any one skill of your choice at level 1.", RULES, SKILLS, {})
    assert anyone[0]["actions"] == [
        {"label": "Choose any skill at level 1", "pick": "any_skill", "level": 1}
    ]
    every = picker(anyone, RULES, SKILLS, held)["any_skills"]
    assert {"skill": "Gambler", "specialities": None} in every
    assert {
        "skill": "Pilot",
        "specialities": ["capital ships", "small craft", "spacecraft"],
    } in every


def test_a_pending_event_in_words_carries_its_hints_and_pickers() -> None:
    from types import SimpleNamespace

    from jbrain.rpg.traveller.creation import _pending  # pyright: ignore[reportPrivateUsage]

    text = "Increase any skill you have by one level."
    event = {"kind": "event", "source": "navy event 7", "text": text, "rolls": []}
    path = SimpleNamespace(pending=[event], skills=Skills(base={"admin": 1}))
    (item,) = _pending(path, RULES, SKILLS)  # pyright: ignore[reportArgumentType]
    assert item["hints"][0]["actions"] == [
        {"label": "Raise one of your skills by one level", "pick": "own_skill"}
    ]
    assert item["own_skills"] == [{"label": "Admin 1 → 2", "skill": "Admin", "specialities": None}]
    plain = SimpleNamespace(pending=[{"kind": "text", "text": "x"}], skills=Skills())
    assert "hints" not in _pending(plain, RULES, SKILLS)[0]  # pyright: ignore[reportArgumentType]


def test_an_event_check_carries_this_travellers_chance() -> None:
    from types import SimpleNamespace

    from jbrain.rpg.traveller.creation import _pending  # pyright: ignore[reportPrivateUsage]

    event = {"kind": "event", "source": "e", "text": "Roll Gambler 8+ or Admin 8+.", "rolls": []}
    path = SimpleNamespace(pending=[event], skills=Skills(base={"admin": 2}), chars=None, psi=None)
    (item,) = _pending(path, RULES, SKILLS)  # pyright: ignore[reportArgumentType]
    gambler, admin = item["hints"][0]["actions"]
    assert gambler["chance"] == 8  # unskilled: DM-3, so 11+ on 2D
    assert admin["chance"] == 72  # Admin 2: 6+
    psi = {**event, "text": "Roll PSI 8+."}
    (item,) = _pending(SimpleNamespace(**{**vars(path), "pending": [psi]}), RULES, SKILLS)  # pyright: ignore[reportArgumentType]
    assert item["hints"][0]["actions"][0]["chance"] is None


def test_an_injury_row_offers_its_losses_as_injuries() -> None:
    hints = event_hints(
        "Nearly hurt - reduce one physical characteristic by 1D, reduce two other physical "
        "characteristics by 2",
        RULES,
        SKILLS,
        {},
        injury=True,
    )
    actions = hints[0]["actions"]
    assert actions[0] == {"label": "Lose 1D from STR, DEX or END", "pick": "injury_dice"}
    assert [a["label"] for a in actions[1:]] == ["STR -2", "DEX -2", "END -2"]
    assert actions[1]["args"]["args"] == {"characteristic": "STR", "change": -2, "injury": True}
    assert actions[1]["count"] == 2
    lost = event_hints("Reduce STR or DEX by 2.", RULES, SKILLS, {}, injury=True)
    assert lost[0]["actions"][0]["args"]["args"]["injury"] is True


def test_a_mishap_rolled_from_an_event_does_not_offer_leaving() -> None:
    text = "You are ejected from the service. Gain an Enemy."
    assert [h["actions"][0]["label"] for h in event_hints(text, RULES, SKILLS, {})] == [
        "Leave this career",
        "Add an Enemy",
    ]
    kept = event_hints(text, RULES, SKILLS, {}, career_moves=False)
    assert [[a["label"] for a in h["actions"]] for h in kept] == [["Add an Enemy"]]


def test_typed_words_get_no_hints_and_say_what_was_done() -> None:
    from types import SimpleNamespace

    from jbrain.rpg.traveller.creation import _pending  # pyright: ignore[reportPrivateUsage]

    typed = {
        "kind": "event",
        "source": "navy event 5",
        "text": "Gain an Ally. Roll on the Injury Table.",
        "applied": [{"ally": 1}, {"dm_next": "advancement", "value": 2}, {"roll": "injury"}],
        "untyped": [{"text": "injury: Hurt - reduce STR or DEX by 2", "table": "injury"}],
        "rolls": [],
    }
    path = SimpleNamespace(pending=[typed], skills=Skills(), chars=None, psi=None)
    (item,) = _pending(path, RULES, SKILLS)  # pyright: ignore[reportArgumentType]
    assert item["done"] == ["Gained an Ally", "DM+2 on your next advancement roll"]
    assert [[a["label"] for a in h["actions"]] for h in item["hints"]] == [["STR -2", "DEX -2"]]
    assert item["hints"][0]["actions"][0]["args"]["args"]["injury"] is True


def test_a_step_after_a_check_says_which_result_it_follows() -> None:
    hints = event_hints(
        "Roll Gambler 8+. If you succeed, gain an Ally. If you fail, roll on the Mishap Table. "
        "Gain an Enemy.",
        RULES,
        SKILLS,
        {},
    )
    assert [h["when"] for h in hints] == [None, "success", "failure", None]
    assert hints[2]["actions"][0]["args"] == {"kind": "table", "args": {"table": "mishap"}}


def test_a_change_by_1d_is_not_read_as_by_1() -> None:
    assert "SOC -1" not in str(_labels("Reduce your SOC by 1D."))


def test_a_reward_after_a_lone_condition_follows_that_result() -> None:
    hints = event_hints(
        "A friend asks a favor. Roll INT 8+. If successful, they owe you. Gain an Ally and an "
        "Enemy. If you fail, they shrug. Gain a Contact.",
        RULES,
        SKILLS,
        {},
    )
    assert [(h["when"], len(h["actions"])) for h in hints] == [
        (None, 1),
        ("success", 2),
        ("failure", 1),
    ]


def test_an_associate_that_turns_is_picked_from_those_the_traveller_has() -> None:
    (hint,) = event_hints("Your old Contact or Ally becomes an Enemy.", RULES, SKILLS, {})
    assert hint["actions"] == [
        {
            "label": "Turn your Contact or Ally into an Enemy",
            "pick": "convert",
            "from": ["contact", "ally"],
            "to": ["enemy"],
        }
    ]
    assert _labels("You gain an Enemy.") == [["Add an Enemy"]]


def test_a_bare_2d_roll_is_read_by_the_sentence_after_it() -> None:
    hints = event_hints(
        "A deal goes bad. Roll 2D. If you roll 2, gain an Enemy.", RULES, SKILLS, {}
    )
    assert hints[0]["actions"][0]["args"] == {"target": 3}
    assert hints[0]["actions"][0]["label"] == "Roll 2D: 2 or less counts"
    assert hints[1]["when"] == "failure"
    (roll, after) = event_hints("Roll two dice. If you roll 9+, gain a Contact.", RULES, SKILLS, {})
    assert roll["actions"][0]["args"] == {"target": 9}
    assert after["when"] == "success"
    assert _labels("Roll 2D and pray.") == []


def test_a_turning_event_lists_the_travellers_associates() -> None:
    from types import SimpleNamespace

    from jbrain.rpg.traveller.creation import _pending  # pyright: ignore[reportPrivateUsage]

    event = {"kind": "event", "source": "x", "text": "That Ally becomes a Rival.", "rolls": []}
    path = SimpleNamespace(
        pending=[event], skills=Skills(), associates=[{"kind": "ally", "note": "school"}]
    )
    (item,) = _pending(path, RULES, SKILLS)  # pyright: ignore[reportArgumentType]
    assert item["associates"] == [{"index": 0, "kind": "ally", "note": "school", "about": ""}]


def test_a_bare_roll_is_read_only_from_a_bound_it_can_mean() -> None:
    def first(text: str) -> Any:
        return event_hints(text, RULES, SKILLS, {})[0]["actions"][0]

    assert first("Roll 2D. If you roll 12, gain an Ally.")["args"] == {"target": 12}
    assert first("Roll 2D. On a 2-6, gain an Enemy.")["args"] == {"target": 7}
    assert first("Roll 2D. On a 10-12, gain an Ally.")["args"] == {"target": 10}
    assert _labels("Roll 2D. If you roll 7, gain an Ally.") == [["Add an Ally"]]
    assert first("Roll 2D. If you roll 2 or 3, gain an Enemy.")["args"] == {"target": 4}
    assert first("Roll 2D. If you roll 11 or 12, gain an Ally.")["args"] == {"target": 11}


def test_either_way_takes_no_condition_and_a_grant_before_becomes_is_a_grant() -> None:
    hints = event_hints(
        "Roll Gambler 8+. If you fail, you are caught. Either way, gain an Enemy.",
        RULES,
        SKILLS,
        {},
    )
    assert hints[1]["when"] is None
    assert _labels("Gain a Contact, who becomes an Ally later.") == [["Add a Contact"]]


def test_a_result_after_a_semicolon_is_its_own_step_and_avoiding_injury_hurts_on_a_fail() -> None:
    hints = event_hints(
        "A riot breaks out. Roll END 8+ to avoid injury; if you succeed, gain Gun Combat 1.",
        RULES,
        SKILLS,
        {},
    )
    assert [(h["sentence"], h["when"]) for h in hints] == [
        ("Roll END 8+ to avoid injury", None),
        ("If you fail, you are injured: roll on the Injury table.", "failure"),
        ("If you succeed, gain Gun Combat 1.", "success"),
    ]
    assert hints[1]["actions"][0]["args"] == {"kind": "table", "args": {"table": "injury"}}
    lose = event_hints("Roll Gambler 8+; if you fail, gain Admin 1.", RULES, SKILLS, {})
    assert [h["when"] for h in lose] == [None, "failure"]


def test_an_injury_the_words_already_spell_out_is_not_added_twice() -> None:
    table = event_hints(
        "Roll END 8+ to avoid injury. If you fail, roll on the Injury table.", RULES, SKILLS, {}
    )
    assert [h["when"] for h in table] == [None, "failure"]
    gains = event_hints(
        "Roll END 8+ to avoid injury. If you fail, gain Admin 1.", RULES, SKILLS, {}
    )
    assert [h["when"] for h in gains] == [None, "failure", "failure"]
    assert gains[1]["actions"][0]["args"]["args"] == {"table": "injury"}
    assert gains[2]["sentence"] == "If you fail, gain Admin 1."
    hurt = event_hints(
        "Roll END 8+ to avoid injury. If you fail, you are injured and lose 1 STR.",
        RULES,
        SKILLS,
        {},
    )
    assert len(hurt) == 2


def test_a_result_clause_without_a_check_stays_with_its_sentence() -> None:
    hints = event_hints("Gain Admin 1; if you succeed, gain Gambler 1.", RULES, SKILLS, {})
    assert len(hints) == 1 and hints[0]["when"] is None


def test_the_war_event_rolls_the_escape_first_then_flee_or_the_draft() -> None:
    from tests.unit.test_traveller_lifepath import WAR

    hints = event_hints(WAR, RULES, SKILLS, {})
    assert [[a["label"] for a in h["actions"]] for h in hints] == [
        ["Roll SOC 9+"],
        ["Flee: Drifter next term", "Be drafted: roll 1D"],
    ]
    assert [h["when"] for h in hints] == [None, "failure"]
    assert hints[1]["actions"][1]["args"] == {"kind": "table", "args": {"table": "war_draft"}}


def test_losing_all_benefits_a_lasting_dm_and_a_higher_roll() -> None:
    assert _labels("You lose all Benefit rolls from this career.") == [
        ["Lose every Benefit roll from this career"]
    ]
    assert _labels("You lose all Benefits from this career.") == [
        ["Lose every Benefit roll from this career"]
    ]
    assert _labels("You lose one Benefit roll.") == [["One Benefit roll fewer"]]
    hint = event_hints("You gain DM+1 to all Survival rolls in this career.", RULES, SKILLS, {})
    assert hint[0]["actions"][0]["args"] == {
        "kind": "dm",
        "args": {"which": "survival", "value": 1, "lasting": True},
    }
    assert _labels("Roll on the Injury Table twice, taking the higher result.") == [
        ["Roll twice on the Injury table, keep the higher"]
    ]
    assert _labels("You are moved. Re-roll your Parole Threshold.") == [
        ["Re-roll the parole threshold (1D+4)"]
    ]


def test_a_level_in_a_skill_a_second_verb_and_a_listed_characteristic() -> None:
    assert _labels("Either gain a level in Streetwise or DM+4 to your next Advancement roll.") == [
        ["Raise Streetwise to 1", "DM+4 on your next Advancement roll"]
    ]
    assert _labels("Either run and roll Pilot 8+, or stay and roll Gambler 10+.") == [
        ["Roll Pilot 8+", "Roll Gambler 10+"]
    ]
    assert _labels("Reduce STR, DEX or END by 1.") == [["STR -1", "DEX -1", "END -1"]]
