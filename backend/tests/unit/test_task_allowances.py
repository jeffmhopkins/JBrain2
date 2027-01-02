"""A task's allowances document (tasks/allowances.py): junk reads as nothing allowed, a
client's document is refused rather than trimmed, and a switched-off group hides its tools."""

import importlib.util
from pathlib import Path

import pytest

from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.chat_search_asks import TASK_WINDOW
from jbrain.agent.health_pass import FOOD_LOG_TOOL, HEALTH_TOOLS
from jbrain.agent.location_pass import LOCATION_TOOLS
from jbrain.tasks.allowances import (
    HEALTH_GROUP,
    LOCATION_GROUP,
    OPT_IN_GROUPS,
    TOOL_GROUPS,
    WINDOW_S,
    TaskAllowances,
    parse,
    validate,
)

# The rest of health: the food log has its own switch, on by default.
NOT_FOOD = HEALTH_TOOLS - {FOOD_LOG_TOOL}


def test_the_empty_document_allows_nothing_and_hides_only_the_pad_tool() -> None:
    allow = parse({})
    assert allow == TaskAllowances()
    assert allow.hidden_tools() == frozenset({"shared_pads"}) | NOT_FOOD | LOCATION_TOOLS


def test_location_history_is_off_for_a_task_until_the_owner_switches_it_on() -> None:
    assert parse({"tools_on": ["health"]}).hidden_tools() >= LOCATION_TOOLS
    on = validate({"tools_on": ["location"]})
    assert on.tools_on == (LOCATION_GROUP,)
    assert not on.hidden_tools() & LOCATION_TOOLS
    # Switching location on opens nothing else that is opt-in.
    assert on.hidden_tools() >= NOT_FOOD


def test_health_statistics_are_off_for_a_task_until_its_group_is_switched_on() -> None:
    # The owner, 2026-12-27: health statistics off by default, per chat and per task.
    tracker = {"read_food_log", "read_weight", "read_sleep", "read_heart_rate"}
    assert OPT_IN_GROUPS == {HEALTH_GROUP: HEALTH_TOOLS, LOCATION_GROUP: LOCATION_TOOLS}
    assert tracker == HEALTH_TOOLS
    assert TaskAllowances().hidden_tools() >= NOT_FOOD
    on = validate({"tools_on": ["health"]})
    assert on.tools_on == ("health",) and not tracker & on.hidden_tools()
    assert parse(on.to_json()) == on


def test_the_food_log_is_on_for_a_task_until_switched_off_and_health_covers_it() -> None:
    # The owner, 2026-12-27: a Food log toggle under health, health on allows all food, and
    # "default to on all the time", a task saved before it existed included.
    assert parse({}).food_log and FOOD_LOG_TOOL not in parse({}).hidden_tools()
    off = validate({"food_log": False})
    assert FOOD_LOG_TOOL in off.hidden_tools() and not off.reads_food()
    assert parse(off.to_json()) == off
    both = validate({"food_log": False, "tools_on": ["health"]})
    assert both.reads_food() and FOOD_LOG_TOOL not in both.hidden_tools()
    # Junk reads off, never as allowed.
    assert not parse({"food_log": "yes"}).food_log
    with pytest.raises(ValueError, match="food_log"):
        validate({"food_log": "yes"})


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "cast everything",
        {"cast_tvs": "living"},
        {"cast_tvs": [1, None, ""]},
        {"tools_off": "web"},
        {"search_chats": "true"},
        {"search_chats": 1},
    ],
)
def test_junk_reads_as_off_never_as_allowed(raw: object) -> None:
    allow = parse(raw)
    assert allow.cast_tvs == () and allow.search_chats is False


def test_parse_drops_repeats_unknown_groups_and_overlong_ids() -> None:
    allow = parse(
        {"cast_tvs": ["kitchen", "kitchen", "x" * 65, "den"], "tools_off": ["web", "nope", "web"]}
    )
    assert allow.cast_tvs == ("kitchen", "den")
    assert allow.tools_off == ("web",)


def test_round_trips_through_json() -> None:
    allow = TaskAllowances(cast_tvs=("kitchen",), search_chats=True, tools_off=("radio",))
    assert parse(allow.to_json()) == allow


@pytest.mark.parametrize(
    "raw",
    [
        {"cast_everywhere": True},
        {"cast_tvs": "kitchen"},
        {"cast_tvs": [""]},
        {"cast_tvs": [f"tv{i}" for i in range(33)]},
        {"jcontrol_text": True},
        {"search_chats": "yes"},
        {"tools_off": ["web", "everything"]},
        {"tools_on": ["web"]},
        {"tools_on": "health"},
    ],
)
def test_validate_refuses_what_parse_would_drop(raw: dict) -> None:
    with pytest.raises(ValueError):
        validate(raw)


def test_a_switched_off_group_hides_exactly_its_tools() -> None:
    hidden = TaskAllowances(tools_off=("cast", "pc"), tools_on=("health",)).hidden_tools()
    assert hidden == TOOL_GROUPS["cast"] | TOOL_GROUPS["pc"] | {"shared_pads"} | LOCATION_TOOLS
    assert "cast_to_tv" in hidden and "web_search" not in hidden


def test_every_grouped_tool_is_one_jerv_holds() -> None:
    # A misspelled name here would leave the real tool offered while the switch says it's off.
    for group, tools in (TOOL_GROUPS | OPT_IN_GROUPS).items():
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
        # Reads one tool's full text; a task keeps it so its briefed list can still be read.
        "tool_explain",
        "compare_images",
        "crop_regions",
        "current_location",
        "current_time",
        "find_artifacts",
        "name_artifact",
        "ocr",
        # A PDF the task run was given, read by page like ocr reads it.
        "read_pdf",
        "pad_delete",
        "pad_edit",
        "pad_read",
        "pad_write",
        # Refused in a task run until S4 gives one a pass (docs/archive/SHARED_PADS_PLAN.md).
        "shared_pads",
        "plan",
        "pronunciation",
        "query_server_metrics",
        "read_artifact",
        # A run can propose a meal into Needs review but never log one: approval takes the
        # owner's own message, which a task run has none of (FOOD_TRACKER_PLAN F6).
        "log_food",
        # Public reference data on the box (F8a).
        "lookup_food",
        # The owner's card stacks on the box: a scan needs a file attached in a chat.
        "card_values",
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
        "make_pdf",
        "jstream",
    }
)


def test_every_jerv_tool_is_in_a_group_or_reviewed_as_always_offered() -> None:
    grouped = frozenset().union(*TOOL_GROUPS.values(), *OPT_IN_GROUPS.values())
    assert JERV_TOOLS - grouped == ALWAYS_OFFERED


def test_the_databases_window_is_the_runners() -> None:
    # The sessions policy (migration 0351) ends a task's past-chat grant on its own clock.
    path = Path(__file__).parents[2] / "migrations" / "versions" / "0351_task_chat_search.py"
    spec = importlib.util.spec_from_file_location("m0351", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.TASK_WINDOW == TASK_WINDOW == f"{WINDOW_S // 60} minutes"


_PAD = "6f1c2d3e-0000-4000-8000-000000000001"


def test_shared_pads_round_trip_and_unused_pads_hide_the_pad_tool() -> None:
    allow = TaskAllowances(shared_pads=((_PAD, "read"),), task_pad=True)
    assert parse(allow.to_json()) == allow
    assert allow.uses_pads() and "shared_pads" not in allow.hidden_tools()
    assert "shared_pads" in TaskAllowances().hidden_tools()
    assert parse({"task_pad": True}).uses_pads()


@pytest.mark.parametrize(
    "raw",
    [
        {"task_pad": "true"},
        {"shared_pads": [_PAD]},
        {"shared_pads": {"not-a-uuid": "read"}},
        {"shared_pads": {_PAD: "owner"}},
    ],
)
def test_validate_refuses_bad_pad_choices(raw: dict) -> None:
    with pytest.raises(ValueError):
        validate(raw)
    assert parse(raw).shared_pads == () and parse(raw).task_pad is False


def test_validate_refuses_more_than_twelve_pads() -> None:
    pads = {f"6f1c2d3e-0000-4000-8000-{i:012d}": "read" for i in range(13)}
    with pytest.raises(ValueError):
        validate({"shared_pads": pads})
