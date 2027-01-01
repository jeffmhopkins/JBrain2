"""What a task's runs may do without a card, and which of jerv's tool groups they get
(owner, 2026-12-22: "a task should have extended settings … anything that we would want to be
able to allow it to be auto approved with", for a hands-off morning routine that casts to TVs).

Stored as one JSONB document on `tasks.allowances` so a new allowance is a key, not a
migration. Everything is off until the owner turns it on, and only jerv tasks read it: the
other agents hold none of these tools.

An allowance is never a standing grant. The runner turns a TV into the SAME per-chat grant an
approval card's "This chat" writes (`SqlSettingsStore.grant_casts`), keyed to the chat that run
creates and expiring `WINDOW_S` after the run starts, so the tool's own gate stays the only
gate and that chat asks again once the window is up. Past-chat search is narrower still: the
run writes its own answered ask (`ChatSearchAsks.grant_task`), claimed by that run alone and
honored by the database for `TASK_WINDOW`, and only the run's own turn is handed it.

The switched-off groups bind the run's own turn only. A later turn in that chat (a plan step,
the owner typing) gets the chat's ordinary tools, and needs an owner step to exist at all.

Typing on the owner's PC is deliberately not an allowance: its card also guards Windows-key
shortcuts (Win+R, then Enter, is a command), and an unattended run that read the web could be
steered into one.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from jbrain.agent.health_pass import FOOD_LOG_TOOL, HEALTH_TOOLS
from jbrain.agent.location_pass import LOCATION_TOOLS

# How long a run's allowances last from its start: long enough for a slow morning run to reach
# its casts, short enough that a chat reopened later is back to asking.
WINDOW_S = 30 * 60

# The groups the owner can switch off for a task. A tool in neither these nor OPT_IN_GROUPS is
# always offered: it is either harmless (time, maths, notes pads) or how jerv asks the owner
# something.
TOOL_GROUPS: dict[str, frozenset[str]] = {
    # Everything that brings outside text or media into the run, since that is what could
    # steer a run that may cast without asking.
    "web": frozenset(
        {
            "web_search",
            "web_fetch",
            "browse",
            "news",
            "news_briefing",
            "science_search",
            "image_search",
            "fetch_image",
            "grokipedia",
            "public_records",
            "portal_search",
            "weather",
            "nearby_places",
            "navigate",
            "research_report",
            "save_file",
            "analyze_stream",
            "grab_frame",
            "external_video",
            # A widget run fetches its sources, so it brings outside text in like web_fetch.
            "widget",
        }
    ),
    # What a task makes happen in the house: a TV, the desk panel, a Tile's song.
    "cast": frozenset({"cast_to_tv", "panel_notify", "ring_tile"}),
    "chats": frozenset({"search_chats", "message_chat", "ask_back", "edit_linked", "link_back"}),
    "making": frozenset(
        {
            "generate_image",
            "edit_image",
            "generate_music",
            "edit_music",
            "music_status",
            "stop_music",
            "make_loop",
            "track_lyrics",
            "track_levels",
            "track_score",
            "song_versions",
            "generation_models",
            "video_assets",
            "make_video",
            "video_status",
            "stop_video",
            "check_video",
            "read_video",
            "puppets",
            "generate_puppet",
        }
    ),
    "reminders": frozenset({"reminder", "future_task"}),
    "radio": frozenset({"radio", "aprs_recent"}),
    "pc": frozenset({"jcontrol", "desktop", "desk_handoff", "desk_share"}),
    # The owner's LAN cameras look into the house, so a task gets them only while switched on.
    # Saying and listening also need the owner's timed camera card in the task's chat.
    "cameras": frozenset(
        {"camera_look", "camera_move", "camera_events", "camera_say", "camera_listen"}
    ),
    "helpers": frozenset(
        {"spawn_subagent", "wait_subagents", "check_helpers", "message_helper", "stop_helper"}
    ),
}

# The groups a task gets only once the owner switches them ON (`tools_on`), the reverse of
# TOOL_GROUPS: a task saved before such a group existed stays without it.
HEALTH_GROUP = "health"
LOCATION_GROUP = "location"
OPT_IN_GROUPS: dict[str, frozenset[str]] = {
    # The owner's health statistics, off unless switched on, like a chat's own Health
    # statistics switch (agent/health_pass.py). The group's old name, so a task saved with it
    # on before F5 reads it on again.
    HEALTH_GROUP: HEALTH_TOOLS,
    # The owner's own location history, the task's copy of a chat's Location switch
    # (agent/location_pass.py; owner, 2026-12-27: standing permissions like location belong in
    # the task's own screen). The owner turns it on there; jerv can never grant it itself.
    LOCATION_GROUP: LOCATION_TOOLS,
}

# A TV id is the cast sidecar's own short id; the cap keeps a junk document small.
_MAX_TVS = 32
_MAX_ID = 64
# As many as there can be live pads (models/shared_pads.MAX_PADS).
_MAX_PADS = 12
_PAD_MODES = ("read", "edit")
_KEYS = {
    "cast_tvs",
    "search_chats",
    "tools_off",
    "tools_on",
    "shared_pads",
    "task_pad",
    "food_log",
}


@dataclass(frozen=True)
class TaskAllowances:
    cast_tvs: tuple[str, ...] = ()
    search_chats: bool = False
    tools_off: tuple[str, ...] = ()
    # OPT_IN_GROUPS the owner switched on; every other opt-in group is hidden.
    tools_on: tuple[str, ...] = ()
    # Shared pads a run's chat gets, by pad id, Read or Edit; a pad left out is Off.
    shared_pads: tuple[tuple[str, str], ...] = ()
    # The task's own pad, carried between its runs; off until the owner turns it on.
    task_pad: bool = False
    # The food log alone, with Health statistics off: on unless the owner turns it off, a task
    # saved before it existed included (owner, 2026-12-27: "default to on all the time").
    food_log: bool = True

    def reads_food(self) -> bool:
        return self.food_log or HEALTH_GROUP in self.tools_on

    def uses_pads(self) -> bool:
        return bool(self.shared_pads) or self.task_pad

    def hidden_tools(self) -> frozenset[str]:
        hidden: set[str] = set()
        for group in self.tools_off:
            hidden |= TOOL_GROUPS.get(group, frozenset())
        for group, tools in OPT_IN_GROUPS.items():
            if group not in self.tools_on:
                hidden |= tools
        if self.reads_food():
            hidden.discard(FOOD_LOG_TOOL)
        # Without a pad to reach, the shared pads tool would only ever refuse.
        if not self.uses_pads():
            hidden.add("shared_pads")
        return frozenset(hidden)

    def to_json(self) -> dict[str, Any]:
        return {
            "cast_tvs": list(self.cast_tvs),
            "search_chats": self.search_chats,
            "tools_off": list(self.tools_off),
            "tools_on": list(self.tools_on),
            "shared_pads": dict(self.shared_pads),
            "task_pad": self.task_pad,
            "food_log": self.food_log,
        }


def parse(raw: object) -> TaskAllowances:
    """Read a stored document leniently: junk reads as off, never as allowed."""
    doc: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    tvs = doc.get("cast_tvs")
    off = doc.get("tools_off")
    on = doc.get("tools_on")
    return TaskAllowances(
        cast_tvs=tuple(
            dict.fromkeys(t for t in (tvs if isinstance(tvs, list) else []) if _is_id(t))
        )[:_MAX_TVS],
        search_chats=doc.get("search_chats") is True,
        tools_off=tuple(
            dict.fromkeys(g for g in (off if isinstance(off, list) else []) if g in TOOL_GROUPS)
        ),
        tools_on=tuple(
            dict.fromkeys(g for g in (on if isinstance(on, list) else []) if g in OPT_IN_GROUPS)
        ),
        shared_pads=_pads(doc.get("shared_pads")),
        task_pad=doc.get("task_pad") is True,
        # Missing reads on, the default; junk reads off, as everywhere else here.
        food_log=doc.get("food_log", True) is True,
    )


def _pads(raw: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, Mapping):
        return ()
    kept = [(k, v) for k, v in raw.items() if _is_pad(k) and v in _PAD_MODES]
    return tuple(sorted(kept))[:_MAX_PADS]


def _is_pad(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def validate(raw: Mapping[str, Any]) -> TaskAllowances:
    """Read a document a client sent, refusing what `parse` would quietly drop."""
    unknown = set(raw) - _KEYS
    if unknown:
        raise ValueError(f"unknown allowance: {', '.join(sorted(unknown))}")
    tvs = raw.get("cast_tvs", [])
    if not isinstance(tvs, list) or not all(_is_id(t) for t in tvs) or len(tvs) > _MAX_TVS:
        raise ValueError("cast_tvs must be a list of TV ids")
    if not isinstance(raw.get("search_chats", False), bool):
        raise ValueError("search_chats must be true or false")
    off = raw.get("tools_off", [])
    if not isinstance(off, list) or any(g not in TOOL_GROUPS for g in off):
        raise ValueError("tools_off names an unknown tool group")
    on = raw.get("tools_on", [])
    if not isinstance(on, list) or any(g not in OPT_IN_GROUPS for g in on):
        raise ValueError("tools_on names an unknown tool group")
    pads = raw.get("shared_pads", {})
    if (
        not isinstance(pads, Mapping)
        or len(pads) > _MAX_PADS
        or not all(_is_pad(k) and v in _PAD_MODES for k, v in pads.items())
    ):
        raise ValueError("shared_pads maps pad ids to read or edit")
    if not isinstance(raw.get("task_pad", False), bool):
        raise ValueError("task_pad must be true or false")
    if not isinstance(raw.get("food_log", True), bool):
        raise ValueError("food_log must be true or false")
    return parse(raw)


def _is_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= _MAX_ID and value.isprintable()
