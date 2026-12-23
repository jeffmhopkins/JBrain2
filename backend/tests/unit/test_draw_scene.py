"""The canvas scene fold (jbrain.draw.scene) — AGENT_CANVAS_PLAN §4.

The behavior under test is mostly about FAILURE: a batch with one bad op must still
land the other nineteen, a clamp must be reported rather than silently applied, and an
edit by id must refuse an id that isn't there instead of silently doing nothing. Those
are the things a model running at ~7 t/s cannot afford to get wrong twice.
"""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.draw.scene import (
    DEFAULT_STROKE_PX,
    DEFAULT_TEXT_PX,
    MARK_KINDS,
    MAX_ELEMENTS,
    MAX_HTML_CHARS,
    MAX_LISTED_IDS,
    MAX_PAGE_MARKUP_BYTES,
    MAX_TEXT_CHARS,
    SCENE_VERSION,
    Background,
    Element,
    Scene,
    SceneError,
    apply_ops,
    inner_ids,
)
from jbrain.htmlrender import MAX_MARKUP_BYTES


def _scene(width: int = 1000, height: int = 500) -> Scene:
    return Scene(canvas_id="cv1", background=Background(kind="blank", width=width, height=height))


def _apply(ops: list[dict[str, Any]], scene: Scene | None = None) -> tuple[Scene, Any]:
    return apply_ops(scene or _scene(), ops)


# --- the happy path ---------------------------------------------------------


def test_pixels_in_fractions_out() -> None:
    # The model speaks pixels; the scene stores fractions (§4.2).
    scene, _ = _apply([{"op": "rect", "x": 100, "y": 50, "w": 400, "h": 200}])
    assert scene.elements[0].at == {"x": 0.1, "y": 0.1, "x2": 0.5, "y2": 0.5}


def test_ids_are_sequential_and_stable_across_batches() -> None:
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "a"}])
    scene, _ = apply_ops(scene, [{"op": "text", "x": 2, "y": 2, "text": "b"}])
    assert [e.id for e in scene.elements] == ["e1", "e2"]


def test_defaults_applied() -> None:
    scene, _ = _apply([{"op": "text", "x": 10, "y": 10, "text": "hi"}])
    el = scene.elements[0]
    assert (el.size, el.stroke, el.tone, el.fill) == (
        DEFAULT_TEXT_PX,
        DEFAULT_STROKE_PX,
        "auto",
        False,
    )


def test_report_lists_what_landed() -> None:
    _scene_out, report = _apply(
        [
            {"op": "rect", "x": 1, "y": 1, "w": 5, "h": 5},
            {"op": "text", "x": 1, "y": 1, "text": "x"},
        ]
    )
    assert report.applied == ["e1 rect", "e2 text"]
    assert "applied 2 of 2" in report.line(2)


# --- partial apply: the core promise ----------------------------------------


def test_one_bad_op_does_not_lose_the_batch() -> None:
    ops: list[dict[str, Any]] = [{"op": "text", "x": i, "y": i, "text": str(i)} for i in range(5)]
    ops.insert(2, {"op": "rect", "x": 1, "y": 1})  # missing w/h
    scene, report = _apply(ops)
    assert len(scene.elements) == 5
    assert len(report.skipped) == 1
    assert "missing w" in report.skipped[0]


def test_skip_reason_names_the_op_index_and_kind() -> None:
    _s, report = _apply(
        [{"op": "text", "x": 1, "y": 1, "text": "ok"}, {"op": "arrow", "x": 1, "y": 1}]
    )
    assert report.skipped[0].startswith("op 2 (arrow) skipped:")


def test_unknown_op_lists_the_vocabulary() -> None:
    _s, report = _apply([{"op": "sparkle", "x": 1, "y": 1}])
    assert "unknown op 'sparkle'" in report.skipped[0]
    assert "label_box" in report.skipped[0]


def test_non_object_op_is_skipped_not_fatal() -> None:
    _s, report = _apply(["draw a cat", {"op": "text", "x": 1, "y": 1, "text": "ok"}])  # type: ignore[list-item]
    assert len(report.applied) == 1
    assert "expected an object" in report.skipped[0]


# --- clamping is reported, never silent -------------------------------------


def test_out_of_bounds_is_clamped_and_reported() -> None:
    scene, report = _apply([{"op": "rect", "x": 900, "y": 100, "w": 400, "h": 50}])
    assert scene.elements[0].at["x2"] == 1.0
    assert any("clamped to the canvas edge" in n for n in report.notes)


def test_negative_coordinate_is_clamped_and_reported() -> None:
    scene, report = _apply([{"op": "text", "x": -50, "y": 20, "text": "off"}])
    assert scene.elements[0].at["x"] == 0.0
    assert any("outside" in n for n in report.notes)


def test_in_bounds_draws_without_a_note() -> None:
    _s, report = _apply([{"op": "rect", "x": 10, "y": 10, "w": 10, "h": 10}])
    assert report.notes == []


def test_a_wholly_offscreen_box_is_refused_not_clamped_to_nothing() -> None:
    # Clamping a box that starts past the right edge would collapse it to zero width
    # and draw an invisible mark the model would then believe exists.
    _s, report = _apply([{"op": "rect", "x": 2000, "y": 20, "w": 100, "h": 100}])
    assert "entirely off-canvas" in report.skipped[0]


# --- per-op validation ------------------------------------------------------


@pytest.mark.parametrize(
    ("op", "missing"),
    [
        ({"op": "text", "x": 1, "y": 1}, "text"),
        ({"op": "callout", "x": 1, "y": 1, "x2": 2, "y2": 2}, "text"),
        ({"op": "label_box", "x": 1, "y": 1, "w": 5, "h": 5}, "text"),
    ],
)
def test_text_bearing_ops_require_text(op: dict[str, Any], missing: str) -> None:
    _s, report = _apply([op])
    assert missing in report.skipped[0]


def test_zero_length_line_is_refused() -> None:
    # Would render as nothing; the model must be told rather than left believing it drew.
    _s, report = _apply([{"op": "line", "x": 10, "y": 10, "x2": 10, "y2": 10}])
    assert "same point" in report.skipped[0]


def test_non_positive_extent_is_refused() -> None:
    _s, report = _apply([{"op": "rect", "x": 10, "y": 10, "w": 0, "h": 40}])
    assert "must be positive" in report.skipped[0]


def test_non_numeric_coordinate_is_refused_with_the_field_name() -> None:
    _s, report = _apply([{"op": "text", "x": "left", "y": 10, "text": "x"}])
    assert "x must be a number" in report.skipped[0]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_coordinate_is_refused(bad: float) -> None:
    _s, report = _apply([{"op": "text", "x": bad, "y": 10, "text": "x"}])
    assert "finite" in report.skipped[0]


def test_unknown_tone_degrades_to_auto_with_a_note() -> None:
    # Degrade rather than skip: the mark is what matters, the color is advisory.
    scene, report = _apply([{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9, "tone": "chartreuse"}])
    assert scene.elements[0].tone == "auto"
    assert any("unknown tone" in n for n in report.notes)


def test_text_is_truncated_not_rejected() -> None:
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "z" * 900}])
    assert len(scene.elements[0].text) == MAX_TEXT_CHARS


def test_sizes_are_bounded() -> None:
    scene, _ = _apply(
        [
            {"op": "text", "x": 1, "y": 1, "text": "a", "size": 9999, "width": 9999},
            {"op": "text", "x": 1, "y": 1, "text": "b", "size": -5, "width": -5},
        ]
    )
    assert scene.elements[0].size <= 200 and scene.elements[0].stroke <= 40
    assert scene.elements[1].size >= 8 and scene.elements[1].stroke >= 1


def test_boolean_is_not_silently_a_number() -> None:
    # bool is an int subclass in Python; `size: true` must fall back, not become 1px.
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "a", "size": True}])
    assert scene.elements[0].size == DEFAULT_TEXT_PX


# --- editing by id ----------------------------------------------------------


def test_delete_removes_one_mark() -> None:
    scene, _ = _apply(
        [{"op": "text", "x": 1, "y": 1, "text": "a"}, {"op": "text", "x": 2, "y": 2, "text": "b"}]
    )
    scene, report = apply_ops(scene, [{"op": "delete", "id": "e1"}])
    assert [e.id for e in scene.elements] == ["e2"]
    assert report.applied == ["deleted e1"]


def test_delete_of_a_missing_id_lists_what_exists() -> None:
    # Silently succeeding would leave the model believing it fixed the figure.
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "a"}])
    _s, report = apply_ops(scene, [{"op": "delete", "id": "e9"}])
    assert "no mark 'e9'" in report.skipped[0]
    assert "marks are: e1" in report.skipped[0]


def test_move_shifts_every_coordinate_of_the_mark() -> None:
    scene, _ = _apply([{"op": "rect", "x": 100, "y": 50, "w": 100, "h": 100}])
    scene, _ = apply_ops(scene, [{"op": "move", "id": "e1", "dx": 100, "dy": -50}])
    at = scene.elements[0].at
    assert (at["x"], at["x2"]) == pytest.approx((0.2, 0.3))
    assert (at["y"], at["y2"]) == pytest.approx((0.0, 0.2))  # y clamped at the top edge


def test_move_needs_a_direction() -> None:
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "a"}])
    _s, report = apply_ops(scene, [{"op": "move", "id": "e1"}])
    assert "non-zero dx" in report.skipped[0]


def test_ids_are_not_reused_after_a_delete() -> None:
    # Reusing e1 would make a stale reference in the model's context silently address
    # a different mark.
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "a"}])
    scene, _ = apply_ops(scene, [{"op": "delete", "id": "e1"}])
    scene, _ = apply_ops(scene, [{"op": "text", "x": 2, "y": 2, "text": "b"}])
    assert [e.id for e in scene.elements] == ["e2"]


def test_clear_empties_the_canvas_but_keeps_the_background() -> None:
    scene, _ = _apply([{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9}])
    scene, _ = apply_ops(scene, [{"op": "clear"}])
    assert scene.elements == ()
    assert scene.background.width == 1000


def test_element_cap_refuses_further_marks() -> None:
    scene = _scene()
    scene, _ = apply_ops(scene, [{"op": "text", "x": 1, "y": 1, "text": "x"}] * MAX_ELEMENTS)
    _s, report = apply_ops(scene, [{"op": "text", "x": 1, "y": 1, "text": "over"}])
    assert f"already holds {MAX_ELEMENTS} marks" in report.skipped[0]


# --- round-trip + summary ---------------------------------------------------


def test_scene_round_trips_through_json_shape() -> None:
    scene, _ = _apply(
        [
            {"op": "label_box", "x": 10, "y": 20, "w": 30, "h": 40, "text": "hi", "tone": "info"},
            {"op": "callout", "x": 1, "y": 2, "x2": 3, "y2": 4, "text": "there"},
        ]
    )
    assert Scene.from_dict(scene.to_dict()) == scene


def test_from_dict_rejects_a_corrupt_scene() -> None:
    with pytest.raises(SceneError):
        Scene.from_dict({"canvas_id": "cv1"})  # no background


def test_from_dict_rejects_a_corrupt_element() -> None:
    with pytest.raises(SceneError):
        Scene.from_dict(
            {
                "canvas_id": "cv1",
                "background": {"kind": "blank", "width": 10, "height": 10, "ref": None},
                "elements": [{"id": "e1"}],
            }
        )


def test_summary_is_in_pixels_so_it_feeds_the_next_op() -> None:
    # The model must be able to copy a number straight out of the summary into its
    # next op without doing arithmetic on fractions.
    scene, _ = _apply([{"op": "rect", "x": 100, "y": 50, "w": 400, "h": 200, "text": ""}])
    assert scene.summary() == "e1 rect(100,50 400x200)"


def test_summary_of_an_empty_canvas() -> None:
    assert _scene().summary() == "no marks yet"


# --- defaults scale with the canvas ----------------------------------------


def test_defaults_scale_up_on_a_large_photo() -> None:
    # Observed live: the first real annotation put correct boxes on a 4080px phone
    # photo, but a 3px stroke on a 4080px canvas renders as a hairline — the boxes were
    # right and nearly invisible. Defaults are proportions now, not absolutes.
    scene, _ = _apply(
        [{"op": "label_box", "x": 10, "y": 10, "w": 200, "h": 200, "text": "bottle"}],
        _scene(4080, 3072),
    )
    assert scene.elements[0].stroke == 10
    assert scene.elements[0].size == 49


def test_a_small_sheet_is_unchanged() -> None:
    # The scaling must be a no-op at the size the floors were tuned for, so an existing
    # blank-canvas figure renders byte-identically.
    scene, _ = _apply([{"op": "rect", "x": 10, "y": 10, "w": 50, "h": 50}], _scene(1024, 768))
    assert (scene.elements[0].stroke, scene.elements[0].size) == (
        DEFAULT_STROKE_PX,
        DEFAULT_TEXT_PX,
    )


def test_an_explicit_size_always_wins() -> None:
    # Scaling decides what an OMITTED value means; it must never override the model.
    scene, _ = _apply(
        [{"op": "text", "x": 10, "y": 10, "text": "x", "size": 20, "width": 2}],
        _scene(4080, 3072),
    )
    assert (scene.elements[0].size, scene.elements[0].stroke) == (20, 2)


# --- pages, and the edit ops (FIGURE_TOOL_PLAN F1) ---------------------------


def _page(width: int = 1200, height: int = 900, pad: int = 0) -> Scene:
    return Scene(
        canvas_id="pg1",
        background=Background(kind="page", width=width, height=height, pad=pad, theme="dark"),
        v=SCENE_VERSION,
    )


def _flowing() -> Scene:
    return _page(width=900, height=0, pad=28)


def _skipped(report: Any) -> str:
    return " ".join(report.skipped)


def test_kinds_follow_the_background() -> None:
    assert (_page().kind, _flowing().kind, _scene().kind) == ("page", "page", "sketch")
    photo = Scene(canvas_id="p", background=Background(kind="attachment", width=4, height=3))
    assert photo.kind == "photo"
    assert _flowing().flowing and not _page().flowing


def test_v1_scene_reads_and_resaves_unchanged() -> None:
    # A stored v1 dict has no pad/theme; re-saving must not add them, or every old
    # figure's stored JSON would change under it.
    raw = {
        "v": 1,
        "canvas_id": "old",
        "background": {"kind": "attachment", "width": 400, "height": 300, "ref": "a1"},
        "elements": [
            {"id": "e1", "kind": "rect", "at": {"x": 0.1, "y": 0.1, "x2": 0.5, "y2": 0.5}}
        ],
        "next_seq": 2,
    }
    scene = Scene.from_dict(raw)
    assert scene.kind == "photo" and scene.v == 1
    assert scene.to_dict()["background"] == raw["background"]
    assert scene.summary() == "e1 rect(40,30 160x120)"


def test_page_round_trips_pad_and_theme() -> None:
    scene = Scene.from_dict(_page(pad=20).to_dict())
    assert (scene.background.pad, scene.background.theme, scene.v) == (20, "dark", 2)


def test_fixed_page_stores_css_pixels_of_the_content_box() -> None:
    # 1200x900 with pad 50 has a 1100x800 content box; positions are pixels of it.
    scene, report = apply_ops(
        _page(pad=50), [{"op": "html", "x": 100, "y": 50, "w": 400, "h": 200, "html": "<b>x</b>"}]
    )
    assert scene.frame_size == (1100, 800)
    assert scene.elements[0].at == {"x": 100.0, "y": 50.0, "x2": 500.0, "y2": 250.0}
    assert scene.summary() == "e1 html(100,50 400x200) [8 chars of html]"
    assert not report.notes


def test_fixed_page_clamps_to_the_content_box_and_says_so() -> None:
    scene, report = apply_ops(_page(pad=50), [{"op": "rect", "x": 1000, "y": 0, "w": 300, "h": 10}])
    assert scene.elements[0].at["x2"] == 1100.0
    assert "x+w=1300 is outside 0..1100" in report.notes[0]


def test_flowing_page_stacks_html_without_coordinates() -> None:
    scene, report = apply_ops(_flowing(), [{"op": "html", "html": "<h2>Plans</h2>"}])
    assert scene.elements[0].at == {}
    assert scene.summary() == "e1 html [14 chars of html]"
    assert report.applied == ["e1 html"]


@pytest.mark.parametrize(
    "op",
    [
        {"op": "html", "x": 0, "y": 0, "w": 10, "h": 10, "html": "<p>a</p>"},
        {"op": "html", "y": 40, "html": "<p>a</p>"},
        {"op": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
        {"op": "text", "x": 0, "y": 0, "text": "a"},
    ],
)
def test_flowing_page_refuses_placement_and_marks(op: dict[str, Any]) -> None:
    scene, report = apply_ops(_flowing(), [op])
    assert not scene.elements
    assert "give the page a height to place things" in _skipped(report)


@pytest.mark.parametrize("op", [{"op": "move", "dy": 10}, {"op": "resize", "w": 10}])
def test_flowing_page_refuses_move_and_resize(op: dict[str, Any]) -> None:
    scene, _ = apply_ops(_flowing(), [{"op": "html", "html": "<p>a</p>"}])
    _, report = apply_ops(scene, [{**op, "id": "e1"}])
    assert "give the page a height to place things" in _skipped(report)


def test_move_on_a_page_shifts_pixels() -> None:
    scene, _ = apply_ops(
        _page(), [{"op": "html", "x": 10, "y": 10, "w": 100, "h": 50, "html": "a"}]
    )
    scene, report = apply_ops(scene, [{"op": "move", "id": "e1", "dx": 30, "dy": -5}])
    assert scene.elements[0].at == {"x": 40.0, "y": 5.0, "x2": 140.0, "y2": 55.0}
    assert report.applied == ["moved e1"]


def test_resize_keeps_the_corner_and_clamps() -> None:
    scene, _ = _apply([{"op": "rect", "x": 100, "y": 50, "w": 400, "h": 200}])
    scene, report = apply_ops(scene, [{"op": "resize", "id": "e1", "w": 200}])
    assert scene.elements[0].at == {"x": 0.1, "y": 0.1, "x2": 0.3, "y2": 0.5}
    scene, report = apply_ops(scene, [{"op": "resize", "id": "e1", "h": 1000}])
    assert scene.elements[0].at["y2"] == 1.0
    assert "outside 0..500" in report.notes[0]


@pytest.mark.parametrize(
    ("op", "reason"),
    [
        ({"op": "resize", "id": "e2"}, "needs w and/or h"),
        ({"op": "resize", "id": "e2", "w": -4}, "must be positive"),
        ({"op": "resize", "id": "e1", "w": 10}, "has no size"),
    ],
)
def test_resize_refusals(op: dict[str, Any], reason: str) -> None:
    scene, _ = _apply(
        [
            {"op": "text", "x": 1, "y": 1, "text": "a"},
            {"op": "rect", "x": 1, "y": 1, "w": 5, "h": 5},
        ]
    )
    _, report = apply_ops(scene, [op])
    assert reason in _skipped(report)


def test_set_replaces_fields_and_keeps_id_and_position() -> None:
    scene, _ = _apply([{"op": "label_box", "x": 1, "y": 1, "w": 50, "h": 50, "text": "old"}])
    before = scene.elements[0]
    scene, report = apply_ops(
        scene,
        [{"op": "set", "id": "e1", "text": "new", "tone": "danger", "size": 40, "fill": True}],
    )
    after = scene.elements[0]
    assert (after.id, after.at, after.text, after.tone, after.size, after.fill) == (
        "e1",
        before.at,
        "new",
        "danger",
        40.0,
        True,
    )
    assert report.applied == ["set e1"]


def test_set_html_replaces_markup() -> None:
    scene, _ = apply_ops(_flowing(), [{"op": "html", "html": "<p>a</p>"}])
    scene, _ = apply_ops(scene, [{"op": "set", "id": "e1", "html": "<p>b</p>"}])
    assert scene.elements[0].html == "<p>b</p>"


@pytest.mark.parametrize(
    ("target", "fields", "reason"),
    [
        ("e1", {}, "set needs one of"),
        ("e1", {"tone": "plaid"}, "unknown tone"),
        ("e1", {"html": "<p>"}, "not an html component"),
        ("e2", {"text": "x"}, "a rect has no caption"),
        ("e2", {"size": 30}, "a rect has no text whose size"),
        ("e1", {"fill": True}, "a text has no box to fill"),
        ("e3", {"tone": "ok"}, "styles itself in its markup"),
        ("e3", {"html": "  "}, "delete the component instead"),
    ],
)
def test_set_refusals(target: str, fields: dict[str, Any], reason: str) -> None:
    scene, _ = _apply(
        [
            {"op": "text", "x": 1, "y": 1, "text": "a"},
            {"op": "rect", "x": 1, "y": 1, "w": 5, "h": 5},
            {"op": "html", "x": 1, "y": 1, "w": 5, "h": 5, "html": "<p>a</p>"},
        ]
    )
    _, report = apply_ops(scene, [{"op": "set", "id": target, **fields}])
    assert reason in _skipped(report)


def test_edit_replaces_exactly_once_and_keeps_image_refs_stored() -> None:
    markup = "<img src='jbrain-image:abc'><div id='stats' style='left:4%'>9</div>"
    scene, _ = apply_ops(_flowing(), [{"op": "html", "html": markup}])
    scene, report = apply_ops(
        scene, [{"op": "edit", "id": "e1", "find": "left:4%", "replace": "left:6%"}]
    )
    assert scene.elements[0].html == markup.replace("left:4%", "left:6%")
    assert "jbrain-image:abc" in scene.elements[0].html
    assert report.applied == ["edited e1"]


@pytest.mark.parametrize(
    ("op", "reason"),
    [
        ({"find": "<td>"}, "matched 2 times in e1"),
        ({"find": "<th>"}, "was not found in e1"),
        ({"find": ""}, "edit needs `find`"),
        ({"find": "<td>1</td>", "replace": 5}, "must be text"),
        ({"find": "<table><td>1</td><td>2</td></table>", "replace": ""}, "leave no markup"),
    ],
)
def test_edit_refusals(op: dict[str, Any], reason: str) -> None:
    scene, _ = apply_ops(
        _flowing(), [{"op": "html", "html": "<table><td>1</td><td>2</td></table>"}]
    )
    scene2, report = apply_ops(scene, [{"op": "edit", "id": "e1", **op}])
    assert reason in _skipped(report)
    assert scene2.elements == scene.elements


def test_edit_refuses_a_shape_mark() -> None:
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "a"}])
    _, report = apply_ops(scene, [{"op": "edit", "id": "e1", "find": "a", "replace": "b"}])
    assert "edit changes html markup" in _skipped(report)


def test_partial_application_survives_a_bad_edit() -> None:
    scene, _ = apply_ops(_flowing(), [{"op": "html", "html": "<p>a</p>"}])
    scene, report = apply_ops(
        scene,
        [
            {"op": "edit", "id": "e1", "find": "zzz", "replace": "q"},
            {"op": "html", "html": "<p>b</p>"},
        ],
    )
    assert report.applied == ["e2 html"]
    assert len(report.skipped) == 1


def test_photo_block_cap_holds_after_edit() -> None:
    scene, _ = _apply([{"op": "html", "x": 1, "y": 1, "w": 5, "h": 5, "html": "<p>a</p>"}])
    _, report = apply_ops(
        scene, [{"op": "edit", "id": "e1", "find": "a", "replace": "x" * MAX_HTML_CHARS}]
    )
    assert f"keep a block under {MAX_HTML_CHARS}" in _skipped(report)


def test_page_cap_is_the_whole_document_not_a_block() -> None:
    # A page block may exceed the photo per-block cap; the page total may not exceed the
    # sidecar's request cap.
    big = "<p>" + "x" * (MAX_HTML_CHARS * 2) + "</p>"
    scene, report = apply_ops(_flowing(), [{"op": "html", "html": big}])
    assert report.applied == ["e1 html"]
    half = "x" * (MAX_PAGE_MARKUP_BYTES // 2)
    scene, report = apply_ops(scene, [{"op": "html", "html": half}, {"op": "html", "html": half}])
    assert report.applied == ["e2 html"]
    assert "page's markup would be" in _skipped(report)
    _, report = apply_ops(scene, [{"op": "edit", "id": "e1", "find": "<p>", "replace": half}])
    assert "page's markup would be" in _skipped(report)


def test_page_cap_matches_the_sidecar_request_cap() -> None:
    assert MAX_PAGE_MARKUP_BYTES == MAX_MARKUP_BYTES


def test_summary_lists_inner_ids_once_in_order() -> None:
    markup = '<div id="title">a</div><span id=\'stats\'>b</span><i id="title"></i>'
    scene, _ = apply_ops(_flowing(), [{"op": "html", "html": markup}])
    assert scene.summary().endswith(f"[{len(markup)} chars of html; ids: title, stats]")
    assert inner_ids(markup) == ["title", "stats"]


def test_summary_caps_the_inner_id_list() -> None:
    markup = "".join(f'<b id="c{n}"></b>' for n in range(MAX_LISTED_IDS + 3))
    scene, _ = apply_ops(_flowing(), [{"op": "html", "html": markup}])
    assert scene.summary().endswith(f"c{MAX_LISTED_IDS - 1} +3 more]")


# --- marks_allowed=False: what an unqualified model may not do (§4) ----------


@pytest.mark.parametrize("kind", MARK_KINDS)
def test_marks_refused_when_not_allowed(kind: str) -> None:
    op = {"op": kind, "x": 1, "y": 1, "x2": 9, "y2": 9, "w": 5, "h": 5, "text": "a"}
    scene, report = apply_ops(_page(), [op], marks_allowed=False)
    assert not scene.elements
    assert "shape marks aren't available" in _skipped(report)


@pytest.mark.parametrize(
    "op",
    [
        {"op": "move", "dx": 5},
        {"op": "resize", "w": 5},
        {"op": "set", "tone": "ok"},
    ],
)
def test_existing_marks_frozen_when_not_allowed(op: dict[str, Any]) -> None:
    scene, _ = apply_ops(_page(), [{"op": "rect", "x": 1, "y": 1, "w": 5, "h": 5}])
    after, report = apply_ops(scene, [{**op, "id": "e1"}], marks_allowed=False)
    assert after.elements == scene.elements
    assert "shape marks aren't available" in _skipped(report)


def test_marks_can_still_be_deleted_and_html_used_when_not_allowed() -> None:
    scene, _ = apply_ops(
        _page(),
        [
            {"op": "rect", "x": 1, "y": 1, "w": 5, "h": 5},
            {"op": "html", "x": 1, "y": 1, "w": 50, "h": 50, "html": "<p>a</p>"},
        ],
    )
    scene, report = apply_ops(
        scene,
        [
            {"op": "delete", "id": "e1"},
            {"op": "move", "id": "e2", "dx": 5},
            {"op": "resize", "id": "e2", "w": 60},
            {"op": "set", "id": "e2", "html": "<p>b</p>"},
            {"op": "edit", "id": "e2", "find": "b", "replace": "c"},
            {"op": "html", "x": 0, "y": 0, "w": 9, "h": 9, "html": "<i>d</i>"},
        ],
        marks_allowed=False,
    )
    assert not report.skipped
    assert [e.id for e in scene.elements] == ["e2", "e3"]
    assert scene.elements[0].html == "<p>c</p>"


@pytest.mark.parametrize("name", ["move", "resize", "set", "edit"])
def test_edit_ops_need_a_known_id(name: str) -> None:
    scene, _ = _apply([{"op": "rect", "x": 1, "y": 1, "w": 5, "h": 5}])
    _, report = apply_ops(scene, [{"op": name}, {"op": name, "id": "e9"}])
    # The refusal names the ids that exist, so the retry can pick one (live, Jerv sent a
    # `resize` with `width` and no `id` twice in one figure).
    assert f"{name} needs `id`" in report.skipped[0] and "(e1)" in report.skipped[0]
    assert "no mark 'e9' on this canvas — marks are: e1" in report.skipped[1]


def test_set_refuses_blank_caption() -> None:
    scene, _ = _apply([{"op": "text", "x": 1, "y": 1, "text": "a"}])
    _, report = apply_ops(scene, [{"op": "set", "id": "e1", "text": "  "}])
    assert "needs non-empty text" in _skipped(report)


def test_inner_ids_skip_data_attributes_and_text() -> None:
    assert inner_ids('<p data-id="x" id="real">id = "t"</p>') == ["real"]


def test_fixed_page_clamps_y_to_the_content_box() -> None:
    scene, report = apply_ops(_page(pad=50), [{"op": "rect", "x": 0, "y": 700, "w": 10, "h": 300}])
    assert scene.elements[0].at["y2"] == 800.0
    assert "y+h=1000 is outside 0..800" in report.notes[0]


# --- moves clamp their delta, never a corner --------------------------------


def test_a_move_past_the_edge_stops_the_box_at_it_whole() -> None:
    # Clamping each corner squashed this 100px box to zero width, and a zero-width html
    # block then failed the whole figure's render.
    scene, _ = apply_ops(_scene(1024, 500), [{"op": "rect", "x": 900, "y": 10, "w": 100, "h": 50}])
    scene, report = apply_ops(scene, [{"op": "move", "id": "e1", "dx": 200}])
    at = scene.elements[0].at
    assert (at["x"] * 1024, at["x2"] * 1024) == pytest.approx((924, 1024))
    assert report.applied == ["moved e1"]
    assert "dx=200 would push e1 off the canvas — moved dx=24" in report.notes[0]


def test_a_move_past_the_top_of_a_page_keeps_the_size() -> None:
    scene, _ = apply_ops(
        _page(), [{"op": "html", "x": 10, "y": 30, "w": 100, "h": 50, "html": "a"}]
    )
    scene, report = apply_ops(scene, [{"op": "move", "id": "e1", "dx": -40, "dy": -100}])
    assert scene.elements[0].at == {"x": 0.0, "y": 0.0, "x2": 100.0, "y2": 50.0}
    assert len(report.notes) == 2


def test_resize_refuses_a_box_stuck_on_the_edge() -> None:
    # Only a scene saved before the delta clamp holds one; resizing it would still be empty.
    stuck = Scene(
        canvas_id="cv1",
        background=Background(kind="blank", width=1000, height=500),
        elements=(Element(id="e1", kind="rect", at={"x": 1.0, "y": 0.1, "x2": 1.0, "y2": 0.2}),),
        next_seq=2,
    )
    _, report = apply_ops(stuck, [{"op": "resize", "id": "e1", "w": 50}])
    assert "starts on the canvas edge (x=1000) — move it in" in _skipped(report)


# --- a label's y is its baseline ----------------------------------------------


def test_text_near_the_top_is_noted_as_lowered() -> None:
    _, report = _apply([{"op": "text", "x": 20, "y": 5, "text": "Title", "size": 40}])
    assert "y=5 is its text's baseline" in report.notes[0]
    assert "baseline at y=40" in report.notes[0]


def test_text_past_the_right_edge_is_noted() -> None:
    _, report = _apply(
        [{"op": "callout", "x": 900, "y": 100, "x2": 10, "y2": 10, "text": "a long label"}]
    )
    assert any("past the right edge at 1000" in n for n in report.notes)


def test_moving_text_up_into_the_edge_is_noted() -> None:
    scene, report = _apply([{"op": "text", "x": 20, "y": 200, "text": "a"}])
    assert report.notes == []
    _, report = apply_ops(scene, [{"op": "move", "id": "e1", "dy": -195}])
    assert any("is its text's baseline" in n for n in report.notes)


# --- an inner id is not a mark ------------------------------------------------


@pytest.mark.parametrize("name", ["move", "set", "edit", "delete"])
def test_an_inner_id_is_named_as_inside_its_component(name: str) -> None:
    scene, _ = apply_ops(
        _page(),
        [
            {"op": "rect", "x": 1, "y": 1, "w": 5, "h": 5},
            {"op": "html", "x": 0, "y": 0, "w": 9, "h": 9, "html": '<b id="weight">3</b>'},
        ],
    )
    _, report = apply_ops(scene, [{"op": name, "id": "weight", "dx": 1, "text": "x"}])
    reason = _skipped(report)
    assert "'weight' is an id inside e2's html, not a mark" in reason
    assert "edit" in reason and "on e2 with `find`" in reason


def test_an_edit_with_no_id_lands_on_the_one_component_holding_its_find() -> None:
    # Live (2026-12-23): six calls of edits with no `id`, each refused, then a full rebuild.
    scene, _ = apply_ops(
        _flowing(),
        [
            {"op": "html", "html": "<h1>Gifts</h1>"},
            {"op": "html", "html": "<img src='jbrain-image:old'><p>Photo: Toy Insider</p>"},
        ],
    )
    scene, report = apply_ops(
        scene,
        [
            {"op": "edit", "find": "jbrain-image:old", "replace": "jbrain-image:new", "text": ""},
            {"op": "edit", "find": "<", "replace": "["},
            {"op": "edit", "find": "h1", "replace": "h2"},
        ],
    )
    assert scene.elements[1].html == "<img src='jbrain-image:new'><p>Photo: Toy Insider</p>"
    assert report.applied == ["edited e2"]
    assert any("no `id` was sent; edited e2" in n for n in report.notes)
    # A find that more than one component holds still needs the id, and says what was sent.
    assert "edit needs `id`" in report.skipped[0]
    assert "This op carried: find, op, replace." in report.skipped[0]
    # e1 holds "h1" twice and nothing else does: still ambiguous, so still refused.
    assert "edit needs `id`" in report.skipped[1]


def test_an_edit_already_made_says_so_instead_of_not_found() -> None:
    scene, _ = apply_ops(_flowing(), [{"op": "html", "html": "<p>Photo: Toy Insider</p>"}])
    edit = {
        "op": "edit",
        "id": "e1",
        "find": "Photo:",
        "replace": "Styled scene after the photo by",
    }
    scene, _ = apply_ops(scene, [edit])
    _, report = apply_ops(scene, [edit])
    assert "made by an earlier call" in _skipped(report)
    # A short replacement already on the page proves nothing: the find was just wrong.
    _, report = apply_ops(
        scene, [{"op": "edit", "id": "e1", "find": "Toy Insder", "replace": "</p>"}]
    )
    assert "copy it exactly" in _skipped(report)


def test_an_html_op_with_no_markup_says_what_it_carried() -> None:
    _, report = apply_ops(_flowing(), [{"op": "html", "text": "hi"}])
    assert "This op carried: op, text." in _skipped(report)
