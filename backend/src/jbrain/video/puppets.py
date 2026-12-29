"""Talking puppets for videos (docs/plans/PUPPETS_PLAN.md).

A puppet is an SVG rig plus how it talks: a mouth style and colors, a motion profile and a
seed. `jb_puppet.js` animates any rig that marks its head, eyes and mouth (§2), so the rig's
look is free and this module only has to keep it safe and keep two of them on one page apart.

`sanitize_rig` is the fence (§2 "Sanitizing"): a rig is drawn inline in the owner's browser and
in the renderer, so it is parsed and written out again from an allowlist, never passed through.
It runs on every embed, not only when a rig is made, so a tightened list covers older rigs.
The parser is the standard library's, after refusing any `<!` declaration and `<?` instruction:
without a DOCTYPE there are no entities to expand, which is what makes it safe to parse.

`with_presenter` puts a puppet on any recipe page as a corner presenter, its mouth driven by the
narration lines the page plays: it reads each line's `<audio>` start from the page and its cues
from the manifest, so it needs no help from the recipe that built the page.

Pure: no I/O beyond reading the built-in rigs shipped beside this file.
"""

from __future__ import annotations

import html as htmllib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

JB_PUPPET_PATH = "vendor/jb-puppet.js"

MAX_RIG_BYTES = 200_000
MAX_ELEMENTS = 4000
MAX_DEPTH = 40
MAX_BLUR = 20.0
MAX_TEXT = 200
REQUIRED = ("head", "mouth", "eye-l", "eye-r")
# Parts that must move with the head when it nods.
ON_HEAD = ("mouth", "eye-l", "eye-r", "brow-l", "brow-r", "pupil-l", "pupil-r")
MOUTH_STYLES = ("lips", "screen", "bars", "beak")
CORNERS = ("bottom_right", "bottom_left", "top_right", "top_left")

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK = "{http://www.w3.org/1999/xlink}href"

_ELEMENTS = frozenset(
    {
        "svg", "g", "defs", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
        "text", "tspan", "title", "desc", "linearGradient", "radialGradient", "stop",
        "clipPath", "mask", "use", "filter", "feGaussianBlur", "feOffset", "feFlood",
        "feComposite", "feMerge", "feMergeNode", "feColorMatrix", "feBlend", "feDropShadow",
    }
)  # fmt: skip
_TEXT_ELEMENTS = frozenset({"text", "tspan", "title", "desc"})
_ATTRS = frozenset(
    {
        "id", "transform", "d", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
        "fx", "fy", "width", "height", "points", "viewBox", "preserveAspectRatio",
        "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity",
        "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "stroke-dashoffset",
        "stroke-miterlimit", "opacity", "clip-path", "clip-rule", "mask", "filter",
        "offset", "stop-color", "stop-opacity", "gradientUnits", "gradientTransform",
        "spreadMethod", "maskUnits", "maskContentUnits", "clipPathUnits", "filterUnits",
        "primitiveUnits", "visibility", "display", "font-size", "font-family", "font-weight",
        "font-style", "text-anchor", "dominant-baseline", "letter-spacing", "href",
        "stdDeviation", "in", "in2", "result", "dx", "dy", "flood-color", "flood-opacity",
        "operator", "k1", "k2", "k3", "k4", "mode", "values", "type", "style",
    }
)  # fmt: skip
# The only properties an inline `style` may set: paint and text, nothing that positions or
# loads anything.
_STYLE_PROPS = frozenset(
    {
        "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity",
        "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "opacity", "stop-color",
        "stop-opacity", "font-size", "font-family", "font-weight", "font-style",
        "text-anchor", "visibility", "display",
    }
)  # fmt: skip
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_URL = re.compile(r"url\(\s*(['\"]?)([^)'\"]*)\1\s*\)", re.I)
_BAD_VALUE = re.compile(r"javascript:|expression\s*\(|@import|\\|<|data:", re.I)
_DECL = re.compile(r"^\s*([a-zA-Z-]+)\s*:\s*(.+?)\s*$")


class RigError(ValueError):
    """A rig is unsafe or misses a part; the message is a sentence for the model or owner."""


@dataclass(frozen=True)
class Puppet:
    """Everything a page needs to draw a puppet besides its narration."""

    key: str
    name: str
    rig: str
    mouth: dict[str, str]
    motion: dict[str, float] = field(
        default_factory=lambda: {"bob": 0.5, "blink": 0.5, "brow": 0.5}
    )
    seed: int = 7
    voice: str = ""
    locked: bool = False


_RIGS = Path(__file__).parent / "puppet_rigs"


@cache
def builtins() -> dict[str, Puppet]:
    """Tinker Tom and Scout, the owner's locked pair (2026-12-29), always listed first."""
    return {
        "tom": Puppet(
            key="tom",
            name="Tinker Tom",
            rig=(_RIGS / "tom.svg").read_text(encoding="utf-8"),
            mouth={"style": "lips", "line": "#3e2718", "fill": "#4a1616", "tongue": "#c9605a"},
            seed=139,
            voice="am_michael",
            locked=True,
        ),
        "scout": Puppet(
            key="scout",
            name="Scout",
            rig=(_RIGS / "scout.svg").read_text(encoding="utf-8"),
            mouth={
                "style": "screen",
                "line": "#b48cff",
                "fill": "rgba(180,140,255,0.16)",
                "tongue": "rgba(180,140,255,0.45)",
            },
            motion={"bob": 0.6, "blink": 0.5, "brow": 0.7},
            seed=217,
            voice="af_bella",
            locked=True,
        ),
    }


@cache
def jb_puppet_js() -> bytes:
    """The puppet helper the api ships to the renderer as `JB_PUPPET_PATH`."""
    return (Path(__file__).parent / "jb_puppet.js").read_bytes()


# ---------------------------------------------------------------------------------------------
# The fence


def _local(tag: str) -> str:
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        if ns != _SVG_NS:
            raise RigError(f"The rig uses an element outside SVG ({name}).")
        return name
    return tag


def _clean_value(name: str, value: str) -> str:
    value = " ".join(value.split())
    if len(value) > 20_000:
        raise RigError(f"The rig's {name} attribute is too long.")
    if _BAD_VALUE.search(value):
        raise RigError(f"The rig's {name} attribute holds something a rig may not.")
    for match in _URL.finditer(value):
        if not match.group(2).startswith("#") or not _ID.match(match.group(2)[1:]):
            raise RigError("A rig may only point at its own parts, like url(#shade).")
    if "url(" in value.lower() and not _URL.search(value):
        raise RigError("A rig may only point at its own parts, like url(#shade).")
    return value


def _clean_style(value: str) -> str:
    kept: list[str] = []
    for decl in value.split(";"):
        if not decl.strip():
            continue
        m = _DECL.match(decl)
        if m is None or m.group(1).lower() not in _STYLE_PROPS:
            continue
        kept.append(f"{m.group(1).lower()}:{_clean_value('style', m.group(2))}")
    return ";".join(kept)


def _attrs(tag: str, raw: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in raw.items():
        if name == _XLINK:
            name = "href"
        if name.startswith("{") or name not in _ATTRS or name.lower().startswith("on"):
            continue
        if name == "href":
            if tag != "use" or not value.startswith("#") or not _ID.match(value[1:]):
                raise RigError("A rig's <use> may only point at its own parts, like #leaf.")
            out[name] = value
            continue
        if name == "id" and not _ID.match(value):
            raise RigError(f"The rig id {value[:40]!r} is not a plain name.")
        if name == "style":
            cleaned = _clean_style(value)
            if cleaned:
                out[name] = cleaned
            continue
        if name == "stdDeviation":
            try:
                blur = max(float(v) for v in value.replace(",", " ").split())
            except ValueError:
                raise RigError("A blur's stdDeviation must be a number.") from None
            if blur > MAX_BLUR:
                raise RigError(f"A blur in the rig is over {MAX_BLUR:g}; keep it softer.")
        out[name] = _clean_value(name, value)
    return out


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    text: str = ""
    children: list[_Node] = field(default_factory=list)
    tail: str = ""


def _walk(el: ET.Element, depth: int, count: list[int]) -> _Node | None:
    tag = _local(el.tag)
    if tag not in _ELEMENTS:
        return None
    count[0] += 1
    if count[0] > MAX_ELEMENTS:
        raise RigError(f"The rig has over {MAX_ELEMENTS} elements; simplify it.")
    if depth > MAX_DEPTH:
        raise RigError(f"The rig nests deeper than {MAX_DEPTH}; flatten it.")
    node = _Node(tag, _attrs(tag, dict(el.attrib)))
    if tag in _TEXT_ELEMENTS:
        node.text = (el.text or "")[:MAX_TEXT]
    for child in el:
        kept = _walk(child, depth + 1, count)
        if kept is not None:
            if tag in _TEXT_ELEMENTS:
                kept.tail = (child.tail or "")[:MAX_TEXT]
            node.children.append(kept)
    return node


def _write(node: _Node, rename: dict[str, str] | None = None) -> str:
    attrs = []
    for name, value in node.attrs.items():
        if rename is not None:
            if name == "id":
                value = rename.get(value, value)
            elif name == "href":
                value = "#" + rename.get(value[1:], value[1:])
            else:
                value = _URL.sub(
                    lambda m: f"url(#{rename.get(m.group(2)[1:], m.group(2)[1:])})", value
                )
        attrs.append(f' {name}="{htmllib.escape(value, quote=True)}"')
    inner = htmllib.escape(node.text, quote=False) + "".join(
        _write(c, rename) + htmllib.escape(c.tail, quote=False) for c in node.children
    )
    return f"<{node.tag}{''.join(attrs)}>{inner}</{node.tag}>"


def _parse(svg: str) -> _Node:
    if not isinstance(svg, str) or not svg.strip():
        raise RigError("The rig is empty.")
    if len(svg.encode()) > MAX_RIG_BYTES:
        raise RigError(f"The rig is over {MAX_RIG_BYTES // 1000} KB; simplify it.")
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", svg)
    if "<!" in text or "<?" in text:
        raise RigError("A rig may not hold declarations, comments or instructions.")
    try:
        root = ET.fromstring(text)  # noqa: S314 - no DOCTYPE, so no entities (checked above)
    except ET.ParseError as exc:
        raise RigError(f"The rig is not well-formed SVG: {exc}.") from None
    if _local(root.tag) != "svg":
        raise RigError("A rig's outermost element must be <svg>.")
    node = _walk(root, 0, [0])
    assert node is not None  # the root was checked to be an svg
    return node


def _ids(node: _Node, into: dict[str, list[str]], path: list[str]) -> None:
    ident = node.attrs.get("id")
    if ident is not None:
        if ident in into:
            raise RigError(f"Two parts of the rig are both named {ident}.")
        into[ident] = list(path)
    for child in node.children:
        _ids(child, into, [*path, ident or ""])


def _find(node: _Node, ident: str) -> _Node | None:
    if node.attrs.get("id") == ident:
        return node
    for child in node.children:
        found = _find(child, ident)
        if found is not None:
            return found
    return None


def sanitize_rig(svg: str) -> str:
    """The rig as safe SVG with its required parts checked (§2), or RigError with why."""
    node = _parse(svg)
    if "viewBox" not in node.attrs:
        raise RigError("A rig's <svg> needs a viewBox.")
    seen: dict[str, list[str]] = {}
    _ids(node, seen, [])
    missing = [p for p in REQUIRED if p not in seen]
    if missing:
        raise RigError(f"The rig is missing the part{'s' if len(missing) > 1 else ''} "
                       f"{', '.join(missing)}; see the rig contract.")  # fmt: skip
    for part in ON_HEAD:
        if part in seen and "head" not in seen[part]:
            raise RigError(f"The rig's {part} must sit inside its head, so it nods with it.")
    mouth = _find(node, "mouth")
    if mouth is None or mouth.tag != "rect":
        raise RigError("The rig's mouth must be a <rect> marking where the mouth goes.")
    return _write(node)


def rig_for_page(svg: str, key: str) -> str:
    """The rig sanitized again and ready to inline: every id and reference prefixed with
    `key`, so two puppets on one page never share a part, and the root named `key`."""
    if not _ID.match(key):
        raise RigError("A puppet's key must be a plain name.")
    node = _parse(sanitize_rig(svg))
    seen: dict[str, list[str]] = {}
    _ids(node, seen, [])
    rename = {ident: f"{key}-{ident}" for ident in seen}
    node.attrs.pop("width", None)
    node.attrs.pop("height", None)
    node.attrs["preserveAspectRatio"] = "xMidYMax meet"
    body = _write(node, rename)
    return f'<svg xmlns="{_SVG_NS}" id="{key}" width="100%" height="100%"' + body[len("<svg") :]


# ---------------------------------------------------------------------------------------------
# On a page


_AUDIO = re.compile(r"<audio\b[^>]*>", re.I)
_ATTR = re.compile(r'([a-zA-Z-]+)="([^"]*)"')
_HEAD_END = re.compile(r"</head>", re.I)
_TIMELINE = "window.__timelines.main=tl;"


class PresenterError(ValueError):
    """The presenter cannot go on this page; the message is a sentence for the model."""


def _number(value: object) -> float | None:
    try:
        n = float(str(value))
    except ValueError:
        return None
    return n if n == n and abs(n) != float("inf") else None


def spoken_lines(page: str, manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Each narration line the page plays, with its start, length and the manifest's mouth
    cues: `[{start, dur, cues: [[start, end, shape], ...]}]`."""
    cues_by_name: dict[str, list[list[Any]]] = {}
    for line in (manifest or {}).get("narration") or []:
        if not isinstance(line, dict) or not isinstance(line.get("name"), str):
            continue
        cues = [
            [c["start"], c["end"], c["value"]]
            for c in line.get("mouth") or []
            if isinstance(c, dict) and {"start", "end", "value"} <= c.keys()
        ]
        cues_by_name[line["name"]] = cues
    out: list[dict[str, Any]] = []
    for tag in _AUDIO.findall(page):
        attrs = dict(_ATTR.findall(tag))
        if attrs.get("data-scene") != "narration" and attrs.get("data-audio-group") != "voiceover":
            continue
        name = htmllib.unescape(
            attrs.get("data-asset") or attrs.get("src", "").removeprefix("assets/")
        )
        start, dur = _number(attrs.get("data-start")), _number(attrs.get("data-duration"))
        if start is None or dur is None or dur <= 0:
            continue
        out.append(
            {"start": round(start, 3), "dur": round(dur, 3), "cues": cues_by_name.get(name, [])}
        )
    return out


def presenter_spec(raw: object) -> tuple[Puppet, str, float]:
    """(puppet, corner, size) from a recipe's `presenter` param, or a sentence why not."""
    if isinstance(raw, str):
        raw = {"puppet": raw}
    if not isinstance(raw, dict):
        raise PresenterError('presenter must be an object, e.g. {"puppet": "tom"}.')
    unknown = sorted(k for k in raw if k not in ("puppet", "corner", "size"))
    if unknown:
        raise PresenterError(
            f"presenter does not take {', '.join(unknown)}; it takes puppet, corner and size."
        )
    names = builtins()
    key = raw.get("puppet")
    if key not in names:
        raise PresenterError(f"presenter's puppet must be one of {', '.join(names)}.")
    corner = raw.get("corner", "bottom_right")
    if corner not in CORNERS:
        raise PresenterError(f"presenter's corner must be one of {', '.join(CORNERS)}.")
    size = raw.get("size", 0.38)
    if isinstance(size, bool) or not isinstance(size, int | float) or not 0.15 <= size <= 0.7:
        raise PresenterError("presenter's size is its height as a share of the frame, 0.15 to 0.7.")
    return names[str(key)], str(corner), float(size)


def mount_script(puppet: Puppet, key: str, lines: list[dict[str, Any]]) -> str:
    spec = {
        "key": key,
        "mouth": puppet.mouth,
        "motion": puppet.motion,
        "seed": puppet.seed,
        "lines": lines,
    }
    # Escaped for a <script>: a stray "</" in a color can't close it.
    data = json.dumps(spec, separators=(",", ":")).replace("</", "<\\/")
    return f"if(window.JBPuppet)JBPuppet.mount(tl,{data});\n"


def place(page: str, markup: str, script: str) -> str:
    """`markup` before the page's fade-out, the helper's tag in its head, and `script` just
    before the timeline is handed to the renderer, after the recipe's own drawing is set up."""
    fin = page.find('<div id="fin">')
    at = page.find(_TIMELINE)
    head = _HEAD_END.search(page)
    if fin < 0 or at < 0 or head is None:
        raise PresenterError("A presenter goes only on a recipe's page.")
    page = page[:at] + script + page[at:]
    page = page[:fin] + markup + page[fin:]
    if JB_PUPPET_PATH not in page[: head.start()]:
        tag = f'<script src="{JB_PUPPET_PATH}"></script>\n'
        page = page[: head.start()] + tag + page[head.start() :]
    return page


def with_presenter(page: str, raw: object, manifest: dict[str, Any] | None) -> str:
    """The recipe page with a puppet presenting in a corner, talking over its narration."""
    puppet, corner, size = presenter_spec(raw)
    lines = spoken_lines(page, manifest)
    if not lines:
        raise PresenterError("A presenter speaks the narration, and this video has none.")
    key = "pp1"
    vert, horiz = corner.split("_")
    box = (
        f'<div class="pp" data-scene="presenter" data-text="{htmllib.escape(puppet.name)}"'
        f' style="position:absolute;{vert}:2%;{horiz}:2%;height:{size * 100:.1f}%;'
        f'aspect-ratio:0.85;z-index:5;pointer-events:none">'
        f"{rig_for_page(puppet.rig, key)}</div>"
    )
    return place(page, box, mount_script(puppet, key, lines))
