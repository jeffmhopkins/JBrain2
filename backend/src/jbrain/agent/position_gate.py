"""Keeps the owner's precise position out of anything a tool sends off the box.

The `current_location` prose told jerv never to web-search raw coordinates, and on
2026-12-23 it reasoned past that and searched the fix itself. The owner had just
chosen how much of their position may leave the box for a nearby lookup ("OpenStreetMap,
coarse area only"), so the same line is held here, in code, for every tool that carries
its arguments to the outside: a call whose arguments hold a coordinate pair near this
turn's fix, to two or more decimals (about a kilometer or finer), is refused before it
runs. One decimal (about 11 km) is city level, which the tools already share.

The one exception is run_python in a turn with no other way off the box (`offline`, a Brain
chat): its sandbox has no network, and the owner works on raw fixes there (2026-12-28).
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
        # Its destination's words go to the address search.
        "navigate",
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
        # Staged off-box medical lookups (NLM): their arguments are checked like any other's.
        "lookup_condition",
        "lookup_medication",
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
# Outward tools that don't make a turn "online": each sends one name, only once the owner has
# read the exact request on a staged card, and its arguments are still checked for the fix. Every
# Brain chat holds them, so counting them would leave no Brain turn offline.
_STAGED = frozenset({"lookup_condition", "lookup_medication"})
_WIDGET = "widget"


def offline(ctx: Any) -> bool:
    """Whether this turn holds no way off the box but the offline run_python: a Brain chat's
    own turn. Not a turn relaying to another chat (`ask_back`), whose answer goes to a chat
    that may hold the web. An unfilled tool set (a context built without the turn's tools) is
    no proof of anything, so it is never offline."""
    held = set(getattr(ctx, "agent_tools", None) or ())
    if _OFFLINE_CODE not in held or getattr(ctx, "ask_back", None) is not None:
        return False
    # A widget fetches only in a turn that holds the web: without `web_fetch` a save with
    # sources is refused (`widgettools.holds_web`), so Brain's widget reads its pad alone.
    on_box = {_WIDGET} if "web_fetch" not in held else set()
    return not (held & EGRESS_TOOLS) - _STAGED - {_OFFLINE_CODE} - on_box


def egresses(name: str, ctx: Any) -> bool:
    """Whether the call named `name` is checked for the owner's fix this turn."""
    if name not in EGRESS_TOOLS:
        return False
    return name != _OFFLINE_CODE or not offline(ctx)


# Three decimals is about 100 m. A drug or condition name holds no such number, so a pair of
# them in a staged lookup is a position, the owner's or any other the export put in view.
_FINE = re.compile(r"(?<![\d.])-?\d{1,3}\.\d{3,}")


def refused(name: str, arguments: object, ctx: Any) -> bool:
    """Whether the call is refused for carrying a position: near this turn's fix for any
    outward tool, and any coordinate pair at all for a staged lookup, since a Brain turn that
    is offline can hold a whole export's coordinates."""
    if not egresses(name, ctx):
        return False
    if carries_position(arguments, guarded(ctx)):
        return True
    if name not in _STAGED:
        return False
    try:
        text = json.dumps(arguments, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(arguments)
    return len(_FINE.findall(unquote(unquote(text)))) >= 2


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
