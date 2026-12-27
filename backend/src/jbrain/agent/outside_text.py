"""Whether a chat has read text from outside it (docs/archive/SHARED_PADS_PLAN.md "Source blocks").

A shared pad marks every line a chat writes once that chat has read outside text, because a
summary in Jerv's own words can still carry a page's planted instruction. The flag is the chat's
(`agent_sessions.outside_text_at`), never a turn's: a page read in one turn is replayed in the
next and folded into a compaction summary, so the flag is set once and never cleared.

Fail closed: every tool's result counts as outside text unless the tool is on OUTSIDE_TEXT_CLEAN,
so a new browser, mail, radio, camera, Minecraft or PC tool marks without anyone remembering to
list it. A tool is clean only when all it returns is the box's own state or text this chat
itself wrote, which is clean for as long as the chat is: the clock, arithmetic, the owner's
confirmed preferences, the chat's own pad and plan, and receipts for what a call just did. A
helper's work arrives through `spawn_subagent` and the crew tools, none of them clean, so a chat
pad file a helper wrote is never read in a chat that is not already marked.

A shared pad read is clean here too, since the pad code knows which lines it showed: reading a
marked span marks the chat there (`SharedPadPass.mark`), so text can't be laundered from one pad,
or one chat, into another unmarked.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

OUTSIDE_TEXT_CLEAN = frozenset(
    {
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
    }
)


def reads_outside(tool: str) -> bool:
    return tool not in OUTSIDE_TEXT_CLEAN


def steps_read_outside(steps: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a recorded turn's tool steps brought outside text into its chat. A step with no
    name is counted too: nothing says what it read. Every turn is recorded through
    `AgentTranscript`, whichever loop ran it, so this is the flag's backstop for loops that
    hold no shared-pad pass (a reminder, a relay, a task run)."""
    for step in steps:
        name = step.get("name") if isinstance(step, Mapping) else None
        if not isinstance(name, str) or reads_outside(name):
            return True
        # Another chat's message, read at this step's result with the owner's own notes.
        notes = step.get("owner_notes") or ()
        if any(isinstance(n, Mapping) and n.get("relay") for n in notes):
            return True
        # Or a file the owner attached to a mid-turn message: its text is outside text too.
        if any(isinstance(n, Mapping) and n.get("files") for n in notes):
            return True
    return False
