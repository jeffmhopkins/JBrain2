"""The kinds of child jerv starts, a base and its extensions (docs/archive/BUILDER_AGENTS_PLAN.md).

A child's shape had been spread over its persona profile, `tree.py`'s per-child constants and
the crew's never-list. A `CrewRole` holds all of it: the exact tools the role may hold (before
the parent⊆child clamp), its step, time and token caps, and how many may run. The helper is the
base; the builder (B2) and the reviewer are the helper extended.

`NEVER_CREW_TOOLS` is the backstop every role is stripped of after the clamp, whatever its
persona lists or its parent holds. It is listed by name, never a pattern, so a new tool reaches
a child only through a reviewed change to a role's allowlist (pinned by an exact-set test).
That allowlist is the gate for everything else: knowledge-base and firewalled-domain reads and
outward posting tools are absent from every role's list, and only jerv, whose own tools hold
none of them, spawns.
"""

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from jbrain.agent.agents import BUILDER_TOOLS, GMAIL_TOOLS, RESEARCH_TOOLS, REVIEW_TOOLS
from jbrain.agent.crew import JERV_CREW_TOOLS
from jbrain.agent.tree import (
    CHILD_MAX_COST_TOKENS,
    CHILD_MAX_STEPS,
    CHILD_STEPS_BY_EFFORT,
    CHILD_WALL_CLOCK_S,
    MAX_PARALLEL,
    MAX_TOTAL_AGENTS_PER_TREE,
    MIN_VIABLE_CHILD_BUDGET,
)

# Approvals come back through jerv (owner 2026-12-19): a plan or a question card would wait on
# the owner from a session the owner is not looking at, and spawning stays jerv's. A helper
# that needs a decision asks jerv (`ask_jerv`), and only jerv brings one to the owner.
_APPROVALS = frozenset({"plan", "update_task", "ask_owner", "spawn_subagent", *JERV_CREW_TOOLS})
# What the owner sees, or what acts on his devices and accounts.
_REACHES_THE_OWNER = frozenset(
    {
        "cast_to_tv",
        "panel_notify",
        "camera_move",
        "camera_say",
        "reminder",
        "future_task",
        "widget",
        "pronunciation",
        "browse",
        "desktop",
        "jcontrol",
        "jstream",
        "radio",
        "message_chat",
        "ask_back",
        "edit_linked",
        "link_back",
    }
)
# Reads of the owner's data, the box, or media a child has no business opening.
_OWNER_READS = frozenset(
    {
        "current_location",
        "nearby_places",
        "navigate",
        "aprs_recent",
        "weather",
        "query_server_metrics",
        "transcribe",
        "analyze_video",
        # Not `watch_video`: the reviewer's allowlist holds it, and it reaches only a video jerv
        # handed over or the crew made (`videowatchtools`, by `chat_images.crew_reach`).
        "analyze_stream",
        "read_video",
        "grab_frame",
        "camera_look",
        "camera_events",
        "camera_listen",
        "external_video",
        "research_report",
        "news_briefing",
        "search_chats",
        # The shared pads are jerv's alone; a `shared:` name in a pad tool is refused to a
        # helper by the pad code and the database too.
        "shared_pads",
        "compare_images",
        "crop_regions",
        "track_score",
        "track_lyrics",
        "track_levels",
        *GMAIL_TOOLS,
    }
)
# Writes to the owner's libraries, and deletes.
_LIBRARY_WRITES = frozenset(
    {"song_versions", "save_report", "remove_external_video", "remove_research_report"}
)
NEVER_CREW_TOOLS = _APPROVALS | _REACHES_THE_OWNER | _OWNER_READS | _LIBRARY_WRITES


@dataclass(frozen=True)
class CrewRole:
    name: str
    # The agent profile it runs; validated against SUBAGENT_PERSONAS before `agent_for`.
    persona: str
    # The exact allowlist, before the parent⊆child clamp and the never-list.
    tools: frozenset[str]
    steps_by_effort: Mapping[str, int] = field(default_factory=dict)
    # The step cap for an effort the role does not name (or none).
    default_steps: int = CHILD_MAX_STEPS
    wall_clock_s: float = CHILD_WALL_CLOCK_S
    max_cost_tokens: int = CHILD_MAX_COST_TOKENS
    # What the tree's children pool must still hold for one more of this role.
    min_budget: int = MIN_VIABLE_CHILD_BUDGET
    max_running: int = MAX_PARALLEL
    max_per_turn: int = MAX_TOTAL_AGENTS_PER_TREE
    # What it holds of the pad with a crew (only then: a blocking fan's child has no desk).
    desk_tools: frozenset[str] = frozenset()

    def steps_for(self, effort: str | None) -> int:
        return self.steps_by_effort.get(effort or "", self.default_steps)

    def extend(self, **changes: Any) -> "CrewRole":
        return dataclasses.replace(self, **changes)


# What a helper with a crew holds of the pad: it reads the desk and stashes its own few small
# files there (`models/pad.helper_scope`), and never edits or deletes, so nothing it does can
# change jerv's work.
DESK_TOOLS = frozenset({"pad_read", "pad_write"})
# A builder makes its work on the desk: it also edits and deletes its own files there, within
# the desk's budgets rather than a stash's (`models/pad.builder_scope`).
BUILDER_DESK_TOOLS = DESK_TOOLS | {"pad_edit", "pad_delete"}

HELPER = CrewRole(
    name="helper",
    persona="research",
    tools=RESEARCH_TOOLS,
    steps_by_effort=dict(CHILD_STEPS_BY_EFFORT),
    desk_tools=DESK_TOOLS,
)
# The helper extended (§4.1): the making tools, longer loops, and fewer of them. Its output is
# output-heavy (a 20 KB page is ~5k tokens), so at most two of the crew's eight helper streams and
# four a turn, each admitted only while the tree's pool still holds a builder's worth.
BUILDER = HELPER.extend(
    name="builder",
    persona="builder",
    tools=BUILDER_TOOLS,
    steps_by_effort={"medium": 160, "high": 220},
    default_steps=112,
    wall_clock_s=2700.0,
    max_cost_tokens=4_800_000,
    min_budget=400_000,
    max_running=2,
    max_per_turn=4,
    desk_tools=BUILDER_DESK_TOOLS,
)

# The helper extended with eyes: it looks at the pictures and watches the videos jerv hands it
# and reads the desk, and writes nothing there, so a review can never change the work it
# checks. A helper's caps.
REVIEWER = HELPER.extend(
    name="reviewer",
    persona="reviewer",
    tools=REVIEW_TOOLS,
    desk_tools=frozenset({"pad_read"}),
)

ROLES: Mapping[str, CrewRole] = {r.name: r for r in (HELPER, BUILDER, REVIEWER)}
_BY_PERSONA: Mapping[str, CrewRole] = {r.persona: r for r in ROLES.values()}


def role_for(persona: str) -> CrewRole:
    """The role a validated persona runs as."""
    return _BY_PERSONA[persona]
