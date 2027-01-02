"""A widget's controls (WIDGETS_PLAN.md §5b, W2): what Dave may declare, what value the owner may
set, and which input may fill an address. These are the security paths that keep a computed
value out of a URL, so every refusal is here."""

from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.agent.widgetcontrols import (
    ControlError,
    actions_of,
    ask_of,
    check_slots,
    check_value,
    checked_values,
    effective_values,
    fill_message,
    fill_url,
    inputs_of,
    parse_controls,
    slot_view,
)

RADIUS = {
    "type": "number",
    "name": "radius",
    "label": "Radius",
    "min": 10,
    "max": 60,
    "step": 5,
    "unit": "nm",
    "default": 30,
}
SHOW = {"type": "choice", "name": "show", "label": "Show", "options": ["all", "low only"]}
LABELS = {"type": "toggle", "name": "labels", "label": "Labels", "default": True}
NOTE = {"type": "text", "name": "note", "label": "Note"}
ZOOM = {"type": "button", "label": "Zoom in", "action": "zoom-in"}
ASK = {"type": "ask", "label": "Ask Dave", "message": "Closest plane inside {radius} nm?"}


def _all() -> tuple[dict[str, Any], ...]:
    return parse_controls([ASK, ZOOM, RADIUS, SHOW, LABELS, NOTE])


def test_an_ask_about_plain_words_and_numbers_passes() -> None:
    message = "Tell me about the closest plane inside {radius} nm, e.g. N100DZ. Is 3.5 safe?"
    assert parse_controls([RADIUS, ASK | {"message": message}])[1]["message"] == message


def test_controls_parse_to_a_canonical_list_inputs_first() -> None:
    got = _all()
    assert [c["type"] for c in got] == [
        "number",
        "choice",
        "toggle",
        "text",
        "button",
        "ask",
    ]
    assert got[0] == RADIUS
    assert got[1]["default"] == "all"
    assert got[3] == NOTE | {"default": ""}
    assert parse_controls(None) == ()
    assert parse_controls([{"type": "number", "name": "n", "label": "N", "min": 0, "max": 1}])[
        0
    ] == {
        "type": "number",
        "name": "n",
        "label": "N",
        "min": 0,
        "max": 1,
        "step": 1,
        "unit": "",
        "default": 0,
    }
    assert set(inputs_of(got)) == {"radius", "show", "labels", "note"}
    assert actions_of(got) == {"zoom-in"}
    assert ask_of(got) == ASK
    assert ask_of(()) is None


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        ({"type": "number"}, "must be a list"),
        (["x"], "each control is"),
        ([{"type": "slider", "name": "a", "label": "A"}], "is not one of"),
        ([RADIUS | {"name": "Radius"}], "input name"),
        ([RADIUS | {"label": ""}], "1 to 24 characters"),
        ([RADIUS | {"label": "x" * 25}], "1 to 24 characters"),
        ([RADIUS | {"label": "a\nb"}], "one line"),
        ([RADIUS | {"label": 5}], "must be text"),
        ([RADIUS | {"min": "10"}], "min must be a number"),
        ([RADIUS | {"min": True}], "min must be a number"),
        ([RADIUS | {"max": float("inf")}], "max must be a number"),
        ([RADIUS | {"min": 60}], "below its max"),
        ([RADIUS | {"step": 0}], "step must be at least"),
        ([RADIUS | {"step": 1e-9}], "step must be at least"),
        ([RADIUS | {"max": 10**400}], "within"),
        ([RADIUS | {"min": -(10**13)}], "within"),
        ([RADIUS | {"max": 1e13}], "within"),
        ([RADIUS | {"step": 100}], "no wider than its range"),
        ([RADIUS | {"default": 70}], "default must be in its range"),
        ([RADIUS | {"default": 32}], "on its step"),
        ([RADIUS | {"unit": "nautical miles"}], "unit must be"),
        ([SHOW | {"options": ["all"]}], "2 to 6 options"),
        ([SHOW | {"options": "all,low"}], "2 to 6 options"),
        ([SHOW | {"options": ["a", "a"]}], "an option twice"),
        ([SHOW | {"options": ["a", "x" * 33]}], "1 to 32"),
        ([SHOW | {"default": "none"}], "one of its options"),
        ([LABELS | {"default": "yes"}], "true or false"),
        ([NOTE | {"default": "x" * 61}], "1 to 60"),
        ([ZOOM | {"action": "Zoom In"}], "button action"),
        ([ZOOM | {"label": ""}], "label"),
        ([ASK | {"message": ""}], "1 to 300"),
        ([ASK | {"message": "x" * 301}], "1 to 300"),
        ([ASK | {"message": "see https://evil.example/{radius}"}], "can't name a site"),
        ([ASK | {"message": "see www.evil.example"}], "can't name a site"),
        ([RADIUS, ASK | {"message": "read evil.com about {radius}"}], "can't name a site"),
        ([ASK | {"message": "ping 10.0.0.5 please"}], "can't name a site"),
        ([ASK | {"message": "ping [::1] please"}], "can't name a site"),
        ([SHOW | {"options": ["all", "evil.com"]}], "can't name a site"),
        ([NOTE | {"default": "see attacker.example.com"}], "can't name a site"),
        ([NOTE | {"default": "go to 192.168.1.4"}], "can't name a site"),
        ([RADIUS, ASK | {"message": "about {height}"}], "is no input"),
        ([RADIUS, ASK | {"message": "about {radius"}], "stray"),
        ([RADIUS, ASK | {"message": "about radius}"}], "stray"),
        ([RADIUS, RADIUS], "share a name"),
        ([ZOOM, ZOOM], "share an action"),
        ([ASK, ASK], "one ask button"),
        ([RADIUS | {"name": f"r{i}"} for i in range(7)], "at most 6 inputs"),
        ([ZOOM | {"action": f"a{i}"} for i in range(5)], "4 buttons"),
    ],
)
def test_parse_controls_refuses(raw: object, words: str) -> None:
    with pytest.raises(ControlError, match=words):
        parse_controls(raw)


def test_an_ask_without_slots_needs_no_inputs() -> None:
    assert parse_controls([ASK | {"message": "What is near?"}])[0]["message"] == "What is near?"


@pytest.mark.parametrize(
    ("control", "raw", "value"),
    [
        (RADIUS, 40, 40),
        (RADIUS, 40.0, 40),
        (RADIUS | {"min": 0.5, "max": 2.5, "step": 0.5, "default": 1.0}, 1.5, 1.5),
        (SHOW | {"default": "all"}, "low only", "low only"),
        (LABELS, False, False),
        (NOTE, "  hello  ", "hello"),
    ],
)
def test_a_value_the_control_allows(control: dict[str, Any], raw: object, value: object) -> None:
    assert check_value(control, raw) == value


@pytest.mark.parametrize(
    ("control", "raw", "words"),
    [
        (RADIUS, 65, "from 10 to 60"),
        (RADIUS, 5, "from 10 to 60"),
        (RADIUS, 33, "in steps of 5"),
        (RADIUS, "40", "must be a number"),
        (RADIUS, True, "must be a number"),
        (SHOW, "../../admin", "must be one of"),
        (LABELS, 1, "on or off"),
        (NOTE, "x" * 61, "1 to 60"),
        (NOTE, "a\nb", "one line"),
        (NOTE, "nytimes.com", "can't name a site"),
        (RADIUS, 10**400, "within"),
    ],
)
def test_a_value_the_control_refuses(control: dict[str, Any], raw: object, words: str) -> None:
    with pytest.raises(ControlError, match=words):
        check_value(control, raw)


def test_effective_values_are_the_owners_while_they_fit_else_the_default() -> None:
    controls = _all()
    assert effective_values(controls, {}) == {
        "radius": 30,
        "show": "all",
        "labels": True,
        "note": "",
    }
    got = effective_values(controls, {"radius": 45, "show": "gone", "stray": 1})
    assert got["radius"] == 45 and got["show"] == "all" and "stray" not in got


def test_checked_values_take_only_declared_inputs() -> None:
    controls = _all()
    assert checked_values(controls, {"radius": 50, "labels": False}) == {
        "radius": 50,
        "labels": False,
    }
    with pytest.raises(ControlError, match="no input named 'zoom'"):
        checked_values(controls, {"zoom": 2})
    with pytest.raises(ControlError, match="must be an object"):
        checked_values(controls, [50])
    with pytest.raises(ControlError, match="from 10 to 60"):
        checked_values(controls, {"radius": 600})


def test_a_slot_is_a_declared_number_or_choice_in_the_path_or_query() -> None:
    controls = _all()
    assert check_slots("https://api.adsb.lol/v2/point/1/2/{radius}?s={show}", controls) == [
        "radius",
        "show",
    ]
    assert check_slots("https://api.adsb.lol/v2/x", controls) == []


@pytest.mark.parametrize(
    ("url", "words"),
    [
        ("https://{show}.example.com/x", "in the host"),
        ("https://api.example.com/{note}", "from a text input"),
        ("https://api.example.com/{labels}", "from a toggle input"),
        ("https://api.example.com/{height}", "is no input"),
        ("https://api.example.com/{radius", "stray"),
        ("https://api.example.com/radius}", "stray"),
        ("https://api.example.com/a/{dots}/b", "a . or .. option"),
    ],
)
def test_a_slot_is_refused(url: str, words: str) -> None:
    dots = {"type": "choice", "name": "dots", "label": "Dots", "options": ["a", ".."]}
    with pytest.raises(ControlError, match=words):
        check_slots(url, (*_all(), *parse_controls([dots])))


NOW = datetime(2027, 1, 2, 2, 33, 9, 500_000, tzinfo=UTC)


def test_fill_url_encodes_every_value_as_one_piece() -> None:
    url = "https://api.example.com/d/{radius}?show={show}"
    assert fill_url(url, {"radius": 40, "show": "low only"}, NOW) == (
        "https://api.example.com/d/40?show=low%20only"
    )
    assert fill_url(url, {"radius": 2.0, "show": "a/b?c#d"}, NOW) == (
        "https://api.example.com/d/2?show=a%2Fb%3Fc%23d"
    )
    assert fill_url(url, {"radius": 1.5, "show": "x"}, NOW).startswith(
        "https://api.example.com/d/1.5"
    )


def test_now_busts_a_cache_from_the_query_with_the_runs_clock() -> None:
    url = "https://preview.example.com/thumbnail?stream=base&_={now}"
    # No input backs {now}: the box fills it, so the owner's values can't.
    assert check_slots(url, ()) == ["now"]
    assert (
        fill_url(url, {}, NOW) == "https://preview.example.com/thumbnail?stream=base&_=1798857189"
    )
    assert fill_url(url, {"now": "../x"}, NOW).endswith("_=1798857189")
    assert slot_view(url, ()) == []


@pytest.mark.parametrize(
    "url",
    ["https://api.example.com/{now}/x", "https://api.example.com/x#{now}"],
)
def test_now_is_refused_outside_the_query(url: str) -> None:
    with pytest.raises(ControlError, match="outside the query"):
        check_slots(url, ())


def test_now_is_no_input_name() -> None:
    with pytest.raises(ControlError, match="the run's clock"):
        parse_controls([{**RADIUS, "name": "now"}])


def test_fill_message_words_each_input() -> None:
    message = "Inside {radius} nm, labels {labels}, {missing}"
    assert fill_message(message, {"radius": 40, "labels": False}) == (
        "Inside 40 nm, labels off, {missing}"
    )
    assert fill_message("{labels}", {"labels": True}) == "on"


def test_slot_view_names_what_may_fill_each_slot() -> None:
    url = "https://api.example.com/{radius}/{show}/{radius}/{gone}"
    assert slot_view(url, _all()) == [
        {"name": "radius", "kind": "number", "min": 10, "max": 60, "step": 5, "unit": "nm"},
        {"name": "show", "kind": "choice", "options": ["all", "low only"]},
    ]
