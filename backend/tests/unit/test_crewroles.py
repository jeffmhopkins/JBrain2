"""The kinds of child jerv starts (docs/archive/BUILDER_AGENTS_PLAN.md §4.1): one base role, its
caps, the exact tools it holds under jerv, and the never-list every role is stripped of."""

from jbrain.agent.agents import AGENTS, JERV_TOOLS, SUBAGENT_PERSONAS
from jbrain.agent.crew import HELPER_TOOLS
from jbrain.agent.crewroles import (
    BUILDER,
    BUILDER_DESK_TOOLS,
    DESK_TOOLS,
    HELPER,
    NEVER_CREW_TOOLS,
    REVIEWER,
    ROLES,
    role_for,
)
from jbrain.agent.readtools import TOOLS_DIR
from jbrain.agent.spawn import effective_child_tools
from jbrain.agent.toolregistry import ON_REQUEST
from jbrain.agent.tree import (
    CHILD_MAX_COST_TOKENS,
    CHILD_WALL_CLOCK_S,
    MAX_PARALLEL,
    MAX_TOTAL_AGENTS_PER_TREE,
    MIN_VIABLE_CHILD_BUDGET,
    child_steps_for,
)


def test_the_helper_keeps_every_cap_it_had() -> None:
    for effort in (None, "", "low", "medium", "high", "unknown"):
        assert HELPER.steps_for(effort) == child_steps_for(effort)
    assert HELPER.wall_clock_s == CHILD_WALL_CLOCK_S
    assert HELPER.max_cost_tokens == CHILD_MAX_COST_TOKENS
    assert HELPER.min_budget == MIN_VIABLE_CHILD_BUDGET
    assert HELPER.max_running == MAX_PARALLEL
    assert HELPER.max_per_turn == MAX_TOTAL_AGENTS_PER_TREE


def test_each_role_runs_a_spawnable_persona_with_that_personas_tools() -> None:
    assert {r.persona for r in ROLES.values()} == SUBAGENT_PERSONAS
    for role in ROLES.values():
        assert role_for(role.persona) is role
        assert role.tools == AGENTS[role.persona].tools


def test_a_helper_under_jerv_holds_exactly_these_tools() -> None:
    """Pinned, so a tool added to jerv or to the research persona reaches a helper only by a
    reviewed change to this set."""
    held = effective_child_tools(HELPER.tools, JERV_TOOLS) - NEVER_CREW_TOOLS
    assert held == {
        "web_search",
        "web_fetch",
        "news",
        "science_search",
        "image_search",
        "portal_search",
        "calculate",
        "run_python",
        "current_time",
    }
    assert not (held | HELPER_TOOLS) & NEVER_CREW_TOOLS


def test_a_builder_under_jerv_holds_the_helpers_tools_and_the_making_ones() -> None:
    held = effective_child_tools(BUILDER.tools, JERV_TOOLS) - NEVER_CREW_TOOLS
    helper = effective_child_tools(HELPER.tools, JERV_TOOLS) - NEVER_CREW_TOOLS
    assert held - helper == {
        "canvas",
        "write_document",
        "make_pdf",
        "save_file",
        "fetch_image",
        "view_images",
        "analyze_image",
        "find_artifacts",
        "name_artifact",
        "generate_image",
        "edit_image",
        "generate_music",
        "edit_music",
        "make_loop",
        "video_assets",
        "check_video",
        "make_video",
        "video_status",
        "stop_video",
        "music_status",
        "stop_music",
        "wait",
    }
    assert helper <= held


def test_a_reviewer_is_a_helper_that_looks_and_only_reads_the_desk() -> None:
    """The reviewer (owner 2026-12-23) holds a helper's tools plus the two picture reads and
    `watch_video` (owner 2026-12-29), a helper's caps, and of the desk only `pad_read`: a check
    can never change the work."""
    held = effective_child_tools(REVIEWER.tools, JERV_TOOLS) - NEVER_CREW_TOOLS
    helper = effective_child_tools(HELPER.tools, JERV_TOOLS) - NEVER_CREW_TOOLS
    assert held - helper == {"view_images", "analyze_image", "watch_video"}
    assert REVIEWER.desk_tools == {"pad_read"}
    for effort in (None, "low", "medium", "high"):
        assert REVIEWER.steps_for(effort) == HELPER.steps_for(effort)
    assert REVIEWER.max_cost_tokens == HELPER.max_cost_tokens
    assert REVIEWER.min_budget == HELPER.min_budget
    assert role_for("reviewer") is REVIEWER


def test_only_a_reviewer_watches_a_video() -> None:
    """`watch_video` left the never-list for the reviewer alone: a helper or builder reaching it
    would be a reviewed change to its own allowlist, not a side effect of this one."""
    for role in (HELPER, BUILDER):
        assert "watch_video" not in effective_child_tools(role.tools, JERV_TOOLS)
    assert "watch_video" in effective_child_tools(REVIEWER.tools, JERV_TOOLS)
    assert {"analyze_video", "read_video", "grab_frame", "camera_look"} <= NEVER_CREW_TOOLS


def test_a_builder_has_more_room_but_fewer_run() -> None:
    for effort in ("low", "medium", "high"):
        assert BUILDER.steps_for(effort) > HELPER.steps_for(effort)
    assert BUILDER.wall_clock_s > HELPER.wall_clock_s
    assert BUILDER.max_cost_tokens > HELPER.max_cost_tokens
    assert BUILDER.min_budget > HELPER.min_budget
    assert BUILDER.max_running < HELPER.max_running
    assert BUILDER.max_per_turn < HELPER.max_per_turn
    # Only a builder edits and deletes on the desk, and only its own files (pad.builder_scope).
    assert HELPER.desk_tools == DESK_TOOLS
    assert BUILDER.desk_tools == BUILDER_DESK_TOOLS == DESK_TOOLS | {"pad_edit", "pad_delete"}


def test_the_never_list_names_real_tools_and_no_role_lists_one() -> None:
    tools = {p.stem for p in TOOLS_DIR.glob("*.tool")}
    assert tools | {"spawn_subagent"} >= NEVER_CREW_TOOLS
    for role in ROLES.values():
        assert not role.tools & NEVER_CREW_TOOLS
        assert not role.tools & ON_REQUEST


def test_the_never_list_keeps_approvals_and_the_owners_devices_with_jerv() -> None:
    assert {"plan", "update_task", "ask_owner", "spawn_subagent", "wait_subagents"} <= (
        NEVER_CREW_TOOLS
    )
    assert {"cast_to_tv", "panel_notify", "reminder", "current_location", "desktop"} <= (
        NEVER_CREW_TOOLS
    )


def test_an_extended_role_changes_only_what_it_names() -> None:
    wider = HELPER.extend(name="wider", default_steps=99)
    assert wider.default_steps == 99 and wider.steps_for("high") == HELPER.steps_for("high")
    assert wider.tools == HELPER.tools and HELPER.default_steps != 99
