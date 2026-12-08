"""The creation rules a roster character is held to, whether Jerv proposed it or the owner typed
it, and what an edit to a saved one may change."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.engine import RuleError
from jbrain.rpg.intake import build_of, check_build, clean_story, edit_character
from jbrain.rpg.setting import load_settings

REACH = load_settings()["kestrel_reach"]


def build(**over: Any) -> dict[str, Any]:
    return {
        "name": "Rook Vance",
        "playbook": "pilot",
        "actions": {"fly": 2, "scan": 2, "sneak": 2, "charm": 1},
        "ability": "steady hands",
        "drive": "Pay off the Magpie",
        "flaw": "Can't leave a wreck alone",
        **over,
    }


def test_a_good_build_becomes_a_starting_sheet_and_story() -> None:
    sheet, story = check_build(REACH, build(look="  grease to the elbows  ", stray="x"))
    # Names are matched case-blind and stored as the setting spells them.
    assert sheet["playbook"] == "Pilot" and sheet["abilities"] == ["Steady hands"]
    assert sheet["setting"] == "kestrel_reach" and sheet["stress"] == 0
    assert sum(sheet["actions"].values()) == 7 and sheet["actions"]["hack"] == 0
    assert story == {
        "drive": "Pay off the Magpie",
        "flaw": "Can't leave a wreck alone",
        "look": "grease to the elbows",
    }
    assert build_of(sheet)["ability"] == "Steady hands"


@pytest.mark.parametrize(
    ("over", "says"),
    [
        ({"playbook": "Wizard"}, "not a playbook"),
        ({"ability": "Fireball"}, "not a special ability"),
        ({"ability": "Silver tongue"}, "not a special ability"),  # the Face's, not the Pilot's
        ({"actions": {"fly": 3, "scan": 2, "sneak": 2}}, "0 to 2"),
        ({"actions": {"fly": 2, "scan": 2}}, "7 action dots"),
        ({"actions": {"fly": 2, "levitate": 5}}, "no action"),
        ({"actions": "lots"}, "action dots"),
        ({"name": "   "}, "needs a name"),
        ({"name": "x" * 81}, "80 characters"),
        ({"drive": 7}, "must be text"),
        ({"history": "y" * 1501}, "1500 characters"),
    ],
)
def test_a_broken_build_is_refused_with_what_to_fix(over: dict[str, Any], says: str) -> None:
    with pytest.raises(RuleError, match=says):
        check_build(REACH, build(**over))


def test_a_story_must_be_named_fields() -> None:
    with pytest.raises(RuleError, match="named fields"):
        clean_story(["a drive"])
    assert clean_story(None) == {}


def test_a_fresh_character_can_be_rebuilt_and_its_story_edited() -> None:
    sheet, story = check_build(REACH, build())
    new_sheet, new_story = edit_character(
        REACH,
        sheet,
        story,
        build={"playbook": "Face", "ability": "Old friends"},
        new_story={"flaw": "", "voice": "Dry, quick"},
    )
    assert new_sheet["playbook"] == "Face" and new_sheet["abilities"] == ["Old friends"]
    assert new_sheet["actions"] == sheet["actions"]
    assert new_story == {"drive": "Pay off the Magpie", "voice": "Dry, quick"}
    renamed, _ = edit_character(REACH, sheet, story, build={"name": " Rook "}, new_story=None)
    assert renamed["name"] == "Rook" and renamed["actions"] == sheet["actions"]


def test_a_character_grown_in_play_keeps_its_build_but_not_its_name() -> None:
    sheet, story = check_build(REACH, build())
    grown = {**sheet, "actions": {**sheet["actions"], "fly": 3}, "stress": 4}
    with pytest.raises(RuleError, match="grown in play"):
        edit_character(REACH, grown, story, build={"actions": sheet["actions"]}, new_story=None)
    two = {**sheet, "abilities": ["Steady hands", "Slipstream"]}
    with pytest.raises(RuleError, match="grown in play"):
        edit_character(REACH, two, story, build={"ability": "Slipstream"}, new_story=None)
    renamed, _ = edit_character(REACH, grown, story, build={"name": "Ace"}, new_story=None)
    # The engine's numbers are never the owner's to type.
    assert renamed["name"] == "Ace" and renamed["stress"] == 4 and renamed["actions"]["fly"] == 3


def test_only_the_build_keys_are_editable() -> None:
    sheet, story = check_build(REACH, build())
    with pytest.raises(RuleError, match="Only the name"):
        edit_character(REACH, sheet, story, build={"stress": 0}, new_story=None)
