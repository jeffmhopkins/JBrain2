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
        {"tools_off": "web"},
    ],
)
def test_junk_reads_as_off_never_as_allowed(raw: object) -> None:
    assert parse(raw).cast_tvs == ()


def test_parse_drops_repeats_unknown_groups_and_overlong_ids() -> None:
    allow = parse(
        {"cast_tvs": ["kitchen", "kitchen", "x" * 65, "den"], "tools_off": ["web", "nope", "web"]}
    )
    assert allow.cast_tvs == ("kitchen", "den")
    assert allow.tools_off == ("web",)


def test_round_trips_through_json() -> None:
    allow = TaskAllowances(cast_tvs=("kitchen",), tools_off=("radio",))
    assert parse(allow.to_json()) == allow


@pytest.mark.parametrize(
    "raw",
    [
        {"cast_everywhere": True},
        {"cast_tvs": "kitchen"},
        {"cast_tvs": [""]},
        {"cast_tvs": [f"tv{i}" for i in range(33)]},
        {"jcontrol_text": True},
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


# The tools a run is offered whatever its switches say. Every other jerv tool must sit in a
# group, so a new tool that reads the outside world can't arrive switched on for a task whose
# owner turned the web off. Adding a tool here is a review decision, not a default.
ALWAYS_OFFERED = frozenset(
    {
        "analyze_image",
        "analyze_video",
        "ask_owner",
        "calculate",
        "canvas",
        "compare_images",
        "crop_regions",
        "current_location",
        "current_time",
        "find_artifacts",
        "name_artifact",
        "ocr",
        "pad_delete",
        "pad_edit",
        "pad_read",
        "pad_write",
        "plan",
        "pronunciation",
        "query_server_metrics",
        "read_artifact",
        "remove_external_video",
        "remove_research_report",
        # Its sandbox has no network.
        "run_python",
        "save_report",
        "transcribe",
        "update_task",
        "view_images",
        "wait",
        "watch_video",
        "write_document",
        "jstream",
    }
)


def test_every_jerv_tool_is_in_a_group_or_reviewed_as_always_offered() -> None:
    grouped = frozenset().union(*TOOL_GROUPS.values())
    assert JERV_TOOLS - grouped == ALWAYS_OFFERED
