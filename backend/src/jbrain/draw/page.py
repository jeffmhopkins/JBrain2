"""A page figure as ONE HTML document for the htmlrender sidecar (FIGURE_TOOL_PLAN §2).

Pure — no DB, no network. The handler inlines `jbrain-image:` refs into the returned
document and sends it through `HtmlRenderClient.render` exactly as `render_html` sent
its markup, so a card made on a page renders like the card that tool made.

**Why each component sits in its own declarative shadow root.** Two components'
`<style>` rules and `id`s would otherwise collide, and a page figure is built from
components written in separate calls that never saw each other. The root opens with
the page's own box-sizing reset and `:host{display:block}`: without them a
`width:100%;padding:…` card measured wider than its box in real Chromium, and layout
drifted from what the same markup does in `render_html`. Inherited properties (the
theme's ink, the system font) still cross the boundary, so a component reads like the
page around it.

**Why marks are SVG and follow the theme.** On a page the server cannot know whether a
picture sits under a mark, so every mark gets the halo and label plate the compositor
only gives photo marks, and both follow the theme: a dark plate behind light ink on
`dark`, a light one behind dark ink on `light`. A mark therefore reads on a bare page
and over a photo placed in one. It is not meant to match a PyMuPDF mark pixel for pixel.
"""

from __future__ import annotations

import math
from html import escape

from jbrain.draw.scene import Element, Scene, text_width

_RESET = "<style>*,*::before,*::after{box-sizing:border-box}:host{display:block}</style>"

# The ink of each theme is the sidecar's own (`deploy/htmlrender/server.py` THEMES), so an
# `auto` mark is the same colour as the page's text. Tones are DESIGN.md's accent tokens,
# as on the compositor; `neutral` is the near-black there, and on a dark page a muted grey,
# because near-black on a dark plate is no mark at all.
_INK = {"dark": "#e6e7e9", "light": "#1a1b1e"}
_NEUTRAL = {"dark": "#a3a5ab", "light": "#212125"}
_TONES = {
    "danger": "#cf8a8f",
    "warn": "#c9a36a",
    "info": "#7fa7c9",
    "ok": "#8fbc9a",
    "accent": "#a493c9",
}
_HALO = {"dark": "#0f0f12", "light": "#ffffff"}
_PLATE = {"dark": "#17181b", "light": "#ffffff"}
_PLATE_OPACITY = 0.85
_HALO_EXTRA_PX = 2.0
_TINT_OPACITY = 0.18
_ARROW_HEAD_PX = 18.0
_ARROW_HEAD_ANGLE = math.radians(26)
_PLATE_PAD_PX = 6.0
_CALLOUT_GAP_PX = 4.0


def page_document(scene: Scene) -> str:
    """The page's body markup: components and marks in insertion order (z-order)."""
    if scene.flowing:
        # The scene refuses marks and positions here, so a flowing page is a stack of
        # components the sidecar measures, as it measures a `render_html` page.
        return "".join(_component(e.html, "") for e in scene.elements if e.kind == "html")
    width, height = scene.frame_size
    theme = scene.background.theme if scene.background.theme in _INK else "dark"
    parts = [
        _component(e.html, _placed(e)) if e.kind == "html" else _mark(e, width, height, theme)
        for e in scene.elements
    ]
    # The body is not positioned, and an absolute child of the body would sit in its
    # padding box; this wrapper is what makes `pad` inset the placed components.
    return (
        f'<div style="position:relative;width:{width}px;height:{height}px">'
        + "".join(parts)
        + "</div>"
    )


def _component(markup: str, style: str) -> str:
    styled = f' style="{style}"' if style else ""
    return f'<div{styled}><template shadowrootmode="open">{_RESET}{markup}</template></div>'


def _placed(element: Element) -> str:
    at = element.at
    left, top = _n(at.get("x", 0.0)), _n(at.get("y", 0.0))
    width = _n(at.get("x2", 0.0) - at.get("x", 0.0))
    height = _n(at.get("y2", 0.0) - at.get("y", 0.0))
    # Each host clips to its rect, as a photo block is cut to its rect today.
    return (
        f"position:absolute;left:{left}px;top:{top}px;width:{width}px;height:{height}px;"
        "overflow:hidden"
    )


def _mark(element: Element, width: int, height: int, theme: str) -> str:
    ink = _ink(element.tone, theme)
    at = element.at
    x, y = at.get("x", 0.0), at.get("y", 0.0)
    x2, y2 = at.get("x2", 0.0), at.get("y2", 0.0)
    stroke = element.stroke
    shapes: list[str] = []
    if element.kind in ("line", "arrow"):
        shapes += _stroked(
            f'<line x1="{_n(x)}" y1="{_n(y)}" x2="{_n(x2)}" y2="{_n(y2)}"', ink, stroke, theme
        )
        if element.kind == "arrow":
            shapes += _arrow_head(x, y, x2, y2, stroke, ink, theme)
    elif element.kind in ("rect", "label_box"):
        box = (
            f'<rect x="{_n(min(x, x2))}" y="{_n(min(y, y2))}" width="{_n(abs(x2 - x))}"'
            f' height="{_n(abs(y2 - y))}"'
        )
        tint = f' fill="{ink}" fill-opacity="{_TINT_OPACITY}"' if element.fill else ' fill="none"'
        shapes += _stroked(box + tint, ink, stroke, theme)
        if element.kind == "label_box":
            # Caption above the box, or inside its top edge when the box is at the very top
            # of the frame — a label drawn off the page is a silent failure.
            baseline = y - _PLATE_PAD_PX
            if baseline - element.size < 0:
                baseline = y + element.size + _PLATE_PAD_PX
            shapes += _label(x, baseline, element, ink, theme)
    elif element.kind == "callout":
        # `y` is the label's baseline; lowered to fit, as the fold told the model.
        y = max(y, element.size)
        anchor_x = x + _text_width(element) / 2
        anchor_y = y + _CALLOUT_GAP_PX if y2 > y else y - element.size - _CALLOUT_GAP_PX
        line = f'<line x1="{_n(anchor_x)}" y1="{_n(anchor_y)}" x2="{_n(x2)}" y2="{_n(y2)}"'
        shapes += _stroked(line, ink, stroke, theme)
        radius = max(4.0, stroke * 1.5)
        dot = f'<circle cx="{_n(x2)}" cy="{_n(y2)}" r="{_n(radius)}" fill="{ink}"'
        shapes += _stroked(dot, ink, stroke, theme)
        shapes += _label(x, y, element, ink, theme)
    elif element.kind == "text":
        shapes += _label(x, max(y, element.size), element, ink, theme)
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}"'
        ' style="position:absolute;left:0;top:0;overflow:visible"'
        ' xmlns="http://www.w3.org/2000/svg">' + "".join(shapes) + "</svg>"
    )


def _ink(tone: str, theme: str) -> str:
    if tone == "neutral":
        return _NEUTRAL[theme]
    return _TONES.get(tone, _INK[theme])


def _stroked(shape: str, ink: str, stroke: float, theme: str) -> list[str]:
    """The shape twice: a wider halo underneath, then the ink."""
    joins = ' stroke-linecap="round" stroke-linejoin="round"'
    halo = (
        f'{shape} stroke="{_HALO[theme]}" stroke-width="{_n(stroke + 2 * _HALO_EXTRA_PX)}"{joins}/>'
    )
    return [halo, f'{shape} stroke="{ink}" stroke-width="{_n(stroke)}"{joins}/>']


def _arrow_head(
    x1: float, y1: float, x2: float, y2: float, stroke: float, ink: str, theme: str
) -> list[str]:
    # Drawn here, not by the model: an arrowhead polygon is arithmetic a weak model gets
    # wrong and never notices.
    angle = math.atan2(y2 - y1, x2 - x1)
    size = max(_ARROW_HEAD_PX, stroke * 4)
    points = [
        (
            x2 - size * math.cos(angle - _ARROW_HEAD_ANGLE),
            y2 - size * math.sin(angle - _ARROW_HEAD_ANGLE),
        ),
        (x2, y2),
        (
            x2 - size * math.cos(angle + _ARROW_HEAD_ANGLE),
            y2 - size * math.sin(angle + _ARROW_HEAD_ANGLE),
        ),
    ]
    listed = " ".join(f"{_n(px)},{_n(py)}" for px, py in points)
    return _stroked(f'<polygon points="{listed}" fill="{ink}"', ink, stroke, theme)


def _label(x: float, baseline: float, element: Element, ink: str, theme: str) -> list[str]:
    if not element.text:
        return []
    size = element.size
    plate_w = _text_width(element) + 2 * _PLATE_PAD_PX
    plate = (
        f'<rect x="{_n(x - _PLATE_PAD_PX)}" y="{_n(baseline - size - _PLATE_PAD_PX * 0.5)}"'
        f' width="{_n(plate_w)}" height="{_n(size + _PLATE_PAD_PX)}"'
        f' rx="4" fill="{_PLATE[theme]}" fill-opacity="{_PLATE_OPACITY}"/>'
    )
    text = (
        f'<text x="{_n(x)}" y="{_n(baseline)}" font-size="{_n(size)}" fill="{ink}"'
        f' stroke="{_HALO[theme]}" stroke-width="{_n(_HALO_EXTRA_PX)}" paint-order="stroke"'
        f">{escape(element.text)}</text>"
    )
    return [plate, text]


def _text_width(element: Element) -> float:
    # An SVG text box can't be measured server-side; the scene's average advance is close
    # enough to size a plate behind a short label.
    return text_width(element.text, element.size)


def _n(value: float) -> str:
    """A coordinate as short as it can be written exactly enough: the document's size is
    what the page cap counts."""
    return f"{round(value, 1):g}"
