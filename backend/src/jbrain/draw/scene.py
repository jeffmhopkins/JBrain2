"""The canvas scene: a retained, id-addressed element list and the op fold over it.

Pure — no DB, no LLM, no network, no rendering (docs/plans/AGENT_CANVAS_PLAN.md §4).

**Why retained rather than a mutable bitmap.** Editing by id is what makes "move that
box left" a one-op edit instead of a redraw. That is not a preference: instruction-
based editing where the model regenerates geometry as text measurably drifts — on the
published SVG-edit benchmarks most models score WORSE than not editing at all. A
`{"op": "move", "id": "e4", "dx": -40}` never asks the model to re-derive a coordinate
it already got right.

**Why the model speaks pixels and this stores fractions.** Models reason better about
"x=610 on a 1024-wide canvas" than about 0.5957, and the sidecar states the canvas
size, so ops arrive in pixels. Fractions are what get *stored*, because they survive a
background swap and a re-render at another DPI, and because they are one division away
from the model's own grounding output. Text size stays in pixels: unlike a position, a
28px label does not want to follow a background swap.

**Why ops are one flat shape with no `enum`.** gpt-oss's harmony path (llama.cpp
`--jinja`) builds a GBNF grammar over the tool union, and an `enum` on a property of a
many-optional-property object deterministically segfaults the upstream — bisected and
documented at `agent/tools/analyze_stream.tool`. So the op vocabulary lives in the
field description and is validated here instead of in the schema.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

# Semantic tones, never colors. `DESIGN.md` binds components to `tone`/`kind` enums
# and explicitly forbids model-authored color or hex; the renderer owns the mapping.
# "auto" means "high contrast against whatever is underneath", resolved at render.
TONES = ("auto", "danger", "warn", "info", "ok", "accent", "neutral")

# The op vocabulary. Deliberately high-level: `callout` and `label_box` are composites
# that would each be four primitives, and they are the two that do the actual work of
# annotating a photo. The model never computes a leader line or an arrowhead polygon.
DRAW_OPS = ("text", "line", "arrow", "rect", "callout", "label_box", "html")
EDIT_OPS = ("delete", "move", "clear", "set", "resize", "edit")
ALL_OPS = (*DRAW_OPS, *EDIT_OPS)
# The shape marks: everything an `html` component is not. A model with an unmeasured
# grounding base may not draw or reposition these (FIGURE_TOOL_PLAN §4), because a box
# it places over a photo inside a page is a claim about the photo it cannot back.
MARK_KINDS = tuple(kind for kind in DRAW_OPS if kind != "html")
BOX_KINDS = ("rect", "label_box", "html")
# Which marks carry a caption `set` can change; each also requires one when drawn.
TEXT_KINDS = ("text", "label_box", "callout")
# What the renderer actually reads `fill` on: a set that draws nothing is a silent lie.
FILL_KINDS = ("rect", "label_box")
SET_FIELDS = ("html", "text", "tone", "size", "fill")

# `html` places a browser-rendered block at a rect (AGENT_CANVAS_PLAN §3b). It exists
# because the shape ops are worst at exactly what HTML is best at — wrapped multi-line
# text, lists, small tables, styled labels — and because HTML is a language the model
# is genuinely fluent in, where this op vocabulary is one it meets for the first time
# in the sidecar. It stays an OP rather than a separate tool so the surface doesn't
# grow, and so a rendered block is still an element: movable and deletable by id like
# any other mark, because the OP owns the rect while the markup only fills it.
MAX_HTML_CHARS = 8000
# A page renders as ONE document, so its cap is the whole page's markup, and it is the
# sidecar's own request cap (`htmlrender.MAX_MARKUP_BYTES`, pinned equal by a test) rather
# than a per-block one: a page is `render_html`'s job, and that tool never capped a block.
MAX_PAGE_MARKUP_BYTES = 512_000

# Scenes written since pages exist. A stored `v: 1` scene has no page kind and reads as
# the photo or sketch it always was.
SCENE_VERSION = 2
FLOWING_REFUSAL = "give the page a height to place things"
MARKS_REFUSAL = (
    "shape marks aren't available with this model — put the label or box in an html"
    " component instead"
)

# Defaults tuned for legibility at phone scale over a photograph, not for subtlety.
# These are the FLOOR, for a ~1024px sheet; `_scaled_default` grows them with the
# canvas, because a canvas is often a 4080px phone photo and an absolute 3px stroke on
# one of those renders as a hairline — observed live on the first real annotation, where
# the boxes were correct but nearly invisible. Proportions, not absolutes.
DEFAULT_TEXT_PX = 28.0
DEFAULT_STROKE_PX = 3.0
# Fractions of the canvas's LONG edge. 1.2% ≈ 49px of text and 0.25% ≈ 10px of stroke on
# a 4080px photo; both are no-ops at 1024px, so a blank sheet is byte-identical.
TEXT_FRACTION = 0.012
STROKE_FRACTION = 0.0025
MIN_TEXT_PX = 8.0
MAX_TEXT_PX = 200.0
MIN_STROKE_PX = 1.0
MAX_STROKE_PX = 40.0

MAX_ELEMENTS = 200  # a figure, not a raster; past this the model is thrashing
MAX_TEXT_CHARS = 240  # a label, not a paragraph


class SceneError(ValueError):
    """The scene itself is unusable (bad persisted JSON, impossible canvas)."""


@dataclass(frozen=True, slots=True)
class Background:
    """What the elements are drawn on top of.

    `ref` is the attachment/image id for a photo-backed canvas and None otherwise.
    `width`/`height` are the EXIF-corrected pixel dimensions of that source — the
    coordinate frame everything else is a fraction of.

    A `page` is the CSS page an HTML document renders into: `height` 0 is a flowing page
    the renderer measures, and `pad`/`theme` are the page's gutter and ground. `blank` is
    the legacy sketch: still read and edited, never opened anew."""

    kind: str  # "page" | "attachment" | "image" | "blank"
    width: int
    height: int
    ref: str | None = None
    pad: int = 0
    theme: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "width": self.width,
            "height": self.height,
            "ref": self.ref,
        }
        if self.kind == "page":
            # Only pages carry these, so a re-saved v1 scene stays byte-identical.
            out.update(pad=self.pad, theme=self.theme)
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Background:
        try:
            return cls(
                kind=str(raw["kind"]),
                width=int(raw["width"]),
                height=int(raw["height"]),
                ref=raw.get("ref"),
                pad=int(raw.get("pad", 0)),
                theme=str(raw.get("theme", "")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SceneError(f"unreadable canvas background: {exc}") from exc


@dataclass(frozen=True, slots=True)
class Element:
    """One mark. `at` holds coordinates whose keys depend on `kind`: 0..1 fractions on a
    photo or sketch, CSS pixels of the content box on a fixed page, and nothing at all on
    a flowing page, where components stack in insertion order.

    `origin` records where the coordinate came from — "vlm" when the model guessed it,
    "ocr"/"detector" when a deterministic detector supplied it, "owner" when it was
    stated. When a box lands wrong, that is the first thing anyone wants to know."""

    id: str
    kind: str
    at: dict[str, float]
    text: str = ""
    tone: str = "auto"
    size: float = DEFAULT_TEXT_PX
    stroke: float = DEFAULT_STROKE_PX
    fill: bool = False
    origin: str = "vlm"
    # Model-authored markup, for `html` elements only. Persisted verbatim: it is the
    # source the block re-renders from, so a canvas reopened next turn is still
    # editable rather than frozen as pixels.
    html: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "at": dict(self.at),
            "text": self.text,
            "tone": self.tone,
            "size": self.size,
            "stroke": self.stroke,
            "fill": self.fill,
            "origin": self.origin,
            "html": self.html,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Element:
        try:
            return cls(
                id=str(raw["id"]),
                kind=str(raw["kind"]),
                at={str(k): float(v) for k, v in dict(raw["at"]).items()},
                text=str(raw.get("text", "")),
                tone=str(raw.get("tone", "auto")),
                size=float(raw.get("size", DEFAULT_TEXT_PX)),
                stroke=float(raw.get("stroke", DEFAULT_STROKE_PX)),
                fill=bool(raw.get("fill", False)),
                origin=str(raw.get("origin", "vlm")),
                html=str(raw.get("html", "")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SceneError(f"unreadable canvas element: {exc}") from exc


@dataclass(frozen=True, slots=True)
class Scene:
    """A canvas: background + ordered elements. Rendered whole, every time."""

    canvas_id: str
    background: Background
    elements: tuple[Element, ...] = ()
    next_seq: int = 1
    v: int = 1

    @property
    def width(self) -> int:
        return self.background.width

    @property
    def height(self) -> int:
        return self.background.height

    @property
    def kind(self) -> str:
        """page, photo or sketch: what decides the render path and the coordinate frame."""
        if self.background.kind == "page":
            return "page"
        return "sketch" if self.background.kind == "blank" else "photo"

    @property
    def flowing(self) -> bool:
        return self.kind == "page" and self.background.height <= 0

    @property
    def frame_size(self) -> tuple[int, int]:
        """The extent coordinates are given in. On a page that is the content box inside
        `pad`, because the renderer places components in a wrapper of exactly that size;
        a flowing page has no vertical extent."""
        if self.kind != "page":
            return self.width, self.height
        pad = max(0, self.background.pad)
        height = 0 if self.flowing else max(1, self.height - 2 * pad)
        return max(1, self.width - 2 * pad), height

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": self.v,
            "canvas_id": self.canvas_id,
            "background": self.background.to_dict(),
            "elements": [e.to_dict() for e in self.elements],
            "next_seq": self.next_seq,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Scene:
        try:
            return cls(
                v=int(raw.get("v", 1)),
                canvas_id=str(raw["canvas_id"]),
                background=Background.from_dict(dict(raw["background"])),
                elements=tuple(Element.from_dict(dict(e)) for e in raw.get("elements", [])),
                next_seq=int(raw.get("next_seq", 1)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SceneError(f"unreadable canvas scene: {exc}") from exc

    def summary(self) -> str:
        """One compact line per mark, for the tool result.

        The full list rides every response because it is short and because it is what
        makes editing-by-id usable without spending a round trip on a `list` op."""
        if not self.elements:
            return "no marks yet"
        frame = _frame(self)
        return " ".join(_describe(e, frame) for e in self.elements)


@dataclass(slots=True)
class OpReport:
    """What the fold did. Partial application is deliberate: a 20-op figure with one
    typo must not lose the other 19 on a model running ~7 t/s, and because the scene
    is addressable the model just re-sends the one op."""

    applied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def line(self, total: int) -> str:
        parts = [f"applied {len(self.applied)} of {total}"]
        if self.applied:
            parts[0] += " → " + ", ".join(self.applied)
        return "\n".join([*parts, *self.skipped, *self.notes])


def apply_ops(
    scene: Scene, ops: list[dict[str, Any]], *, marks_allowed: bool = True
) -> tuple[Scene, OpReport]:
    """Fold a batch of flat ops onto `scene`, returning the new scene and a report.

    Never raises for a bad op — a malformed one is skipped with an actionable reason
    and the rest still apply. Out-of-range coordinates are CLAMPED rather than
    rejected: a box a few percent off the edge is a good box with a bad edge, and
    trimming it is what the owner wants.

    `marks_allowed=False` refuses, per op, drawing a shape mark and moving, resizing or
    setting one already there; deleting one still works, so a model switched mid-chat can
    clean up after the model before it."""
    report = OpReport()
    elements = list(scene.elements)
    next_seq = scene.next_seq
    frame = _frame(scene)
    for index, raw in enumerate(ops, start=1):
        if not isinstance(raw, dict):
            report.skipped.append(
                f"op {index} skipped: expected an object, got {type(raw).__name__}"
            )
            continue
        name = str(raw.get("op", "")).strip().lower()
        if name not in ALL_OPS:
            report.skipped.append(
                f"op {index} skipped: unknown op {name!r} — use one of {', '.join(ALL_OPS)}"
            )
            continue
        try:
            if name == "clear":
                elements = []
                report.applied.append("clear")
            elif name == "delete":
                elements, note = _delete(elements, raw)
                report.applied.append(note)
            elif name in ("move", "resize", "set", "edit"):
                notes: list[str] = []
                elements, note = _edit_one(elements, name, raw, frame, marks_allowed, notes)
                report.applied.append(note)
                report.notes.extend(f"op {index}: {n}" for n in notes)
            else:
                if len(elements) >= MAX_ELEMENTS:
                    report.skipped.append(
                        f"op {index} skipped: canvas already holds {MAX_ELEMENTS} marks — "
                        f"delete some or clear before adding more"
                    )
                    continue
                if name != "html" and not marks_allowed:
                    raise _OpRejected(MARKS_REFUSAL)
                if frame.flowing and (name != "html" or _has_placement(raw)):
                    raise _OpRejected(FLOWING_REFUSAL)
                element, notes = _build(f"e{next_seq}", name, raw, frame)
                if element.html:
                    _check_cap(frame, elements, element)
                elements.append(element)
                next_seq += 1
                report.applied.append(f"{element.id} {name}")
                report.notes.extend(f"op {index}: {n}" for n in notes)
        except _OpRejected as exc:
            report.skipped.append(f"op {index} ({name}) skipped: {exc}")
    return replace(scene, elements=tuple(elements), next_seq=next_seq), report


class _OpRejected(ValueError):
    """This one op can't be applied; the rest of the batch still can."""


@dataclass(frozen=True, slots=True)
class _Frame:
    """The coordinate frame ops are folded in: its extent in the model's pixels, and
    whether positions are STORED as fractions (photo, sketch) or as those pixels (page)."""

    width: int
    height: int
    fractional: bool
    flowing: bool
    page: bool

    def store(self, value_px: float, extent: int) -> float:
        clamped = min(float(extent), max(0.0, value_px))
        return clamped / extent if self.fractional else clamped

    def shift(self, value: float, delta_px: float, extent: int) -> float:
        if self.fractional:
            return _clamp01(value + delta_px / extent)
        return min(float(extent), max(0.0, value + delta_px))

    def to_px(self, value: float, extent: int) -> float:
        return value * extent if self.fractional else value


def _frame(scene: Scene) -> _Frame:
    width, height = scene.frame_size
    page = scene.kind == "page"
    return _Frame(width, height, fractional=not page, flowing=scene.flowing, page=page)


def _has_placement(raw: dict[str, Any]) -> bool:
    return any(raw.get(key) is not None for key in ("x", "y", "w", "h"))


def _markup_size(html: str) -> int:
    return len(html.encode("utf-8"))


def _check_cap(frame: _Frame, elements: list[Element], candidate: Element) -> None:
    """The figure kind's markup cap, checked on what WOULD be stored: a photo or sketch
    caps each block, a page its whole document. `candidate` replaces the element with
    its id when there is one."""
    if not frame.page:
        if len(candidate.html) > MAX_HTML_CHARS:
            raise _OpRejected(
                f"that html is {len(candidate.html)} chars — keep a block under {MAX_HTML_CHARS}"
            )
        return
    total = _markup_size(candidate.html) + sum(
        _markup_size(e.html) for e in elements if e.id != candidate.id
    )
    if total > MAX_PAGE_MARKUP_BYTES:
        raise _OpRejected(
            f"the page's markup would be {total} bytes — keep it under {MAX_PAGE_MARKUP_BYTES}"
        )


def _edit_one(
    elements: list[Element],
    name: str,
    raw: dict[str, Any],
    frame: _Frame,
    marks_allowed: bool,
    notes: list[str],
) -> tuple[list[Element], str]:
    """`move`, `resize`, `set` and `edit`: each rewrites exactly one element by id."""
    target = str(raw.get("id", "")).strip()
    if not target and name == "edit" and (found := _holder_of_find(elements, raw)):
        # Live, jerv left `id` off every edit of a batch, read "edit needs `id`" six calls
        # running, and rebuilt the figure believing it had sent one (owner 2026-12-23). An
        # edit's `find` already names its component when exactly one holds it exactly once.
        target = found
        notes.append(
            f"no `id` was sent; edited {found}, the one component whose markup holds `find`"
        )
    if not target:
        known = ", ".join(e.id for e in elements) or "none"
        raise _OpRejected(
            f"{name} needs `id`: one of this figure's elements ({known}). {_keys_sent(raw)}"
        )
    index = next((i for i, e in enumerate(elements) if e.id == target), None)
    if index is None:
        raise _OpRejected(_missing(elements, target, name))
    element = elements[index]
    if element.kind != "html" and not marks_allowed:
        raise _OpRejected(MARKS_REFUSAL)
    if name in ("move", "resize") and frame.flowing:
        raise _OpRejected(FLOWING_REFUSAL)
    if name == "move":
        updated = _move(element, raw, frame, notes)
    elif name == "resize":
        updated = _resize(element, raw, frame, notes)
    elif name == "set":
        updated = _set(element, raw)
    else:
        updated = _edit(element, raw)
    notes.extend(_text_fit(updated, frame))
    if updated.html != element.html:
        _check_cap(frame, elements, updated)
    out = list(elements)
    out[index] = updated
    verb = {"move": "moved", "resize": "resized", "set": "set", "edit": "edited"}[name]
    return out, f"{verb} {target}"


def _holder_of_find(elements: list[Element], raw: dict[str, Any]) -> str | None:
    find = raw.get("find")
    if not isinstance(find, str) or not find:
        return None
    holders = [(e.id, e.html.count(find)) for e in elements if e.kind == "html" and find in e.html]
    # Any second holder, even one holding it twice, makes the aim a guess: refuse it.
    return holders[0][0] if len(holders) == 1 and holders[0][1] == 1 else None


def _keys_sent(raw: dict[str, Any]) -> str:
    """What the op carried, said back: a model sure it sent a field reads its own list."""
    keys = ", ".join(sorted(k for k, v in raw.items() if v not in (None, ""))) or "none"
    return f"This op carried: {keys}."


def _delete(elements: list[Element], raw: dict[str, Any]) -> tuple[list[Element], str]:
    target = str(raw.get("id", "")).strip()
    if not target:
        known = ", ".join(e.id for e in elements) or "none"
        raise _OpRejected(
            f"delete needs `id`: one of this figure's elements ({known}). {_keys_sent(raw)}"
        )
    kept = [e for e in elements if e.id != target]
    if len(kept) == len(elements):
        raise _OpRejected(_missing(elements, target, "delete"))
    return kept, f"deleted {target}"


def _missing(elements: list[Element], target: str, name: str) -> str:
    """Why `target` names no mark. The summary lists a component's inner ids beside its
    own, so a model aiming at one of those (`weight` under e2) is told where it lives
    rather than handed a list that seems not to contain what it just read."""
    owner = next((e for e in elements if e.kind == "html" and target in inner_ids(e.html)), None)
    if owner is not None:
        fix = "edit" if name != "delete" else "edit (replace it with nothing)"
        return (
            f"{target!r} is an id inside {owner.id}'s html, not a mark — use op {fix} on"
            f' {owner.id} with `find` copied from the markup around id="{target}"'
        )
    known = ", ".join(e.id for e in elements) or "none"
    return f"no mark {target!r} on this canvas — marks are: {known}"


def _move(element: Element, raw: dict[str, Any], frame: _Frame, notes: list[str]) -> Element:
    """Shift every coordinate by one delta per axis. The DELTA is clamped, not each
    corner: clamping corners separately squashed a box pushed past the edge to zero
    width, which then broke the whole render."""
    dx, dy = _number(raw, "dx", 0.0), _number(raw, "dy", 0.0)
    if dx == 0.0 and dy == 0.0:
        raise _OpRejected("move needs a non-zero dx and/or dy, in pixels")
    at = dict(element.at)
    for axis, delta, extent in (("x", dx, frame.width), ("y", dy, frame.height)):
        keys = [key for key in at if key.startswith(axis)]
        if not keys or delta == 0.0:
            continue
        pixels = [frame.to_px(at[key], extent) for key in keys]
        allowed = min(max(delta, -min(pixels)), extent - max(pixels))
        if allowed != delta:
            notes.append(
                f"d{axis}={delta:g} would push {element.id} off the canvas — moved"
                f" d{axis}={allowed:g}, to the edge"
            )
        for key in keys:
            at[key] = frame.shift(at[key], allowed, extent)
    return replace(element, at=at)


def _resize(element: Element, raw: dict[str, Any], frame: _Frame, notes: list[str]) -> Element:
    """New `w`/`h` from the box's own top-left corner, which stays put."""
    if element.kind not in BOX_KINDS:
        raise _OpRejected(
            f"{element.id} is a {element.kind}, which has no size — resize works on"
            f" {', '.join(BOX_KINDS)}"
        )
    if raw.get("w") is None and raw.get("h") is None:
        raise _OpRejected("resize needs w and/or h, in pixels")
    at = dict(element.at)
    for size_key, start_key, end_key, extent in (
        ("w", "x", "x2", frame.width),
        ("h", "y", "y2", frame.height),
    ):
        if raw.get(size_key) is None:
            continue
        size = _number(raw, size_key, 0.0)
        if size <= 0:
            raise _OpRejected(f"{size_key} must be positive, got {size:g}")
        start_px = frame.to_px(at[start_key], extent)
        if start_px >= extent:
            # Only a scene saved before moves clamped their delta can hold such a box.
            raise _OpRejected(
                f"{element.id} starts on the canvas edge ({start_key}={start_px:g}) — move it"
                " in before resizing"
            )
        end_px = start_px + size
        if end_px > extent:
            notes.append(
                f"{start_key}+{size_key}={end_px:g} is outside 0..{extent} — clamped to the"
                " canvas edge"
            )
        at[end_key] = frame.store(end_px, extent)
    return replace(element, at=at)


def _set(element: Element, raw: dict[str, Any]) -> Element:
    """Replace named fields in place, keeping the id and the position."""
    given = [key for key in SET_FIELDS if raw.get(key) is not None]
    if not given:
        raise _OpRejected(f"set needs one of {', '.join(SET_FIELDS)} alongside the id")
    if element.kind == "html":
        if given != ["html"]:
            raise _OpRejected(
                "an html component styles itself in its markup — set its html, or edit part of it"
            )
        markup = str(raw.get("html") or "").strip()
        if not markup:
            raise _OpRejected("set html needs the new markup — delete the component instead")
        return replace(element, html=markup)
    if "html" in given:
        raise _OpRejected(f"{element.id} is a {element.kind}, not an html component")
    changes: dict[str, Any] = {}
    if "text" in given:
        if element.kind not in TEXT_KINDS:
            raise _OpRejected(f"a {element.kind} has no caption to set")
        text = _text(raw)
        if not text:
            raise _OpRejected(f"a {element.kind} needs non-empty text")
        changes["text"] = text
    if "tone" in given:
        tone = str(raw.get("tone") or "").strip().lower()
        if tone not in TONES:
            raise _OpRejected(f"unknown tone {tone!r} — tones are {', '.join(TONES)}")
        changes["tone"] = tone
    if "size" in given:
        if element.kind not in TEXT_KINDS:
            raise _OpRejected(f"a {element.kind} has no text whose size to set")
        changes["size"] = _bounded(_number(raw, "size", element.size), MIN_TEXT_PX, MAX_TEXT_PX)
    if "fill" in given:
        if element.kind not in FILL_KINDS:
            raise _OpRejected(f"a {element.kind} has no box to fill")
        changes["fill"] = bool(raw.get("fill"))
    return replace(element, **changes)


def _edit(element: Element, raw: dict[str, Any]) -> Element:
    """Exact find-and-replace in one html component's STORED markup — where pictures are
    still `jbrain-image:` refs, so the inliner and its RLS lookup run at render as for any
    other markup. Exactly once, so a nudge can't silently land on the wrong twin."""
    if element.kind != "html":
        raise _OpRejected(f"edit changes html markup, and {element.id} is a {element.kind}")
    find = raw.get("find")
    if not isinstance(find, str) or not find:
        raise _OpRejected("edit needs `find`: exact text from the component's markup")
    replacement = raw.get("replace", "")
    if not isinstance(replacement, str):
        raise _OpRejected("edit's `replace` must be text")
    count = element.html.count(find)
    if count != 1:
        raise _OpRejected(
            f"`find` matched {count} times in {element.id} — it must match exactly once;"
            " quote more of the surrounding markup"
            if count
            else _not_found(element, find, replacement)
        )
    markup = element.html.replace(find, replacement).strip()
    if not markup:
        raise _OpRejected("that edit would leave no markup — delete the component instead")
    return replace(element, html=markup)


_TELLING_CHARS = 24


def _not_found(element: Element, find: str, replacement: str) -> str:
    # Live, an edit that landed was sent twice more and refused as "not found", read as a
    # typo, when the markup already said what it asked for.
    # Only a replacement long enough to be telling: a "</b>" or a colour is on most pages.
    if len(replacement) >= _TELLING_CHARS and replacement in element.html:
        return (
            f"`find` is no longer in {element.id}'s markup, which already holds `replace`:"
            " this change was made by an earlier call, so there is nothing to do"
        )
    return f"`find` was not found in {element.id}'s markup — copy it exactly"


def _build(
    element_id: str, kind: str, raw: dict[str, Any], frame: _Frame
) -> tuple[Element, list[str]]:
    notes: list[str] = []
    text = _text(raw)
    html = ""
    tone = str(raw.get("tone", "auto")).strip().lower() or "auto"
    if tone not in TONES:
        notes.append(f"unknown tone {tone!r} — using auto (tones: {', '.join(TONES)})")
        tone = "auto"
    long_edge = max(frame.width, frame.height)
    size = _bounded(
        _number(raw, "size", _scaled_default(DEFAULT_TEXT_PX, TEXT_FRACTION, long_edge)),
        MIN_TEXT_PX,
        MAX_TEXT_PX,
    )
    stroke = _bounded(
        _number(raw, "width", _scaled_default(DEFAULT_STROKE_PX, STROKE_FRACTION, long_edge)),
        MIN_STROKE_PX,
        MAX_STROKE_PX,
    )

    if kind == "text":
        if not text:
            raise _OpRejected("text needs `text` to draw")
        at = _point(raw, "x", "y", frame, notes)
    elif kind in ("line", "arrow"):
        at = {**_point(raw, "x", "y", frame, notes)}
        at.update(_point(raw, "x2", "y2", frame, notes, suffix="2"))
        if at["x"] == at["x2"] and at["y"] == at["y2"]:
            raise _OpRejected(f"{kind} start and end are the same point — nothing to draw")
    elif kind == "rect":
        at = _box(raw, frame, notes)
    elif kind == "label_box":
        if not text:
            raise _OpRejected("label_box needs `text` for its caption")
        at = _box(raw, frame, notes)
    elif kind == "callout":
        if not text:
            raise _OpRejected("callout needs `text` — it is a labeled pointer")
        at = {**_point(raw, "x", "y", frame, notes)}
        at.update(_point(raw, "x2", "y2", frame, notes, suffix="2"))
    elif kind == "html":
        markup = str(raw.get("html", "") or "").strip()
        if not markup:
            raise _OpRejected(
                f"html needs `html` — the markup to render in the box. {_keys_sent(raw)}"
            )
        html = markup
        # A flowing page stacks components in order, so they carry no position.
        at = {} if frame.flowing else _box(raw, frame, notes)
    else:  # pragma: no cover - ALL_OPS is the gate above
        raise _OpRejected(f"unhandled op {kind!r}")
    element = Element(
        id=element_id,
        kind=kind,
        at=at,
        text=text,
        tone=tone,
        size=size,
        stroke=stroke,
        fill=bool(raw.get("fill", False)),
        origin=str(raw.get("origin", "vlm")),
        html=html,
    )
    notes.extend(_text_fit(element, frame))
    return element, notes


def _text_fit(element: Element, frame: _Frame) -> list[str]:
    """What a free label's placement will do to it. `y` of `text` and `callout` is the
    text's BASELINE (label_box places its own caption), so a label near the top would sit
    above the frame; the renderers lower it to fit, and this says so. Running off the
    right edge is only reported: there is no right place to move it to."""
    if element.kind not in ("text", "callout") or not element.at or not element.text:
        return []
    out: list[str] = []
    x = frame.to_px(element.at["x"], frame.width)
    y = frame.to_px(element.at["y"], frame.height)
    if y < element.size:
        out.append(
            f"{element.id}'s y={y:g} is its text's baseline, and {element.size:g}px text"
            f" would sit above the top edge — drawn with its baseline at y={element.size:g}"
        )
    width = text_width(element.text, element.size)
    if x + width > frame.width:
        out.append(
            f"{element.id}'s text runs about {width:.0f}px from x={x:g}, past the right edge"
            f" at {frame.width} — move it left or shorten it"
        )
    return out


# The average advance of the fonts the labels render in, as a fraction of the type size:
# close enough to warn about, and to size a plate behind, a short label.
TEXT_ADVANCE = 0.56


def text_width(text: str, size: float) -> float:
    return len(text) * size * TEXT_ADVANCE


def _text(raw: dict[str, Any]) -> str:
    value = raw.get("text", "")
    text = "" if value is None else str(value).strip()
    # Truncate rather than reject: a model that rambled into the label still meant the
    # first clause, and losing the whole mark over it helps nobody.
    return text[:MAX_TEXT_CHARS]


def _number(raw: dict[str, Any], key: str, default: float) -> float:
    value = raw.get(key)
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise _OpRejected(f"{key} must be a number, got {value!r}") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise _OpRejected(f"{key} must be a finite number, got {value!r}")
    return number


def _require(raw: dict[str, Any], key: str) -> float:
    if raw.get(key) is None:
        raise _OpRejected(f"missing {key} (pixels from the top-left; y grows downward)")
    return _number(raw, key, 0.0)


def _point(
    raw: dict[str, Any],
    x_key: str,
    y_key: str,
    frame: _Frame,
    notes: list[str],
    suffix: str = "",
) -> dict[str, float]:
    x_px, y_px = _require(raw, x_key), _require(raw, y_key)
    x = _clamp_axis(x_px, frame.width, x_key, notes, frame)
    y = _clamp_axis(y_px, frame.height, y_key, notes, frame)
    return {f"x{suffix}": x, f"y{suffix}": y}


def _box(raw: dict[str, Any], frame: _Frame, notes: list[str]) -> dict[str, float]:
    width, height = frame.width, frame.height
    x_px, y_px = _require(raw, "x"), _require(raw, "y")
    w_px, h_px = _require(raw, "w"), _require(raw, "h")
    if w_px <= 0 or h_px <= 0:
        raise _OpRejected(f"w and h must be positive, got w={w_px:g} h={h_px:g}")
    # Stored as corners, so a later `move` shifts both edges with one rule.
    x1 = _clamp_axis(x_px, width, "x", notes, frame)
    y1 = _clamp_axis(y_px, height, "y", notes, frame)
    x2 = _clamp_axis(x_px + w_px, width, "x+w", notes, frame)
    y2 = _clamp_axis(y_px + h_px, height, "y+h", notes, frame)
    if x2 <= x1 or y2 <= y1:
        raise _OpRejected("that box is entirely off-canvas")
    return {"x": x1, "y": y1, "x2": x2, "y2": y2}


def _clamp_axis(value_px: float, extent: int, label: str, notes: list[str], frame: _Frame) -> float:
    """Pixels → the stored unit, clamped in-bounds, REPORTING the clamp.

    Silently drawing off-screen is the failure the model can't see and won't fix; a
    note in the result is what lets it correct the next op."""
    if value_px < 0.0 or value_px > extent:
        notes.append(f"{label}={value_px:g} is outside 0..{extent} — clamped to the canvas edge")
    return frame.store(value_px, extent)


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def _scaled_default(floor: float, fraction: float, long_edge: int) -> float:
    """A default that grows with the canvas but never shrinks below the small-sheet floor.

    An explicit `size`/`width` from the model always wins — this only decides what an
    OMITTED one means, which is exactly where an absolute default silently fails: the
    model asked for a box, got a correct box, and could barely see it."""
    return max(floor, round(long_edge * fraction))


def _bounded(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


# Inside a tag only, and not the tail of `data-id`: a listed id the model then aims an
# `edit` at must be one that is really there.
_INNER_ID = re.compile(r"""<[^>]*?(?<![\w-])id\s*=\s*["']([^"'\s>]+)["']""")
MAX_LISTED_IDS = 12


def inner_ids(markup: str) -> list[str]:
    """The `id`s a component gives its own parts, first occurrence first: what an `edit`
    aims at, listed so the model need not re-read markup it wrote turns ago."""
    seen: dict[str, None] = {}
    for match in _INNER_ID.finditer(markup):
        seen.setdefault(match.group(1), None)
    return list(seen)


def _describe(element: Element, frame: _Frame) -> str:
    """A mark in the model's own units (pixels), so the summary feeds straight back
    into the next op without the model doing arithmetic."""
    at = element.at

    def px(key: str, extent: int) -> int:
        return round(frame.to_px(at.get(key, 0.0), extent))

    width, height = frame.width, frame.height
    if not at:
        body = ""
    elif element.kind in BOX_KINDS:
        left, top = px("x", width), px("y", height)
        body = f"({left},{top} {px('x2', width) - left}x{px('y2', height) - top})"
    elif element.kind in ("line", "arrow", "callout"):
        body = f"({px('x', width)},{px('y', height)}→{px('x2', width)},{px('y2', height)})"
    else:
        body = f"({px('x', width)},{px('y', height)})"
    if element.kind == "html":
        # The markup itself would swamp the summary, and the model already has it in
        # its own context — a length is enough to identify the block.
        ids = inner_ids(element.html)
        listed = ", ".join(ids[:MAX_LISTED_IDS])
        if len(ids) > MAX_LISTED_IDS:
            listed += f" +{len(ids) - MAX_LISTED_IDS} more"
        label = f" [{len(element.html)} chars of html{f'; ids: {listed}' if ids else ''}]"
    else:
        label = f' "{element.text}"' if element.text else ""
    return f"{element.id} {element.kind}{body}{label}"
