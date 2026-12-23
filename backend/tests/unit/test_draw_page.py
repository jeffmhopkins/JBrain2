"""`draw.page.page_document` (FIGURE_TOOL_PLAN F2): a page scene as one HTML document.

Pure: scenes are built through `apply_ops` exactly as the canvas handler builds them, and
the document is read back as markup. What must hold is that model text never becomes
markup in a mark, that each component is its own shadow root, and that marks land where
the scene says, in the theme's ink, inside the page's padded content box.
"""

from __future__ import annotations

import re

from jbrain.draw.page import _HALO, _INK, _NEUTRAL, _PLATE, _TONES, page_document
from jbrain.draw.scene import SCENE_VERSION, Background, Scene, apply_ops


def _page(ops: list[dict], *, height: int = 600, pad: int = 0, theme: str = "dark") -> Scene:
    background = Background(kind="page", width=900, height=height, pad=pad, theme=theme)
    scene, report = apply_ops(Scene(canvas_id="cv1", background=background, v=SCENE_VERSION), ops)
    assert not report.skipped, report.line(len(ops))
    return scene


def test_a_flowing_page_is_a_stack_of_shadow_roots() -> None:
    doc = page_document(
        _page([{"op": "html", "html": "<p>a</p>"}, {"op": "html", "html": "<p>b</p>"}], height=0)
    )
    assert doc.count('<template shadowrootmode="open">') == 2
    assert doc.index("<p>a</p>") < doc.index("<p>b</p>")
    assert "position:absolute" not in doc  # a flowing page is measured, not placed


def test_a_fixed_page_wraps_its_content_box_and_places_components() -> None:
    doc = page_document(
        _page([{"op": "html", "x": 10, "y": 20, "w": 300, "h": 100, "html": "<b>x</b>"}], pad=28)
    )
    # The wrapper is the content box (width and height less the gutter on both sides).
    assert doc.startswith('<div style="position:relative;width:844px;height:544px">')
    assert "left:10px;top:20px;width:300px;height:100px;overflow:hidden" in doc


def test_mark_text_is_escaped_never_markup() -> None:
    doc = page_document(
        _page([{"op": "text", "x": 50, "y": 50, "text": '<img src=x onerror="a">&'}])
    )
    assert "<img" not in doc
    assert "&lt;img src=x onerror=&quot;a&quot;&gt;&amp;" in doc


def test_marks_take_the_theme_ink_halo_and_plate() -> None:
    for theme in ("dark", "light"):
        doc = page_document(_page([{"op": "text", "x": 50, "y": 50, "text": "hi"}], theme=theme))
        assert f'fill="{_INK[theme]}"' in doc
        assert f'stroke="{_HALO[theme]}"' in doc and f'fill="{_PLATE[theme]}"' in doc


def test_tones_pick_their_colour_and_neutral_follows_the_theme() -> None:
    warn = page_document(_page([{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9, "tone": "warn"}]))
    assert f'stroke="{_TONES["warn"]}"' in warn
    neutral = page_document(
        _page([{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9, "tone": "neutral"}], theme="light")
    )
    assert f'stroke="{_NEUTRAL["light"]}"' in neutral


def test_every_mark_is_drawn_twice_halo_under_ink() -> None:
    doc = page_document(_page([{"op": "line", "x": 10, "y": 10, "x2": 200, "y2": 10}]))
    lines = re.findall(r"<line [^>]*>", doc)
    assert len(lines) == 2 and _HALO["dark"] in lines[0]


def test_an_arrow_gets_a_head_at_its_end() -> None:
    doc = page_document(_page([{"op": "arrow", "x": 10, "y": 100, "x2": 210, "y2": 100}]))
    points = re.search(r'<polygon points="([^"]+)"', doc)
    assert points is not None and "210,100" in points.group(1).split()


def test_a_filled_rect_is_tinted_and_an_empty_one_is_not() -> None:
    filled = page_document(_page([{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9, "fill": True}]))
    empty = page_document(_page([{"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9}]))
    assert "fill-opacity" in filled.split("<text")[0] and 'fill="none"' in empty


def test_a_label_box_at_the_top_puts_its_label_inside() -> None:
    top = page_document(
        _page([{"op": "label_box", "x": 100, "y": 0, "w": 200, "h": 80, "text": "A"}])
    )
    lower = page_document(
        _page([{"op": "label_box", "x": 100, "y": 200, "w": 200, "h": 80, "text": "A"}])
    )
    y_top = float(re.search(r'<text x="[^"]+" y="([^"]+)"', top).group(1))  # type: ignore[union-attr]
    y_low = float(re.search(r'<text x="[^"]+" y="([^"]+)"', lower).group(1))  # type: ignore[union-attr]
    assert y_top > 0  # inside the box, not off the page
    assert y_low < 200  # above the box


def test_a_callout_joins_its_label_to_its_point() -> None:
    doc = page_document(
        _page([{"op": "callout", "x": 50, "y": 50, "x2": 300, "y2": 300, "text": "here"}])
    )
    assert '<circle cx="300" cy="300"' in doc and ">here</text>" in doc


def test_components_and_marks_keep_insertion_order() -> None:
    doc = page_document(
        _page(
            [
                {"op": "html", "x": 0, "y": 0, "w": 100, "h": 100, "html": "<i>under</i>"},
                {"op": "rect", "x": 1, "y": 1, "w": 9, "h": 9},
            ]
        )
    )
    assert doc.index("<i>under</i>") < doc.index("<svg")


def test_a_label_above_its_own_height_is_lowered_onto_the_page() -> None:
    # `y` is the baseline, so at y=5 a 40px title sat above the page; the fold says so.
    doc = page_document(_page([{"op": "text", "x": 20, "y": 5, "text": "Title", "size": 40}]))
    assert float(re.search(r'<text x="[^"]+" y="([^"]+)"', doc).group(1)) == 40  # type: ignore[union-attr]
