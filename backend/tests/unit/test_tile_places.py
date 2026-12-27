"""The pure part of a Tile's arrive/leave: what one hearing at a fence means."""

from jbrain.tile_trackers.places import crossing


def test_inside_after_outside_or_nothing_is_an_arrival() -> None:
    assert crossing(None, inside=True, inside_buffered=True) == "enter"
    assert crossing("outside", inside=True, inside_buffered=True) == "enter"
    assert crossing("inside", inside=True, inside_buffered=True) is None


def test_only_clear_of_the_buffer_is_a_departure() -> None:
    assert crossing("inside", inside=False, inside_buffered=True) is None
    assert crossing("inside", inside=False, inside_buffered=False) == "exit"
    # A first hearing outside says nothing about having left.
    assert crossing(None, inside=False, inside_buffered=False) is None
    assert crossing("outside", inside=False, inside_buffered=False) is None
