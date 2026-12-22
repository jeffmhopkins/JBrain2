"""A task's allowances document (tasks/allowances.py): junk reads as nothing allowed, a
client's document is refused rather than trimmed, and a switched-off group hides its tools."""

import pytest

from jbrain.agent.agents import JERV_TOOLS
from jbrain.tasks.allowances import TOOL_GROUPS, TaskAllowances, parse, validate


def test_the_empty_document_allows_nothing_and_hides_nothing() -> None:
    allow = parse({})
    assert allow == TaskAllowances()
    assert allow.hidden_tools() == frozenset()


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "cast everything",
        {"cast_tvs": "living"},
        {"cast_tvs": [1, None, ""]},
        {"jcontrol_text": "yes"},
        {"jcontrol_text": 1},
        {"tools_off": "web"},
    ],
)
def test_junk_reads_as_off_never_as_allowed(raw: object) -> None:
    allow = parse(raw)
    assert allow.cast_tvs == () and allow.jcontrol_text is False


def test_parse_drops_repeats_unknown_groups_and_overlong_ids() -> None:
    allow = parse(
        {"cast_tvs": ["kitchen", "kitchen", "x" * 65, "den"], "tools_off": ["web", "nope", "web"]}
    )
    assert allow.cast_tvs == ("kitchen", "den")
    assert allow.tools_off == ("web",)


def test_round_trips_through_json() -> None:
    allow = TaskAllowances(cast_tvs=("kitchen",), jcontrol_text=True, tools_off=("radio",))
    assert parse(allow.to_json()) == allow


@pytest.mark.parametrize(
    "raw",
    [
        {"cast_everywhere": True},
        {"cast_tvs": "kitchen"},
        {"cast_tvs": [""]},
        {"cast_tvs": [f"tv{i}" for i in range(33)]},
        {"jcontrol_text": "true"},
        {"tools_off": ["web", "everything"]},
    ],
)
def test_validate_refuses_what_parse_would_drop(raw: dict) -> None:
    with pytest.raises(ValueError):
        validate(raw)


def test_a_switched_off_group_hides_exactly_its_tools() -> None:
    hidden = TaskAllowances(tools_off=("cast", "pc")).hidden_tools()
    assert hidden == TOOL_GROUPS["cast"] | TOOL_GROUPS["pc"]
    assert "cast_to_tv" in hidden and "web_search" not in hidden


def test_every_grouped_tool_is_one_jerv_holds() -> None:
    # A misspelt name here would leave the real tool offered while the switch says it's off.
    for group, tools in TOOL_GROUPS.items():
        assert tools <= JERV_TOOLS, (group, tools - JERV_TOOLS)
