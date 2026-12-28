"""Keeps the owner's precise position out of anything a tool sends off the box.

The `current_location` prose told jerv never to web-search raw coordinates, and on
2026-12-23 it reasoned past that and searched the fix itself. The owner had just
chosen how much of their position may leave the box for a nearby lookup ("OpenStreetMap,
coarse area only"), so the same line is held here, in code, for every tool that carries
its arguments to the outside: a call whose arguments hold a coordinate pair near this
turn's fix, to two or more decimals (about a kilometer or finer), is refused before it
runs. One decimal (about 11 km) is city level, which the tools already share.
"""

import json
import re
from typing import Any
from urllib.parse import unquote

# Tools whose arguments leave the box, as a query, an address, code with network access,
# or a task for a helper who can do any of those.
EGRESS_TOOLS: frozenset[str] = frozenset(
    {
        "web_search",
        "web_fetch",
        "browse",
        "news",
        "science_search",
        "image_search",
        "fetch_image",
        "grokipedia",
        "public_records",
        "portal_search",
        "research_report",
        "external_video",
        "run_python",
        # Its sources are fetched on every run, from addresses fixed when it is saved.
        "widget",
        # Its own query takes a kind or a name; the fix it searches around is never one.
        "nearby_places",
        "spawn_subagent",
        "message_helper",
        "tell_helper",
        "weather",
        "save_file",
        "analyze_stream",
        "desktop",
        "jcontrol",
        "moltbook",
        "moltbook_post",
        "moltbook_comment",
        "moltbook_profile_update",
    }
)

# Within this many degrees of the fix, a number counts as the owner's coordinate.
_NEAR_DEG = 0.01
_NUMBER = re.compile(r"(?<![\d.])(-?\d{1,3}\.(\d{2,}))")

REFUSAL = (
    "Refused: these arguments contain the owner's precise coordinates, which never leave the"
    " box. For places near the owner use nearby_places; otherwise search by the city name"
    " from current_location."
)


# The sandbox has no network (deploy/pysandbox/runner.py), so run_python is gated for what a
# turn could do next with what it printed. A turn holding no other tool that leaves the box (a
# Brain chat) can't, and its owner asked to work on raw fixes in Python (2026-12-28): a filter
# on the corner they live by names the corner.
_OFFLINE_CODE = "run_python"


def egresses(name: str, ctx: Any) -> bool:
    """Whether the call named `name` is checked for the owner's fix this turn."""
    if name not in EGRESS_TOOLS:
        return False
    if name != _OFFLINE_CODE:
        return True
    # An unfilled set (a context built without the turn's tools) is no proof of anything.
    held = set(getattr(ctx, "agent_tools", None) or ())
    return _OFFLINE_CODE not in held or bool((held & EGRESS_TOOLS) - {_OFFLINE_CODE})


def guarded(ctx: Any) -> tuple[float, float] | None:
    """The fix a call is checked against: the turn's own, else its tree root's."""
    here = getattr(ctx, "here", None)
    if here is not None:
        return here
    tree = getattr(ctx, "tree", None)
    return getattr(tree, "guard_here", None) if tree is not None else None


def _numbers(text: str) -> list[float]:
    return [float(m.group(1)) for m in _NUMBER.finditer(text)]


def carries_position(arguments: object, here: tuple[float, float] | None) -> bool:
    """True when the arguments hold both halves of the fix to about a kilometer."""
    if here is None:
        return False
    try:
        text = json.dumps(arguments, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(arguments)
    # An address carries a query encoded (`%2C`, `%20`), which hides where a number starts.
    text = unquote(unquote(text))
    lat, lon = here
    values = [abs(v) for v in _numbers(text)]
    near_lat = any(abs(v - abs(lat)) <= _NEAR_DEG for v in values)
    near_lon = any(abs(v - abs(lon)) <= _NEAR_DEG for v in values)
    return near_lat and near_lon
