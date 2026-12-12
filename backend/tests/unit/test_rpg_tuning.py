"""Live RPG tuning: what an override may hold, and a stored row that no longer passes reads
as the default rather than failing a game."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.rpg.runner import DEFAULT_PROMPTS
from jbrain.rpg.table import NARRATION_MAX, SPEECH_MAX
from jbrain.rpg.tuning import (
    NONE,
    Tuning,
    TuningError,
    check_cap,
    check_effort,
    check_prompt,
    parse,
)

BODY = "You are the game master. Keep every turn short and concrete."


def test_no_override_is_the_shipped_prompt_and_caps() -> None:
    assert NONE.system("gm", DEFAULT_PROMPTS["gm"]) == DEFAULT_PROMPTS["gm"].render()
    assert NONE.cap("narration_max") == NARRATION_MAX
    assert NONE.cap("speech_max") == SPEECH_MAX


def test_an_override_stands_in_for_its_prompt_only() -> None:
    t = Tuning({"gm": BODY}, {"speech_max": 200})
    assert t.system("gm", DEFAULT_PROMPTS["gm"]) == BODY
    assert t.system("player", DEFAULT_PROMPTS["player"]) == DEFAULT_PROMPTS["player"].render()
    assert t.cap("speech_max") == 200
    assert t.cap("narration_max") == NARRATION_MAX
    assert parse(t.to_dict()) == t


@pytest.mark.parametrize(
    ("name", "text"),
    [("intake", BODY), ("gm", "short"), ("gm", "x" * 20001), ("gm", {"x": "y" * 50})],
)
def test_check_prompt_refuses(name: str, text: str) -> None:
    with pytest.raises(TuningError):
        check_prompt(name, text)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("turn_cap", 300),
        ("narration_max", 119),
        ("narration_max", 4001),
        ("speech_max", True),
        ("speech_max", "300"),
        ("speech_max", 59),
    ],
)
def test_check_cap_refuses(name: str, value: Any) -> None:
    with pytest.raises(TuningError):
        check_cap(name, value)


def test_check_accepts_the_bounds() -> None:
    assert check_cap("narration_max", 120) == 120
    assert check_cap("speech_max", 4000) == 4000
    assert check_prompt("ask", f"  {BODY}\n") == BODY


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "gm",
        [],
        {"prompts": "x"},
        {"caps": [1]},
        {"prompts": {"gm": 3}},
        {"prompts": {"gm": ["y" * 50]}},
    ],
)
def test_a_row_that_does_not_parse_is_no_override(raw: Any) -> None:
    assert parse(raw) == NONE


def test_parse_keeps_the_entries_that_still_pass() -> None:
    raw = {
        "prompts": {"gm": BODY, "intake": BODY, "player": "x"},
        "caps": {"narration_max": 300, "speech_max": 5, "turn_cap": 9},
    }
    assert parse(raw) == Tuning({"gm": BODY}, {"narration_max": 300})


def test_efforts_default_per_call_and_a_bad_stored_one_reads_as_the_default() -> None:
    assert NONE.effort("gm") == "medium" and NONE.effort("seat") == "low"
    t = parse({"efforts": {"gm": "high", "seat": "extreme", "intake": "low"}})
    assert t.efforts == {"gm": "high"} and t.effort("seat") == "low"
    assert parse(t.to_dict()) == t
    assert check_effort("talk", "none") == "none"
    for name, value in (("gm", "max"), ("intake", "low"), ("seat", 2)):
        with pytest.raises(TuningError):
            check_effort(name, value)
