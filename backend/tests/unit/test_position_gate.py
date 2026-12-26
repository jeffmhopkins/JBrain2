"""The owner's precise fix never leaves the box in an outward tool call."""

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
    assert {"nearby_places", "weather", "desktop", "jcontrol", "flight_track"} <= EGRESS_TOOLS


def test_a_flight_track_point_search_at_the_owner_is_caught() -> None:
    assert carries_position({"lat": HERE[0], "lon": HERE[1], "radius_nm": 10}, HERE)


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
