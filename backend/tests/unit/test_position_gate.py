"""The owner's precise fix never leaves the box in an outward tool call."""

from jbrain.agent.agents import BRAIN_MAKE_TOOLS
from jbrain.agent.position_gate import EGRESS_TOOLS, carries_position

HERE = (35.22710, -80.84310)


def test_the_screenshot_query_is_caught() -> None:
    assert carries_position({"query": "gas stations near 35.2271, -80.843"}, HERE)
    assert carries_position({"url": "https://maps.example/?q=35.22710,-80.84310"}, HERE)
    assert carries_position({"query": "35.23 N 80.84 W gas"}, HERE)
    assert carries_position({"task": {"text": "look near 35.227 -80.843"}}, HERE)
    assert carries_position({"url": "https://m.example/?q=gas%20near%2035.2271%2C-80.8431"}, HERE)


def test_city_level_or_unrelated_numbers_pass() -> None:
    assert not carries_position({"query": "gas stations near Cocoa, FL"}, HERE)
    assert not carries_position({"query": "35.2 -80.8"}, HERE)
    assert not carries_position({"query": "pi is 3.14159"}, HERE)
    assert not carries_position({"query": "latitude 35.2271 alone"}, HERE)
    assert not carries_position({"query": "40.7128, -74.0060"}, HERE)
    # A place nearby_places returned, a few km off, is a public place, not the owner.
    assert not carries_position({"url": "https://maps.example/?d=35.2600,-80.8100"}, HERE)


def test_no_fix_means_nothing_to_guard() -> None:
    assert not carries_position({"query": "35.2271, -80.843"}, None)


def test_the_web_tools_are_guarded() -> None:
    assert {"web_search", "web_fetch", "browse", "run_python", "spawn_subagent"} <= EGRESS_TOOLS
    assert {"nearby_places", "weather", "desktop", "jcontrol", "widget"} <= EGRESS_TOOLS


def test_a_helper_is_checked_against_the_roots_fix() -> None:
    from types import SimpleNamespace

    from jbrain.agent.position_gate import guarded
    from jbrain.agent.tree import TreeState

    tree = TreeState()
    tree.guard_here = HERE
    helper = SimpleNamespace(here=None, tree=tree)
    assert guarded(helper) == HERE
    assert guarded(SimpleNamespace(here=(1.0, 2.0), tree=tree)) == (1.0, 2.0)
    assert guarded(SimpleNamespace(here=None, tree=None)) is None


def test_offline_python_is_free_only_for_a_turn_with_no_other_way_off_the_box() -> None:
    from types import SimpleNamespace

    from jbrain.agent.position_gate import egresses

    brain = SimpleNamespace(agent_tools=frozenset({"run_python", "pad_read", "location_history"}))
    jerv = SimpleNamespace(agent_tools=frozenset({"run_python", "web_search"}))
    assert not egresses("run_python", brain)
    assert egresses("run_python", jerv)
    # A context that never learned its tools proves nothing, so it stays checked.
    assert egresses("run_python", SimpleNamespace(agent_tools=frozenset()))
    assert egresses("run_python", SimpleNamespace())
    assert egresses("web_search", brain) and not egresses("pad_read", jerv)


# Tools Brain holds whose class says they could leave the box but which do not.
# Brain's making set (agents.BRAIN_MAKE_TOOLS) is vetted too: each renders, paints or reads
# on the box and takes no address. `widget` is in EGRESS_TOOLS, and only a turn without the
# web treats it as on the box (`offline`).
_VETTED_OFFLINE = (
    frozenset({"run_python", "pad_read", "pad_write", "pad_edit", "pad_delete"}) | BRAIN_MAKE_TOOLS
) - {"widget"}


def test_every_tool_brain_holds_that_could_leave_the_box_is_guarded() -> None:
    """`offline` reads EGRESS_TOOLS as the whole list of ways off the box, and a Brain turn it
    calls offline gets raw coordinates. So a web- or external-class tool Brain gains must be
    listed there or vetted here, or this fails rather than handing coordinates out."""
    from pathlib import Path

    from jbrain.agent.agents import AGENTS, ASK_OWNER_TOOL
    from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry, load_tool

    tools_dir = Path(__file__).parents[2] / "src/jbrain/agent/tools"
    tools = [RegisteredTool(load_tool(p), handler=None) for p in sorted(tools_dir.glob("*.tool"))]  # type: ignore[arg-type]
    registry = ToolRegistry(tools)
    curator = AGENTS["curator"]
    held = registry.allowed_names(
        ["general", "health", "finance", "location"], curator.tools, curator.extra_tools
    )
    outward = {n for n in held if registry.get(n).permission in ("web", "external")} - {
        ASK_OWNER_TOOL
    }
    assert outward - EGRESS_TOOLS - _VETTED_OFFLINE == set()
    # And the turn the owner asked raw fixes for is offline as Brain really holds its tools,
    # not only in a hand-built set.
    from types import SimpleNamespace

    from jbrain.agent.position_gate import offline

    assert offline(SimpleNamespace(agent_tools=held))


def test_a_relay_turn_is_never_offline() -> None:
    from types import SimpleNamespace

    from jbrain.agent.position_gate import egresses, offline

    tools = frozenset({"run_python", "pad_write"})
    assert offline(SimpleNamespace(agent_tools=tools))
    assert not offline(SimpleNamespace(agent_tools=tools, ask_back=object()))
    assert not offline(SimpleNamespace(agent_tools=tools | {"web_fetch"}))
    # A widget fetches nothing in a turn without the web (widgettools.holds_web).
    assert offline(SimpleNamespace(agent_tools=tools | {"widget"}))
    assert not offline(SimpleNamespace(agent_tools=tools | {"widget", "web_fetch"}))
    # A staged lookup the owner approves word for word doesn't count; its arguments are checked.
    assert offline(SimpleNamespace(agent_tools=tools | {"lookup_medication"}))
    assert egresses("lookup_medication", SimpleNamespace(agent_tools=tools))


def test_a_staged_lookup_refuses_any_coordinate_pair_and_passes_a_name() -> None:
    from types import SimpleNamespace

    from jbrain.agent.position_gate import refused

    brain = SimpleNamespace(agent_tools=frozenset({"run_python", "lookup_medication"}), here=None)
    assert refused("lookup_medication", {"name": "40.01234 -105.27110"}, brain)
    assert refused("lookup_condition", {"name": "near 40.012,-105.271"}, brain)
    assert not refused("lookup_medication", {"name": "metformin 500"}, brain)
    assert not refused("lookup_medication", {"name": "vitamin D 2.5 mg"}, brain)
    # Offline Python may carry them; a tool off every list is not this gate's.
    assert not refused("run_python", {"code": "df[df.lat > 40.01234]"}, brain)
    assert not refused("pad_read", {"name": "40.01234 -105.27110"}, brain)
