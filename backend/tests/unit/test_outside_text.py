"""Which tool results count as outside text (agent/outside_text.py): every tool but a short,
reviewed clean list, so a new tool marks a chat's shared-pad writes without anyone listing it."""

from __future__ import annotations

from pathlib import Path

from jbrain.agent import outside_text
from jbrain.agent.outside_text import OUTSIDE_TEXT_CLEAN, reads_outside, steps_read_outside

TOOLS = {p.stem for p in (Path(outside_text.__file__).parent / "tools").glob("*.tool")}


def test_every_clean_tool_is_a_real_tool() -> None:
    assert OUTSIDE_TEXT_CLEAN <= TOOLS


def test_the_clean_list_is_exactly_the_reviewed_one() -> None:
    # A tool joins only by a change here, read for what its result can carry.
    assert {
        "current_time",
        "time_left",
        "wait",
        "calculate",
        "prefs_read",
        "ask_owner",
        "pad_read",
        "pad_write",
        "pad_edit",
        "pad_delete",
        "desk_share",
        "desk_handoff",
        "shared_pads",
        "plan",
        "update_task",
        "name_artifact",
        "generation_models",
        "tool_explain",
        "music_status",
        "video_status",
        "stop_music",
        "stop_video",
    } == OUTSIDE_TEXT_CLEAN


def test_tools_that_read_anyone_elses_words_mark() -> None:
    for tool in (
        "web_fetch",
        "web_search",
        "browse",
        "gmail_read",
        "read_artifact",
        "recall",
        "memory_read",
        "search_chats",
        "read_note",
        "spawn_subagent",
        "check_helpers",
        "wait_subagents",
        "camera_look",
        "radio",
        "mc_command",
        "jcontrol",
        "desktop",
        "edit_linked",
        "reminder",
        "a_tool_added_tomorrow",
    ):
        assert reads_outside(tool), tool


def test_a_recorded_turn_marks_by_its_steps() -> None:
    assert not steps_read_outside([])
    assert not steps_read_outside([{"name": "pad_edit"}, {"name": "current_time"}])
    assert steps_read_outside([{"name": "pad_edit"}, {"name": "web_fetch"}])
    assert steps_read_outside([{"args": {}}])
    relay = {"name": "pad_read", "owner_notes": [{"id": "n", "text": "hi", "relay": {"x": 1}}]}
    assert steps_read_outside([relay])
    owner = {"name": "pad_read", "owner_notes": [{"id": "n", "text": "hi"}]}
    assert not steps_read_outside([owner])
